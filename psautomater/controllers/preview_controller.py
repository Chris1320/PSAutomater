from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6 import QtCore

from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.runtime import PreviewEvaluator, PreviewResult
from psautomater.views.preview_dock import PreviewDockWidget


class PreviewController(QtCore.QObject):
    """Drives debounced live preview evaluation for `PreviewDockWidget`."""

    def __init__(
        self,
        view: PreviewDockWidget,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._view = view
        self._evaluator = PreviewEvaluator()

        self._pending_graph: PipelineGraph | None = None
        self._pending_node_id: str | None = None
        self._pending_row: int = 0
        self._pending_dir: Path | None = None
        self._pending_report: Callable[[str, str], None] | None = None

        self._debounce = QtCore.QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        _ = self._debounce.timeout.connect(self._run_pending_preview)

        _ = self._view.refresh_requested.connect(self.force_refresh)
        _ = self._view.auto_toggled.connect(self._on_auto_toggled)

    def invalidate_cache(self) -> None:
        """Clear cached upstream preview outputs."""
        self._evaluator.clear_cache()

    def schedule_preview(
        self,
        graph: PipelineGraph,
        node_id: str | None,
        preview_row: int = 0,
        pipeline_dir: Path | None = None,
        on_report: Callable[[str, str], None] | None = None,
    ) -> None:
        """Debounce and schedule an upstream preview evaluation for `node_id`."""
        self._pending_graph = graph
        self._pending_node_id = node_id
        self._pending_row = preview_row
        self._pending_dir = pipeline_dir
        self._pending_report = on_report

        if node_id is None or node_id not in graph.nodes:
            self._debounce.stop()
            self._view.show_idle()
            return

        if self._view.is_auto_enabled():
            self._debounce.start()

    def evaluate_now(self) -> PreviewResult | None:
        """Execute any pending preview request immediately and return its result."""
        self._debounce.stop()
        return self._run_pending_preview()

    def force_refresh(self) -> None:
        """Invalidate the preview cache and run the pending evaluation immediately."""
        self.invalidate_cache()
        _ = self.evaluate_now()

    def _on_auto_toggled(self, enabled: bool) -> None:
        if (
            enabled
            and self._pending_graph is not None
            and self._pending_node_id is not None
            and self._pending_node_id in self._pending_graph.nodes
        ):
            self._debounce.start()

    def _run_pending_preview(self) -> PreviewResult | None:
        if (
            self._pending_graph is None
            or self._pending_node_id is None
            or self._pending_node_id not in self._pending_graph.nodes
        ):
            return None

        node = self._pending_graph.nodes[self._pending_node_id]
        self._view.set_title(f"Preview: {node.name}")

        result = self._evaluator.evaluate(
            graph=self._pending_graph,
            target_node_id=self._pending_node_id,
            preview_row_index=self._pending_row,
            pipeline_dir=self._pending_dir,
            on_report=self._pending_report,
        )

        if result.error_message:
            self._view.show_message(
                result.summary_text, result.summary_text, is_error=True
            )
        elif result.image is not None:
            status = (
                f"{result.summary_text} | "
                f"{result.image.width}x{result.image.height} px"
            )
            self._view.show_image(result.image, status)
        else:
            self._view.show_message(
                "Node produced no previewable image or row payload.",
                result.summary_text,
                is_error=False,
            )

        return result
