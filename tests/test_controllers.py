from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock

import pytest
from PIL import Image
from PySide6 import QtCore
from PySide6.QtWidgets import QApplication

from psautomater import __main__ as app_main
from psautomater.controllers import (
    BatchController,
    GraphController,
    MainController,
    PipelineWorker,
    PreviewController,
)
from psautomater.models.engine import EngineKind
from psautomater.models.error import NodeErrorPolicy, NodeFailureRecord
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload
from psautomater.models.timing import TimingStats
from psautomater.models.ui import NodeConfigUpdate
from psautomater.services.node.input import PSDTemplateNode, SpreadsheetNode
from psautomater.services.node.output import SaveFileNode
from psautomater.services.node.preprocessor.base import BasePreProcessor
from psautomater.services.node.preprocessor.format_row_node import FormatRowNode
from psautomater.services.node.preprocessor.load_image_node import LoadImageNode
from psautomater.services.node.processor import LayerMapperNode, make_image_port_name
from psautomater.services.node.registry import create_default_registry
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.resources import ImageManager
from psautomater.services.runtime import BatchExecutionSummary, PreviewResult
from psautomater.views import MainInterface
from psautomater.views.dialogs import (
    ErrorInspectorDialog,
    LayerMapperDialog,
    NodeParameterDialog,
    SpreadsheetConfigDialog,
)
from psautomater.views.pipeline_canvas import PipelineCanvasView
from psautomater.views.preview_dock import PreviewDockWidget
from tests.conftest import build_sample_psd, write_xlsx_workbook


def _build_simple_batch_graph(tmp_path: Path) -> tuple[PipelineGraph, Path]:
    wb = write_xlsx_workbook(
        tmp_path / "data.xlsx",
        {"Sheet1": [{"name": "Ada"}]},
    )
    psd = build_sample_psd(tmp_path / "tpl.psd")
    out_dir = tmp_path / "exports"

    graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    sheet = graph.add_node(
        SpreadsheetNode(parameters={"file_path": str(wb), "target_sheet": "Sheet1"})
    )
    tmpl = graph.add_node(PSDTemplateNode(parameters={"template_path": str(psd)}))
    mapper = graph.add_node(
        LayerMapperNode(parameters={"layer_templates": {"FullName": "{name}"}})
    )
    saver = graph.add_node(
        SaveFileNode(
            parameters={
                "output_dir": str(out_dir),
                "filename_template": "out_{row_number}",
                "file_format": "png",
            }
        )
    )
    graph.connect(sheet.node_id, "row", mapper.node_id, "row")
    graph.connect(tmpl.node_id, "psd", mapper.node_id, "psd")
    graph.connect(mapper.node_id, "psd", saver.node_id, "psd")
    graph.connect(sheet.node_id, "row", saver.node_id, "row")
    return graph, out_dir


