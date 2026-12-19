from __future__ import annotations

from pathlib import Path
from typing import Any

from loguru import logger
from PySide6 import QtCore

from psautomater.controllers.batch_controller import BatchController
from psautomater.controllers.graph_controller import GraphController
from psautomater.controllers.preview_controller import PreviewController
from psautomater.exceptions import (
    NodeVersionMismatchError,
    PipelineValidationError,
    UnsupportedEngineError,
)
from psautomater.models.engine import EngineKind
from psautomater.models.error import NodeErrorPolicy, NodeFailureRecord
from psautomater.models.timing import TimingStats
from psautomater.models.ui import LayerMapperContext, NodeConfigUpdate
from psautomater.services.backends import PSDInspector, open_psd_inspector
from psautomater.services.data_reader.spreadsheet import SpreadsheetReader
from psautomater.services.node.input import SpreadsheetNode
from psautomater.services.node.processor import LayerMapperNode, make_image_port_name
from psautomater.services.node.registry import NodeRegistry, create_default_registry
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.runtime import BatchExecutionSummary
from psautomater.views.dialogs import (
    ErrorInspectorDialog,
    LayerMapperDialog,
    NodeParameterDialog,
    SpreadsheetConfigDialog,
)
from psautomater.views.main_interface import MainInterface