def test_pipeline_worker_emits_signals_synchronously(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `PipelineWorker.run()` emits telemetry and completion signals."""
    graph, out_dir = _build_simple_batch_graph(tmp_path)
    worker = PipelineWorker(graph=graph, pipeline_dir=tmp_path)

    reports: list[tuple[str, str]] = []
    progress: list[tuple[int, int]] = []
    timings: list[TimingStats] = []
    summaries: list[BatchExecutionSummary] = []

    worker.report_emitted.connect(lambda nid, msg: reports.append((nid, msg)))
    worker.progress_updated.connect(lambda done, total: progress.append((done, total)))
    worker.timing_updated.connect(timings.append)
    worker.batch_finished.connect(summaries.append)

    worker.run()
    assert len(summaries) == 1
    assert summaries[0].succeeded_rows == 1
    assert (out_dir / "out_1.png").is_file()
    assert reports and timings
    assert progress[-1] == (1, 1)


def test_batch_controller_lifecycle_validation_and_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `BatchController` validates before spawning, guards re-entry, and stores failures."""
    registry = create_default_registry()
    controller = BatchController()
    assert controller.is_running() is False

    # Cycle / invalid graph fails synchronously before clearing prior state
    bad_graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    with monkeypatch.context() as ctx:
        ctx.setattr(
            PipelineGraph,
            "topological_order",
            MagicMock(side_effect=ValueError("bad dag")),
        )
        with pytest.raises(ValueError, match="bad dag"):
            controller.start(bad_graph, registry, tmp_path)

    # Record simulated failure & test start/stop/clear
    rec = NodeFailureRecord("n1", "Load", 0, {}, "err", "tb", "now")
    controller._on_worker_node_failed(rec)  # pylint: disable=protected-access
    assert controller.failures_for_node("n1") == [rec]
    controller.clear_failures()
    assert controller.failures_for_node("n1") == []

    graph, _ = _build_simple_batch_graph(tmp_path)
    started: list[tuple[str, str]] = []
    finished: list[BatchExecutionSummary] = []
    controller.batch_started.connect(lambda e, p: started.append((e, p)))
    controller.batch_finished.connect(finished.append)

    controller.start(graph, registry, tmp_path)
    # Re-entrant start while running is a no-op
    if controller.is_running():
        controller.start(graph, registry, tmp_path)
    controller.shutdown(timeout_ms=5000)
    QApplication.processEvents()
    assert started == [("PSDTools", "skip_row")]
    assert len(finished) == 1


def test_preview_controller_scheduling_evaluate_and_toggle(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `PreviewController` idle state, manual evaluation, cache invalidation, and auto toggle."""
    resources = ImageManager()
    dock = PreviewDockWidget(resources=resources)
    controller = PreviewController(view=dock)

    graph, _ = _build_simple_batch_graph(tmp_path)
    mapper = next(n for n in graph.nodes.values() if isinstance(n, LayerMapperNode))

    controller.schedule_preview(graph, None)
    assert controller.evaluate_now() is None

    # Auto disabled -> debounce timer stays inactive until toggled on
    dock._auto_chk.setChecked(False)  # pylint: disable=protected-access
    controller.schedule_preview(
        graph, mapper.node_id, preview_row=0, pipeline_dir=tmp_path
    )
    assert controller._debounce.isActive() is False  # pylint: disable=protected-access
    dock._auto_chk.setChecked(True)  # pylint: disable=protected-access
    assert controller._debounce.isActive() is True  # pylint: disable=protected-access

    res = controller.evaluate_now()
    assert res is not None and res.error_message is None
    assert "Preview:" in dock._title_lbl.text()  # pylint: disable=protected-access

    # Error path renders error message
    bad_graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    bad_sheet = bad_graph.add_node(SpreadsheetNode(parameters={"file_path": ""}))
    controller.schedule_preview(bad_graph, bad_sheet.node_id)
    err_res = controller.evaluate_now()
    assert err_res is not None and err_res.error_message is not None

    controller.force_refresh()
    controller.shutdown(timeout_ms=5000)
    dock.close()


_PREVIEW_GATES: dict[str, tuple[threading.Event, threading.Event]] = {}


class _GatedPreviewNode(BasePreProcessor):
    NODE_TYPE_ID: ClassVar[str] = "test.preprocessors.gated_preview"
    NODE_NAME: ClassVar[str] = "Gated Preview"

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec("gate_id", "Gate", NodeParamKind.STRING, ""),
            NodeParameterSpec("color_r", "Red", NodeParamKind.INT, 10),
        ]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec("image", NodePortType.IMAGE, "Image")]

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        gate_id = str(self.get_parameter("gate_id", ""))
        color_r = int(self.get_parameter("color_r", 10))
        self.report(context, f"rendered:{gate_id}:{color_r}")
        if gate_id in _PREVIEW_GATES:
            started, release = _PREVIEW_GATES[gate_id]
            started.set()
            _ = release.wait(timeout=3.0)
        img = Image.new("RGBA", (16, 16), (color_r, 50, 50, 255))
        return {"image": ImagePayload(image=img, source_name=gate_id)}


def test_preview_controller_async_non_blocking_and_superseding(
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `PreviewController` evaluates off the GUI thread, marshals reports, and supersedes stale runs."""
    _PREVIEW_GATES.clear()
    g1_started, g1_release = threading.Event(), threading.Event()
    g2_started, g2_release = threading.Event(), threading.Event()
    _PREVIEW_GATES["g1"] = (g1_started, g1_release)
    _PREVIEW_GATES["g2"] = (g2_started, g2_release)

    dock = PreviewDockWidget(resources=ImageManager())
    controller = PreviewController(view=dock)

    graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    node = graph.add_node(
        _GatedPreviewNode(parameters={"gate_id": "g1", "color_r": 25})
    )

    report_threads: list[tuple[str, bool]] = []
    completed_results: list[PreviewResult] = []
    main_thread = QApplication.instance().thread()

    def _on_report(_nid: str, msg: str) -> None:
        report_threads.append((msg, QtCore.QThread.currentThread() is main_thread))

    controller.preview_completed.connect(completed_results.append)
    controller.schedule_preview(graph, node.node_id, on_report=_on_report)
    controller.force_refresh()

    assert controller.is_running() is True
    assert (
        dock._status_lbl.text() == "Generating preview..."
    )  # pylint: disable=protected-access
    assert g1_started.wait(timeout=3.0) is True

    # Supersede in-flight g1 with g2 while g1 is still blocked
    node.set_parameter("gate_id", "g2")
    node.set_parameter("color_r", 210)
    controller.force_refresh()
    g1_release.set()

    start_deadline = QtCore.QDeadlineTimer(3000)
    while not g2_started.is_set() and not start_deadline.hasExpired():
        QApplication.processEvents()
    assert g2_started.is_set() is True
    g2_release.set()

    deadline = QtCore.QDeadlineTimer(3000)
    while not completed_results and not deadline.hasExpired():
        QApplication.processEvents()

    assert len(completed_results) == 1
    assert completed_results[0].image is not None
    assert completed_results[0].image.getpixel((0, 0)) == (210, 50, 50, 255)
    assert any(msg == "rendered:g2:210" and on_main for msg, on_main in report_threads)

    controller.shutdown(timeout_ms=5000)
    dock.close()
    _PREVIEW_GATES.clear()


def test_graph_controller_operations_and_discovery(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `GraphController` starter graph, config updates, discovery, and validation rollback."""
    wb = write_xlsx_workbook(
        tmp_path / "sheet.xlsx", {"Main": [{"Student Name": "Ada"}]}
    )
    psd = build_sample_psd(tmp_path / "card.psd")

    resources = ImageManager()
    registry = create_default_registry()
    canvas = PipelineCanvasView(resources=resources)
    controller = GraphController(canvas=canvas, registry=registry)

    controller.create_starter_pipeline(EngineKind.PSDTOOLS)
    assert len(controller.pipeline.nodes) == 4
    assert len(controller.palette_items_for_engine(EngineKind.PSDTOOLS)) == 14
    assert len(controller.palette_items_for_engine(EngineKind.COM)) == 14

    sheet = next(
        n for n in controller.pipeline.nodes.values() if isinstance(n, SpreadsheetNode)
    )
    tmpl = next(
        n for n in controller.pipeline.nodes.values() if isinstance(n, PSDTemplateNode)
    )
    mapper = next(
        n for n in controller.pipeline.nodes.values() if isinstance(n, LayerMapperNode)
    )
    sheet.set_parameter("file_path", str(wb))
    sheet.set_parameter("target_sheet", "Main")
    tmpl.set_parameter("template_path", str(psd))

    assert controller.discover_upstream_template_path(mapper.node_id) == psd.resolve()
    assert "Student Name" in controller.discover_upstream_columns(mapper.node_id)
    assert "row_number" in controller.discover_upstream_columns(mapper.node_id)
    assert "FullName" in controller.discover_layer_suggestions(mapper.node_id)

    avatar_port = make_image_port_name("Avatar")
    updated = controller.apply_node_config(
        mapper.node_id,
        NodeConfigUpdate(
            name="Renamed Mapper",
            enabled=False,
            parameters={"wired_image_layers": {avatar_port: "Avatar"}},
        ),
    )
    assert updated is not None and updated.name == "Renamed Mapper"
    assert controller.update_node_metadata(mapper.node_id, "", True) is updated
    assert updated.name == "Renamed Mapper"

    snapshot = controller.build_config_snapshot(mapper.node_id)
    inspector = controller.build_inspector_state(mapper.node_id, failure_count=2)
    assert snapshot is not None and inspector is not None
    assert inspector.failure_count == 2
    assert controller.build_inspector_state(None) is None

    controller.set_preview_row_on_inputs(3)
    assert controller.get_preview_row_from_inputs() == 3

    controller.mark_node_error(mapper.node_id, True)
    controller.clear_error_highlights()
    controller.set_error_policy(NodeErrorPolicy.ABORT)
    assert controller.pipeline.error_policy == NodeErrorPolicy.ABORT

    warnings: list[str] = []
    controller.validation_warning.connect(warnings.append)
    fmt = controller.add_node(FormatRowNode.NODE_TYPE_ID)
    controller._handle_connection_requested(  # pylint: disable=protected-access
        tmpl.node_id, "psd", fmt.node_id, "row"
    )
    assert len(warnings) == 1

    controller._handle_disconnection_requested(  # pylint: disable=protected-access
        sheet.node_id, "row", mapper.node_id, "row"
    )
    controller._handle_nodes_deleted([fmt.node_id])  # pylint: disable=protected-access
    assert fmt.node_id not in controller.pipeline.nodes
    controller.teardown()


def test_main_controller_workflows_and_dialogs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `MainController` node addition, file ops, dialog dispatch, and batch hooks."""
    wb = write_xlsx_workbook(tmp_path / "data.xlsx", {"Sheet1": [{"name": "Ada"}]})
    psd = build_sample_psd(tmp_path / "tpl.psd")

    resources = ImageManager()
    view = MainInterface(resources=resources, available_engines=[EngineKind.PSDTOOLS])
    controller = MainController(
        view=view, registry=create_default_registry(), parent=view
    )
    controller.initialize(EngineKind.PSDTOOLS)

    added_id = controller.add_node_from_palette(LoadImageNode.NODE_TYPE_ID)
    assert added_id is not None

    sheet = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, SpreadsheetNode)
    )
    tmpl = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, PSDTemplateNode)
    )
    mapper = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, LayerMapperNode)
    )
    sheet.set_parameter("file_path", str(wb))
    sheet.set_parameter("target_sheet", "Sheet1")
    tmpl.set_parameter("template_path", str(psd))

    # Dispatch all three config dialog classes with mocked .exec()
    monkeypatch.setattr(SpreadsheetConfigDialog, "exec", lambda self: 0)
    monkeypatch.setattr(LayerMapperDialog, "exec", lambda self: 0)
    monkeypatch.setattr(NodeParameterDialog, "exec", lambda self: 0)
    monkeypatch.setattr(ErrorInspectorDialog, "exec", lambda self: 0)

    controller.open_node_configuration(sheet.node_id)
    controller.open_node_configuration(mapper.node_id)
    controller.open_node_configuration(added_id)

    # Save, reset, load valid and invalid pipelines
    saved = controller.save_pipeline_to(tmp_path / "flow")
    assert saved.is_file()
    controller.save_pipeline()
    controller.prompt_new_pipeline()
    assert len(controller.graph.pipeline.nodes) == 4
    assert controller.load_pipeline_file(saved) is True
    assert len(controller.graph.pipeline.nodes) == 5

    errors_shown: list[str] = []
    monkeypatch.setattr(view, "show_error", lambda title, msg: errors_shown.append(msg))
    assert controller.load_pipeline_file(tmp_path / "missing.psapipeline") is False
    assert len(errors_shown) == 1

    # Simulated failure & ErrorInspectorDialog dispatch
    rec = NodeFailureRecord(added_id, "Load Image", 0, {"a": "1"}, "err", "tb", "now")
    controller.batch._on_worker_node_failed(rec)  # pylint: disable=protected-access
    controller._on_worker_node_failed(rec)  # pylint: disable=protected-access
    controller.show_node_errors(added_id)

    # Engine & policy changes (including invalid inputs)
    warnings_shown: list[str] = []
    monkeypatch.setattr(view, "show_warning", lambda t, m: warnings_shown.append(m))
    controller._on_error_policy_changed("abort")  # pylint: disable=protected-access
    assert controller.graph.pipeline.error_policy == NodeErrorPolicy.ABORT
    controller._on_error_policy_changed("invalid")  # pylint: disable=protected-access
    assert controller.graph.pipeline.error_policy == NodeErrorPolicy.ABORT
    controller._on_engine_change_requested(
        "invalid"
    )  # pylint: disable=protected-access

    # Summary formatting hook
    controller._on_worker_finished(  # pylint: disable=protected-access
        BatchExecutionSummary(
            total_rows=2,
            succeeded_rows=1,
            failed_rows=1,
            aborted=True,
            stopped_by_user=True,
        )
    )
    assert "aborted on error policy" in view.log_dock.log_text()

    view.close()
    QApplication.processEvents()


def test_app_main_entry_point_wires_application_and_returns_exit_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `psautomater.__main__.main` configures logger, initializes MVC, and returns exec code."""
    sink_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        app_main.logger,
        "add",
        lambda path, **kw: sink_calls.append({"path": path, **kw}),
    )
    monkeypatch.setattr(sys, "argv", ["psautomater", "--debug"])

    fake_screen = MagicMock()
    fake_screen.availableGeometry.return_value = QtCore.QRect(0, 0, 1920, 1080)
    fake_screen.size.return_value = QtCore.QSize(1920, 1080)
    fake_app = MagicMock()
    fake_app.primaryScreen.return_value = fake_screen
    fake_app.exec.return_value = 7

    fake_widget = MagicMock()
    fake_controller = MagicMock()

    monkeypatch.setattr(app_main, "QApplication", lambda argv: fake_app)
    monkeypatch.setattr(app_main.resources, "ImageManager", lambda: MagicMock())
    monkeypatch.setattr(app_main, "MainInterface", lambda **_kw: fake_widget)
    monkeypatch.setattr(app_main, "MainController", lambda **_kw: fake_controller)

    code = app_main.main()
    assert code == 7
    assert sink_calls[0]["level"] == "DEBUG"
    fake_controller.initialize.assert_called_once()
    fake_widget.show.assert_called_once()


def test_controllers_delete_node_removes_connections_and_respects_batch_guard(
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `GraphController.remove_node` and `MainController.delete_node`/`delete_nodes`."""
    resources = ImageManager()
    view = MainInterface(resources=resources, available_engines=[EngineKind.PSDTOOLS])
    controller = MainController(
        view=view, registry=create_default_registry(), parent=view
    )
    controller.initialize(EngineKind.PSDTOOLS)

    added_id = controller.add_node_from_palette(LoadImageNode.NODE_TYPE_ID)
    assert added_id is not None
    sheet = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, SpreadsheetNode)
    )
    controller.graph.connect_nodes(sheet.node_id, "row", added_id, "row")

    mutated: list[bool] = []
    controller.graph.graph_mutated.connect(lambda: mutated.append(True))
    assert controller.graph.remove_node("unknown_id") is None

    # Guarded during active batch execution
    monkeypatch.setattr(controller.batch, "is_running", lambda: True)
    assert controller.delete_node(added_id) is False
    assert added_id in controller.graph.pipeline.nodes

    # Allowed when idle
    monkeypatch.setattr(controller.batch, "is_running", lambda: False)
    assert controller.delete_node(added_id) is True
    assert added_id not in controller.graph.pipeline.nodes
    assert all(
        conn.to_node != added_id and conn.from_node != added_id
        for conn in controller.graph.pipeline.connections
    )
    assert mutated
    assert (
        view.sidebar._delete_btn.isEnabled() is False
    )  # pylint: disable=protected-access
    assert "Deleted node 'Load Image from Column'." in view.log_dock.log_text()

    view.close()
    QApplication.processEvents()