class MainController(QtCore.QObject):
    """Top-level application controller coordinating views, graph, preview, and batch runs."""

    def __init__(
        self,
        view: MainInterface,
        registry: NodeRegistry | None = None,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.view: MainInterface = view
        self.registry: NodeRegistry = registry or create_default_registry()

        self.graph: GraphController = GraphController(
            canvas=view.canvas, registry=self.registry, parent=self
        )
        self.preview: PreviewController = PreviewController(
            view=view.preview_dock, parent=self
        )
        self.batch: BatchController = BatchController(parent=self)

        self._current_pipeline_path: Path | None = None
        self._spawn_offset: int = 0

        self._wire_signals()

    def _wire_signals(self) -> None:
        _ = self.view.new_pipeline_requested.connect(self.prompt_new_pipeline)
        _ = self.view.open_pipeline_requested.connect(self.prompt_open_pipeline)
        _ = self.view.save_pipeline_requested.connect(self.save_pipeline)
        _ = self.view.save_pipeline_as_requested.connect(self.prompt_save_pipeline_as)
        _ = self.view.engine_change_requested.connect(self._on_engine_change_requested)
        _ = self.view.error_policy_changed.connect(self._on_error_policy_changed)
        _ = self.view.process_one_requested.connect(self.process_one)
        _ = self.view.run_or_stop_requested.connect(self._on_run_or_stop_requested)
        _ = self.view.window_closing.connect(self._on_window_closing)

        _ = self.view.sidebar.node_add_requested.connect(self.add_node_from_palette)
        _ = self.view.sidebar.node_metadata_edited.connect(
            self._on_node_metadata_edited
        )
        _ = self.view.sidebar.configure_requested.connect(self.open_node_configuration)
        _ = self.view.sidebar.errors_requested.connect(self.show_node_errors)
        _ = self.view.sidebar.delete_requested.connect(self.delete_node)
        _ = self.view.sidebar.preview_row_changed.connect(self._on_preview_row_changed)

        _ = self.graph.selection_changed.connect(self._on_canvas_selection_changed)
        _ = self.graph.node_double_clicked.connect(self._schedule_node_double_click)
        _ = self.graph.graph_mutated.connect(self._on_graph_mutated)
        _ = self.graph.validation_warning.connect(self._on_validation_warning)
        _ = self.graph.delete_requested.connect(self.delete_nodes)

        _ = self.batch.batch_started.connect(self._on_batch_started)
        _ = self.batch.stop_requested.connect(self._on_batch_stop_requested)
        _ = self.batch.report_emitted.connect(self._on_node_report)
        _ = self.batch.progress_updated.connect(self.view.footer.update_progress)
        _ = self.batch.timing_updated.connect(self._on_worker_timing)
        _ = self.batch.node_failed.connect(self._on_worker_node_failed)
        _ = self.batch.batch_finished.connect(self._on_worker_finished)

    def initialize(self, engine: EngineKind = EngineKind.PSDTOOLS) -> None:
        """Populate the initial starter pipeline."""
        self.reset_to_starter_pipeline(engine)

    def _sync_header_from_pipeline(self) -> None:
        engine = self.graph.pipeline.engine
        self.view.set_active_engine(engine)
        self.view.set_error_policy(self.graph.pipeline.error_policy)
        self.view.sidebar.set_palette_items(self.graph.palette_items_for_engine(engine))
        filename = (
            self._current_pipeline_path.name
            if self._current_pipeline_path is not None
            else None
        )
        self.view.set_pipeline_title(filename)

    def _refresh_inspector(self, node_id: str | None) -> None:
        failure_count = len(self.batch.failures_for_node(node_id)) if node_id else 0
        state = self.graph.build_inspector_state(node_id, failure_count)
        self.view.sidebar.set_selected_node(state)

    def _refresh_preview_for_selection(
        self, explicit_node_id: str | None = None
    ) -> None:
        target_id = (
            explicit_node_id
            if explicit_node_id is not None
            else self.graph.selected_node_id()
        )
        pipeline_dir = (
            self._current_pipeline_path.parent
            if self._current_pipeline_path is not None
            else None
        )
        self.preview.schedule_preview(
            graph=self.graph.pipeline,
            node_id=target_id,
            preview_row=self.view.sidebar.preview_row_value(),
            pipeline_dir=pipeline_dir,
            on_report=self._on_node_report,
        )

    def reset_to_starter_pipeline(self, engine: EngineKind) -> None:
        """Reset the workspace to a starter four-node pipeline for `engine`."""
        self._current_pipeline_path = None
        self.batch.clear_failures()
        self._spawn_offset = 0
        self.preview.invalidate_cache()
        _ = self.graph.create_starter_pipeline(engine)
        self._sync_header_from_pipeline()
        self.view.sidebar.set_selected_node(None)
        self.view.sidebar.set_preview_row_value(0)
        self.preview.schedule_preview(self.graph.pipeline, None)
        self.view.log_dock.append_system(
            f"Initialized starter pipeline with '{engine.value}' engine."
        )

    def prompt_new_pipeline(self) -> None:
        """Reset to a fresh starter pipeline using the active engine."""
        if self.batch.is_running():
            return
        self.reset_to_starter_pipeline(self.graph.pipeline.engine)

    def load_pipeline_file(self, file_path: str | Path) -> bool:
        """Load a `.psapipeline` file onto the canvas, displaying errors if invalid."""
        target = Path(file_path).resolve()
        try:
            loaded_graph = PipelineGraph.load(target, registry=self.registry)
        except (
            UnsupportedEngineError,
            NodeVersionMismatchError,
            PipelineValidationError,
            OSError,
            ValueError,
            KeyError,
        ) as exc:
            logger.error("Failed loading pipeline '{0}': {1}", target, exc)
            self.view.show_error("Cannot Load Pipeline", str(exc))
            return False

        self._current_pipeline_path = target
        self.batch.clear_failures()
        self.preview.invalidate_cache()
        self.graph.load_graph(loaded_graph)
        self._sync_header_from_pipeline()
        preview_row = self.graph.get_preview_row_from_inputs()
        if preview_row is not None:
            self.view.sidebar.set_preview_row_value(preview_row)
        self.view.sidebar.set_selected_node(None)
        self.preview.schedule_preview(
            self.graph.pipeline, None, pipeline_dir=target.parent
        )
        self.view.log_dock.append_system(f"Loaded pipeline '{target.name}'.")
        return True

    def prompt_open_pipeline(self) -> None:
        """Prompt for a `.psapipeline` file and load it."""
        if self.batch.is_running():
            return
        initial_dir = (
            str(self._current_pipeline_path.parent)
            if self._current_pipeline_path is not None
            else ""
        )
        chosen = self.view.prompt_open_pipeline_path(initial_dir)
        if chosen is not None:
            _ = self.load_pipeline_file(chosen)

    def save_pipeline_to(self, file_path: str | Path) -> Path:
        """Synchronize node positions and save the active graph to `file_path`."""
        self.graph.sync_positions_from_canvas()
        saved = self.graph.pipeline.save(file_path)
        self._current_pipeline_path = saved
        self._sync_header_from_pipeline()
        self.view.log_dock.append_system(f"Saved pipeline to '{saved.name}'.")
        return saved

    def save_pipeline(self) -> None:
        """Save to the current `.psapipeline` path or prompt if untitled."""
        if self._current_pipeline_path is None:
            self.prompt_save_pipeline_as()
            return
        _ = self.save_pipeline_to(self._current_pipeline_path)

    def prompt_save_pipeline_as(self) -> None:
        """Prompt for a destination `.psapipeline` path and save."""
        default_path = (
            str(self._current_pipeline_path)
            if self._current_pipeline_path is not None
            else "pipeline.psapipeline"
        )
        chosen = self.view.prompt_save_pipeline_path(default_path)
        if chosen is not None:
            _ = self.save_pipeline_to(chosen)

    def add_node_from_palette(self, type_id: str) -> str | None:
        """Instantiate a node of `type_id` on the canvas and return its `node_id`."""
        if self.batch.is_running():
            return None

        pos = (-80.0 + self._spawn_offset * 28.0, -40.0 + self._spawn_offset * 24.0)
        self._spawn_offset = (self._spawn_offset + 1) % 8
        try:
            node = self.graph.add_node(type_id, pos=pos)
        except PipelineValidationError as exc:
            self.view.show_warning("Incompatible Node", str(exc))
            return None

        selected_id = self.graph.selected_node_id()
        if selected_id is not None:
            self._refresh_inspector(selected_id)

        self.view.log_dock.append_system(
            f"Added node '{node.name}' ({node.NODE_TYPE_ID})."
        )
        return node.node_id

    def delete_node(self, node_id: str) -> bool:
        """Delete a single node by `node_id` from the active pipeline."""
        return self.delete_nodes([node_id]) > 0

    def delete_nodes(self, node_ids: list[Any]) -> int:
        """Delete one or more nodes from the active pipeline and refresh UI state."""
        if self.batch.is_running():
            return 0

        removed_names: list[str] = []
        blocked_names: list[str] = []
        for raw_id in node_ids:
            nid = str(raw_id)
            node = self.graph.get_node(nid)
            if node is not None and not self.graph.is_node_deletable(nid):
                blocked_names.append(node.name)
                continue

            removed = self.graph.remove_node(nid)
            if removed is not None:
                removed_names.append(removed.name)

        for name in blocked_names:
            self.view.log_dock.append_system(f"Cannot delete required node '{name}'.")

        if not removed_names:
            return 0

        selected_id = self.graph.selected_node_id()
        self._refresh_inspector(selected_id)
        self.view.log_dock.set_selected_node_id(selected_id)
        self._refresh_preview_for_selection(selected_id)
        for name in removed_names:
            self.view.log_dock.append_system(f"Deleted node '{name}'.")

        return len(removed_names)

    def open_node_configuration(self, node_id: str) -> None:
        """Open the dedicated or generic modal configuration dialog for `node_id`."""
        if self.batch.is_running():
            return

        node = self.graph.get_node(node_id)
        snapshot = self.graph.build_config_snapshot(node_id)
        if node is None or snapshot is None:
            return

        if isinstance(node, SpreadsheetNode):
            dialog = SpreadsheetConfigDialog(
                snapshot=snapshot,
                load_sheets=lambda path: SpreadsheetReader(path).get_data(),
                parent=self.view,
            )
        elif isinstance(node, LayerMapperNode):
            tpl_path = self.graph.discover_upstream_template_path(node_id)
            inspector: PSDInspector | None = None
            layers = ()
            if tpl_path is not None:
                try:
                    inspector = open_psd_inspector(tpl_path)
                    layers = tuple(inspector.get_layers())
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    logger.warning("Could not open PSD '{0}': {1}", tpl_path, exc)

            mapper_ctx = LayerMapperContext(
                template_name=tpl_path.name if tpl_path is not None else None,
                columns=tuple(self.graph.discover_upstream_columns(node_id)),
                layers=layers,
            )
            dialog = LayerMapperDialog(
                snapshot=snapshot,
                context=mapper_ctx,
                render_thumbnail=(
                    inspector.render_layer_thumbnail if inspector is not None else None
                ),
                make_port_name=make_image_port_name,
                parent=self.view,
            )
        else:
            suggestions = self.graph.discover_layer_suggestions(node_id)
            dialog = NodeParameterDialog(
                snapshot=snapshot,
                layer_suggestions=suggestions,
                parent=self.view,
            )

        _ = dialog.config_applied.connect(
            lambda update, nid=node_id: self._on_node_config_applied(nid, update)
        )
        _ = dialog.exec()

    def _on_node_config_applied(self, node_id: str, update: NodeConfigUpdate) -> None:
        node = self.graph.apply_node_config(node_id, update)
        if node is None:
            return
        if node_id == self.graph.selected_node_id():
            self._refresh_inspector(node_id)
        preview_row = self.graph.get_preview_row_from_inputs()
        if preview_row is not None:
            self.view.sidebar.set_preview_row_value(preview_row)

    def show_node_errors(self, node_id: str) -> None:
        """Open `ErrorInspectorDialog` for `node_id` if failures were recorded."""
        node = self.graph.get_node(node_id)
        failures = self.batch.failures_for_node(node_id)
        if node is None or not failures:
            return

        inspector = ErrorInspectorDialog(
            node_name=node.name, failures=failures, parent=self.view
        )
        _ = inspector.exec()

    def start_generation(self, row_index: int | None = None) -> None:
        """Clone/validate the active graph and launch batch or single-row execution."""
        if self.batch.is_running():
            return

        self.graph.sync_positions_from_canvas()
        pipeline_dir = (
            self._current_pipeline_path.parent
            if self._current_pipeline_path is not None
            else Path.cwd()
        )
        try:
            self.batch.start(
                graph=self.graph.pipeline,
                registry=self.registry,
                pipeline_dir=pipeline_dir,
                row_index=row_index,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self.view.show_error("Pipeline Validation Failed", str(exc))

    def process_one(self) -> None:
        """Execute the full pipeline for only the currently selected Preview Row."""
        self.start_generation(row_index=self.view.sidebar.preview_row_value())

    def _on_run_or_stop_requested(self) -> None:
        if self.batch.is_running():
            self.batch.request_stop()
            return
        self.start_generation()

    def _on_engine_change_requested(self, raw_engine: str) -> None:
        if self.batch.is_running():
            self._sync_header_from_pipeline()
            return

        try:
            target_engine = EngineKind(raw_engine)
        except ValueError:
            self._sync_header_from_pipeline()
            return

        if target_engine == self.graph.pipeline.engine:
            return

        try:
            self.graph.set_engine(target_engine)
        except (PipelineValidationError, UnsupportedEngineError) as exc:
            self.view.show_warning("Cannot Switch Engine", str(exc))
            self._sync_header_from_pipeline()
            return

        self.view.sidebar.set_palette_items(
            self.graph.palette_items_for_engine(target_engine)
        )
        self.preview.invalidate_cache()
        self._refresh_preview_for_selection()
        self.view.log_dock.append_system(
            f"Switched pipeline engine to '{target_engine.value}'."
        )

    def _on_error_policy_changed(self, raw_policy: str) -> None:
        try:
            self.graph.set_error_policy(NodeErrorPolicy(raw_policy))
        except ValueError:
            self.view.set_error_policy(self.graph.pipeline.error_policy)

    def _on_preview_row_changed(self, row_idx: int) -> None:
        self.graph.set_preview_row_on_inputs(row_idx)
        self.preview.invalidate_cache()
        self._refresh_preview_for_selection()

    def _on_node_metadata_edited(
        self, node_id: str, new_name: str, enabled: bool
    ) -> None:
        _ = self.graph.update_node_metadata(node_id, new_name, enabled)

    def _on_graph_mutated(self) -> None:
        self.preview.invalidate_cache()
        self._refresh_preview_for_selection()

    def _on_validation_warning(self, message: str) -> None:
        self.view.log_dock.append_system(f"[Connection Rejected] {message}")
        if self.view.isVisible():
            self.view.show_warning("Invalid Connection", message)

    def _on_canvas_selection_changed(self, node_id: Any) -> None:
        selected_id = str(node_id) if node_id else None
        self._refresh_inspector(selected_id)
        self.view.log_dock.set_selected_node_id(selected_id)
        self._refresh_preview_for_selection(selected_id)

        if (
            selected_id is not None
            and self.batch.failures_for_node(selected_id)
            and self.view.isVisible()
        ):
            QtCore.QTimer.singleShot(
                0, lambda nid=selected_id: self.show_node_errors(nid)
            )

    def _schedule_node_double_click(self, node_id: str) -> None:
        QtCore.QTimer.singleShot(
            0, lambda nid=node_id: self.open_node_configuration(nid)
        )

    def _on_node_report(self, node_id: str, message: str) -> None:
        node = self.graph.get_node(node_id)
        node_name = node.name if node is not None else (node_id or "Pipeline")
        self.view.log_dock.append_report(node_id, node_name, message)

    def _on_batch_started(self, engine_value: str, policy_value: str) -> None:
        self.graph.clear_error_highlights()
        selected_id = self.graph.selected_node_id()
        if selected_id is not None:
            self._refresh_inspector(selected_id)
        self.view.footer.reset()
        self.view.set_running_state(True)
        row_index = self.batch.active_row_index()
        if row_index is not None:
            self.view.log_dock.append_system(
                f"Starting single-row test generation for row {row_index + 1} "
                f"({engine_value}, policy={policy_value})..."
            )
        else:
            self.view.log_dock.append_system(
                f"Starting batch generation ({engine_value}, policy={policy_value})..."
            )

    def _on_batch_stop_requested(self) -> None:
        self.view.log_dock.append_system(
            "Stopping batch generation after active step..."
        )
        self.view.set_stop_pending()

    def _on_worker_timing(self, stats: TimingStats) -> None:
        self.view.footer.update_timings(stats, self.graph.node_names())

    def _on_worker_node_failed(self, record: NodeFailureRecord) -> None:
        self.graph.mark_node_error(record.node_id, True)
        if record.node_id == self.graph.selected_node_id():
            self._refresh_inspector(record.node_id)

    def _on_worker_finished(self, summary: BatchExecutionSummary) -> None:
        self.view.set_running_state(False)
        self.view.footer.update_timings(summary.timings, self.graph.node_names())

        status_parts = [
            f"Batch finished: {summary.succeeded_rows}/{summary.total_rows} succeeded"
        ]
        if summary.failed_rows:
            status_parts.append(
                f"{summary.failed_rows} failed (click red nodes to inspect tracebacks)"
            )
        if summary.aborted:
            status_parts.append("aborted on error policy")
        if summary.stopped_by_user:
            status_parts.append("stopped by user")
        self.view.log_dock.append_system(", ".join(status_parts) + ".")

    def _on_window_closing(self) -> None:
        self.preview.shutdown()
        self.batch.shutdown()
        self.graph.teardown()