def test_starter_nodes_cannot_be_deleted_unless_duplicated(
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify the starter nodes resist deletion until duplicated."""
    resources = ImageManager()
    view = MainInterface(resources=resources, available_engines=[EngineKind.PSDTOOLS])
    controller = MainController(
        view=view, registry=create_default_registry(), parent=view
    )
    controller.initialize(EngineKind.PSDTOOLS)

    starter_nodes = list(controller.graph.pipeline.nodes.values())
    assert len(starter_nodes) == 4
    for starter in starter_nodes:
        assert controller.graph.is_node_deletable(starter.node_id) is False
        state = controller.graph.build_inspector_state(starter.node_id)
        assert state is not None and state.can_delete is False
        assert controller.graph.remove_node(starter.node_id) is None
        assert controller.delete_node(starter.node_id) is False
        assert starter.node_id in controller.graph.pipeline.nodes
        assert (
            f"Cannot delete required node '{starter.name}'." in view.log_dock.log_text()
        )

    # Adding a duplicate SaveFileNode allows deleting one copy, leaving the last protected
    extra_save_id = controller.add_node_from_palette(SaveFileNode.NODE_TYPE_ID)
    assert extra_save_id is not None
    orig_save = next(n for n in starter_nodes if isinstance(n, SaveFileNode))
    assert controller.graph.is_node_deletable(orig_save.node_id) is True
    assert controller.graph.is_node_deletable(extra_save_id) is True

    assert controller.delete_node(extra_save_id) is True
    assert extra_save_id not in controller.graph.pipeline.nodes
    assert controller.graph.is_node_deletable(orig_save.node_id) is False
    assert controller.delete_node(orig_save.node_id) is False

    view.close()
    QApplication.processEvents()


def test_main_controller_process_one_runs_single_row_and_writes_output(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify clicking Process One executes only the selected Preview Row with the active engine."""
    wb = write_xlsx_workbook(
        tmp_path / "data.xlsx",
        {"Sheet1": [{"name": "Ada"}, {"name": "Grace"}, {"name": "Linus"}]},
    )
    psd = build_sample_psd(tmp_path / "tpl.psd")
    out_dir = tmp_path / "single_exports"

    resources = ImageManager()
    view = MainInterface(resources=resources, available_engines=[EngineKind.PSDTOOLS])
    controller = MainController(
        view=view, registry=create_default_registry(), parent=view
    )
    controller.initialize(EngineKind.PSDTOOLS)

    sheet = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, SpreadsheetNode)
    )
    tmpl = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, PSDTemplateNode)
    )
    mapper = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, LayerMapperNode)
    )
    saver = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, SaveFileNode)
    )
    sheet.set_parameter("file_path", str(wb))
    sheet.set_parameter("target_sheet", "Sheet1")
    tmpl.set_parameter("template_path", str(psd))
    mapper.set_parameter("layer_templates", {"FullName": "{name}"})
    saver.set_parameter("output_dir", str(out_dir))
    saver.set_parameter("filename_template", "row_{row_number}")
    saver.set_parameter("file_format", "png")

    active_rows_seen: list[int | None] = []
    summaries: list[BatchExecutionSummary] = []
    controller.batch.batch_started.connect(
        lambda _eng, _pol: active_rows_seen.append(controller.batch.active_row_index())
    )
    controller.batch.batch_finished.connect(summaries.append)

    view.sidebar.set_preview_row_value(1)
    view._process_one_btn.click()  # pylint: disable=protected-access

    deadline = QtCore.QDeadlineTimer(5000)
    while not summaries and not deadline.hasExpired():
        QApplication.processEvents()

    assert len(summaries) == 1
    assert active_rows_seen == [1]
    assert controller.batch.active_row_index() is None
    assert summaries[0].total_rows == 1
    assert summaries[0].succeeded_rows == 1
    assert (out_dir / "row_2.png").is_file()
    assert not (out_dir / "row_1.png").exists()
    assert not (out_dir / "row_3.png").exists()
    assert "Starting single-row test generation for row 2" in view.log_dock.log_text()

    view.close()
    QApplication.processEvents()
