from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication, QLineEdit

from psautomater.controllers import MainController, PipelineWorker
from psautomater.models.engine import EngineKind
from psautomater.models.error import NodeErrorPolicy, NodeFailureRecord
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.psd import PSDLayerSummary
from psautomater.models.timing import TimingStats
from psautomater.models.ui import (
    LayerMapperContext,
    NodeConfigSnapshot,
    NodeConfigUpdate,
    NodeInspectorState,
    NodePaletteItem,
    NodeTypeDescriptor,
    NodeVisualState,
)
from psautomater.services.data_reader.spreadsheet import SpreadsheetReader
from psautomater.services.node.input import PSDTemplateNode, SpreadsheetNode
from psautomater.services.node.output import SaveFileNode
from psautomater.services.node.preprocessor.load_image_node import LoadImageNode
from psautomater.services.node.processor import LayerMapperNode, make_image_port_name
from psautomater.services.node.registry import create_default_registry
from psautomater.services.resources import ImageManager
from psautomater.views import MainInterface
from psautomater.views._qt_compat import LooseVersion, install_nodegraphqt_compat
from psautomater.views._qt_utils import pil_to_qpixmap
from psautomater.views.dialogs import (
    BaseNodeConfigDialog,
    ErrorInspectorDialog,
    LayerMapperDialog,
    NodeParameterDialog,
    SheetSelectionDialog,
    SpreadsheetConfigDialog,
)
from psautomater.views.dialogs.layer_mapper_dialog import TemplateTextEdit
from psautomater.views.dialogs.parameter_dialog import KeyValueTableEditor
from psautomater.views.graph_bridge import PipelineGraphBridge
from psautomater.views.log_dock import LogDockWidget
from psautomater.views.pipeline_canvas import PipelineCanvasView
from psautomater.views.preview_dock import PreviewDockWidget
from psautomater.views.sheet_selection import (
    SheetSelectionDialog as LegacySheetSelectionDialog,
)
from psautomater.views.sidebar import NodeSidebarWidget
from psautomater.views.telemetry_footer_bar import TelemetryFooterBar
from tests.conftest import build_sample_psd, write_xlsx_workbook


def test_qt_compat_and_pil_to_qpixmap(
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `LooseVersion`, `install_nodegraphqt_compat`, and `pil_to_qpixmap`."""
    install_nodegraphqt_compat()
    assert LooseVersion("1.2.0") == LooseVersion("1.2.0")
    assert LooseVersion("1.2.0") < LooseVersion("1.10.0")
    assert LooseVersion("1.2a") < LooseVersion("1.2b")
    assert str(LooseVersion("2.0.1")) == "2.0.1"
    assert "LooseVersion('2.0.1')" in repr(LooseVersion("2.0.1"))

    pix = pil_to_qpixmap(Image.new("RGB", (24, 12), (10, 20, 30)))
    assert not pix.isNull()
    assert (pix.width(), pix.height()) == (24, 12)


def test_main_interface_and_docks_and_footer_widgets(
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `MainInterface`, `NodeSidebarWidget`, `PreviewDockWidget`, `LogDockWidget`, `TelemetryFooterBar`."""
    resources = ImageManager()
    win = MainInterface(
        resources=resources,
        available_engines=[EngineKind.PSDTOOLS, EngineKind.COM],
    )
    win.set_active_engine(EngineKind.COM)
    win.set_error_policy(NodeErrorPolicy.ABORT)
    win.set_pipeline_title("demo.psapipeline")
    assert "demo.psapipeline" in win.windowTitle()

    process_one_clicks: list[bool] = []
    win.process_one_requested.connect(lambda: process_one_clicks.append(True))
    assert win._process_one_btn.isEnabled() is True  # pylint: disable=protected-access
    win._process_one_btn.click()  # pylint: disable=protected-access
    assert process_one_clicks == [True]

    win.set_running_state(True)
    assert win.sidebar.isEnabled() is False
    assert win._process_one_btn.isEnabled() is False  # pylint: disable=protected-access
    win.set_stop_pending()
    win.set_running_state(False)
    assert win.sidebar.isEnabled() is True
    assert win._process_one_btn.isEnabled() is True  # pylint: disable=protected-access

    closed_signals: list[bool] = []
    win.window_closing.connect(lambda: closed_signals.append(True))
    win.close()
    assert closed_signals == [True]

    # Sidebar widget
    sidebar = NodeSidebarWidget(resources=resources)
    sidebar.set_palette_items(
        [
            NodePaletteItem(
                "id1", "Load Image", NodeCategory.PREPROCESSOR, "Load", "1.0.0", "icon"
            ),
            NodePaletteItem(
                "id2", "Save File", NodeCategory.OUTPUT, "Export", "1.0.0", "output"
            ),
        ]
    )
    sidebar._search_edit.setText("load")  # pylint: disable=protected-access
    assert sidebar._tree.topLevelItemCount() == 1  # pylint: disable=protected-access

    edited: list[tuple[str, str, bool]] = []
    sidebar.node_metadata_edited.connect(
        lambda nid, nm, en: edited.append((nid, nm, en))
    )
    sidebar.set_selected_node(
        NodeInspectorState("n1", "Loader", NodeCategory.PREPROCESSOR, "1.0.0", True, 2)
    )
    assert sidebar._errors_btn.isEnabled() is True  # pylint: disable=protected-access
    sidebar._name_edit.setText("Updated")  # pylint: disable=protected-access
    sidebar._on_inspector_edited()  # pylint: disable=protected-access
    assert edited == [("n1", "Updated", True)]
    sidebar.set_preview_row_value(-5)
    assert sidebar.preview_row_value() == 0

    # PreviewDockWidget
    preview = PreviewDockWidget(resources=resources)
    assert preview.is_auto_enabled() is True
    preview.show_loading(title="Preview: Node", status_text="Generating preview...")
    assert (
        preview._title_lbl.text() == "Preview: Node"
    )  # pylint: disable=protected-access
    assert (
        preview._status_lbl.text() == "Generating preview..."
    )  # pylint: disable=protected-access
    preview.set_title("Preview: Node")
    preview.show_image(Image.new("RGBA", (64, 64), (20, 40, 60, 255)), "ok")
    preview.show_message("msg", "status", is_error=True)
    preview.show_idle()

    # LogDockWidget
    logs = LogDockWidget()
    logs.append_system("sys")
    logs.append_report("n1", "Node1", "hello")
    logs.set_selected_node_id("n1")
    selected_idx = logs._filter_combo.findData(
        LogDockWidget._SELECTED_FILTER
    )  # pylint: disable=protected-access
    logs._filter_combo.setCurrentIndex(selected_idx)  # pylint: disable=protected-access
    assert "hello" in logs.log_text()
    assert "sys" not in logs.log_text()
    logs.clear_logs()
    assert logs.log_text() == ""

    # TelemetryFooterBar
    footer = TelemetryFooterBar()
    footer.reset()
    footer.update_progress(2, 5)
    assert footer.progress_bar.value() == 2
    footer.update_timings(
        TimingStats(
            last_node_id="n1",
            last_node_duration=0.05,
            avg_node_times={"n1": 0.04},
            completed_generations=1,
            last_generation_duration=0.1,
            avg_generation_duration=0.1,
        ),
        {"n1": "Loader"},
    )
    summary = footer.timing_summary_text()
    assert "50.0 ms" in summary and "100.0 ms" in summary


def test_graph_bridge_legacy_adapter(
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `PipelineGraphBridge` starter pipeline, invalid wire rollback, and error highlight."""
    warnings: list[str] = []
    bridge = PipelineGraphBridge(
        registry=create_default_registry(),
        resource_manager=ImageManager(),
        on_validation_warning=warnings.append,
    )
    bridge.create_starter_pipeline(EngineKind.PSDTOOLS)
    assert len(bridge.pipeline.nodes) == 4
    assert len(bridge.pipeline.connections) == 4

    tmpl = next(
        n for n in bridge.pipeline.nodes.values() if isinstance(n, PSDTemplateNode)
    )
    saver = next(
        n for n in bridge.pipeline.nodes.values() if isinstance(n, SaveFileNode)
    )
    bridge.mark_node_error(tmpl.node_id, True)
    bridge.clear_error_highlights()

    # Invalid connection through private handler triggers rollback + warning
    src_visual = bridge._domain_to_visual[
        tmpl.node_id
    ]  # pylint: disable=protected-access
    dst_visual = bridge._domain_to_visual[
        saver.node_id
    ]  # pylint: disable=protected-access
    bridge._handle_port_connected(  # pylint: disable=protected-access
        dst_visual.get_input("row"), src_visual.get_output("psd")
    )
    assert len(warnings) == 1


def test_dialogs_apply_rollback_and_editors(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `BaseNodeConfigDialog`, `NodeParameterDialog`, `SpreadsheetConfigDialog`, `LayerMapperDialog`, `ErrorInspectorDialog`, and `SheetSelectionDialog`."""
    wb = write_xlsx_workbook(
        tmp_path / "sheets.xlsx",
        {"Alpha": [{"col1": "v1"}], "Beta": [{"col1": "v2"}]},
    )

    # KeyValueTableEditor + BaseNodeConfigDialog rollback on reject after apply
    kv = KeyValueTableEditor({"k1": "v1", "  ": "ignored"})
    assert kv.to_dict() == {"k1": "v1"}

    all_kinds_snapshot = NodeConfigSnapshot(
        node_id="n1",
        type_id="test.all",
        version_str="1.0.0",
        name="All Kinds",
        enabled=True,
        description="Test description",
        parameter_specs=(
            NodeParameterSpec("b", "Bool", NodeParamKind.BOOL, True),
            NodeParameterSpec(
                "i", "Int", NodeParamKind.INT, 5, min_value=0, max_value=10
            ),
            NodeParameterSpec(
                "f", "Float", NodeParamKind.FLOAT, 1.5, min_value=0.0, max_value=5.0
            ),
            NodeParameterSpec(
                "c", "Choice", NodeParamKind.CHOICE, "a", choices=("a", "b")
            ),
            NodeParameterSpec("m", "Multiline", NodeParamKind.MULTILINE, "line1"),
            NodeParameterSpec("fp", "File", NodeParamKind.FILE_OPEN, "x.png"),
            NodeParameterSpec("dp", "Dir", NodeParamKind.DIR_PATH, "out"),
            NodeParameterSpec("jd", "Dict", NodeParamKind.JSON_DICT, {"k": "v"}),
            NodeParameterSpec("layer_name", "Layer", NodeParamKind.STRING, "FullName"),
        ),
        parameters={
            "b": True,
            "i": 5,
            "f": 1.5,
            "c": "a",
            "m": "line1",
            "fp": "x.png",
            "dp": "out",
            "jd": {"k": "v"},
            "layer_name": "FullName",
        },
    )
    p_dlg = NodeParameterDialog(
        snapshot=all_kinds_snapshot, layer_suggestions=["FullName", "Avatar"]
    )
    emitted: list[NodeConfigUpdate] = []
    p_dlg.config_applied.connect(emitted.append)
    p_dlg._name_edit.setText("Modified Name")  # pylint: disable=protected-access
    p_dlg.apply_changes()
    assert emitted[-1].name == "Modified Name"
    p_dlg._on_reject()  # pylint: disable=protected-access
    assert emitted[-1].name == "All Kinds"

    # BaseNodeConfigDialog abstract guard
    base_dlg = BaseNodeConfigDialog(snapshot=all_kinds_snapshot)
    assert base_dlg.create_standard_buttons() is not None

    # SpreadsheetConfigDialog
    sp_snapshot = NodeConfigSnapshot(
        node_id="s1",
        type_id=SpreadsheetNode.NODE_TYPE_ID,
        version_str="1.0.0",
        name="Spreadsheet",
        enabled=True,
        description="",
        parameter_specs=(),
        parameters={"file_path": str(wb), "target_sheet": "Alpha", "preview_row": 0},
    )
    sp_dlg = SpreadsheetConfigDialog(
        snapshot=sp_snapshot,
        load_sheets=lambda path: SpreadsheetReader(path).get_data(),
    )
    sp_update = sp_dlg.build_update()
    assert sp_update.parameters["target_sheet"] == "Alpha"

    # SheetSelectionDialog (active and legacy)
    sheets = SpreadsheetReader(wb).get_data()
    sel_dlg = SheetSelectionDialog(sheets)
    assert sel_dlg.get_selected_sheet() == "Alpha"
    legacy_sel = LegacySheetSelectionDialog(sheets)
    assert legacy_sel.get_selected_sheet() == "Alpha"

    # LayerMapperDialog + TemplateTextEdit
    tpl_edit = TemplateTextEdit(columns=["FullName", "BadgeID"])
    tpl_edit.setPlainText("Hi {Fu")
    cursor = tpl_edit.textCursor()
    cursor.setPosition(len("Hi {Fu"))
    tpl_edit.setTextCursor(cursor)
    tpl_edit._insert_completion("FullName")  # pylint: disable=protected-access
    assert tpl_edit.toPlainText() == "Hi {FullName}"

    lm_snapshot = NodeConfigSnapshot(
        node_id="m1",
        type_id=LayerMapperNode.NODE_TYPE_ID,
        version_str="1.0.0",
        name="Layer Mapper",
        enabled=True,
        description="",
        parameter_specs=(),
        parameters={
            "layer_templates": {"OrphanText": "{col}"},
            "wired_image_layers": {"img_OrphanImg": "OrphanImg"},
            "preserve_bounds": True,
            "image_fit_mode": "fit",
            "layer_fit_modes": {},
        },
    )
    lm_ctx = LayerMapperContext(
        template_name="card.psd",
        columns=("name", "photo"),
        layers=(
            PSDLayerSummary("FullName", "type", True, 100.0, text="Placeholder"),
            PSDLayerSummary("Avatar", "pixel", True, 100.0),
        ),
    )
    lm_dlg = LayerMapperDialog(
        snapshot=lm_snapshot,
        context=lm_ctx,
        render_thumbnail=lambda _name: Image.new("RGBA", (32, 32), (255, 0, 0, 255)),
        make_port_name=make_image_port_name,
    )
    lm_dlg._table.selectRow(1)  # pylint: disable=protected-access
    mode_idx = lm_dlg._mode_combo.findData(
        "image_port"
    )  # pylint: disable=protected-access
    lm_dlg._mode_combo.setCurrentIndex(mode_idx)  # pylint: disable=protected-access
    fit_idx = lm_dlg._fit_combo.findData("stretch")  # pylint: disable=protected-access
    lm_dlg._fit_combo.setCurrentIndex(fit_idx)  # pylint: disable=protected-access
    lm_update = lm_dlg.build_update()
    assert lm_update.parameters["layer_fit_modes"]["Avatar"] == "stretch"

    # ErrorInspectorDialog
    err_dlg = ErrorInspectorDialog(
        node_name="Load Image",
        failures=[
            NodeFailureRecord(
                node_id="node_1",
                node_name="Load Image",
                row_index=2,
                row_data={"photo": "bad.png"},
                error_message="Image file not found",
                stack_trace="Traceback (most recent call last):\nFileNotFoundError",
                timestamp="2026-10-31 02:30:00",
            )
        ],
    )
    assert err_dlg.windowTitle() == "Node Failures - Load Image"
    assert (
        "Image file not found" in err_dlg._summary_lbl.text()
    )  # pylint: disable=protected-access
    err_dlg._copy_trace()  # pylint: disable=protected-access
    clipboard = QApplication.clipboard()
    assert clipboard is not None
    assert "FileNotFoundError" in clipboard.text()
    assert "photo: bad.png" in clipboard.text()


def test_end_to_end_mvc_pipeline_lifecycle_and_preview(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify full MVC lifecycle: starter graph, node add, preview, save/load, and batch run."""
    img_path = tmp_path / "avatar.png"
    Image.new("RGBA", (96, 96), (30, 160, 90, 255)).save(img_path)
    wb = write_xlsx_workbook(
        tmp_path / "roster.xlsx",
        {"Sheet1": [{"name": "Barbara Liskov", "photo": "avatar.png"}]},
    )
    psd = build_sample_psd(tmp_path / "badge.psd")

    view = MainInterface(
        resources=ImageManager(), available_engines=[EngineKind.PSDTOOLS]
    )
    controller = MainController(
        view=view, registry=create_default_registry(), parent=view
    )
    controller.initialize(EngineKind.PSDTOOLS)
    assert len(controller.graph.pipeline.nodes) == 4
    assert len(controller.graph.pipeline.connections) == 4

    added_id = controller.add_node_from_palette(LoadImageNode.NODE_TYPE_ID)
    assert added_id is not None
    assert len(controller.graph.pipeline.nodes) == 5

    sheet_node = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, SpreadsheetNode)
    )
    tmpl_node = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, PSDTemplateNode)
    )
    mapper_node = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, LayerMapperNode)
    )
    save_node = next(
        n
        for n in controller.graph.pipeline.nodes.values()
        if isinstance(n, SaveFileNode)
    )

    sheet_node.set_parameter("file_path", str(wb))
    sheet_node.set_parameter("target_sheet", "Sheet1")
    tmpl_node.set_parameter("template_path", str(psd))
    avatar_port = make_image_port_name("Avatar")
    mapper_node.set_parameter("layer_templates", {"FullName": "{name}"})
    mapper_node.set_parameter("wired_image_layers", {avatar_port: "Avatar"})
    save_node.set_parameter("output_dir", str(tmp_path / "exports"))
    save_node.set_parameter("file_format", "png")

    controller.graph.apply_node_config(
        mapper_node.node_id,
        NodeConfigUpdate(
            name=mapper_node.name,
            enabled=True,
            parameters=dict(mapper_node.parameters),
        ),
    )
    controller.graph.connect_nodes(sheet_node.node_id, "row", added_id, "row")
    controller.graph.connect_nodes(added_id, "image", mapper_node.node_id, avatar_port)

    controller.preview.schedule_preview(
        graph=controller.graph.pipeline,
        node_id=mapper_node.node_id,
        preview_row=0,
        pipeline_dir=tmp_path,
    )
    preview_res = controller.preview.evaluate_now()
    assert preview_res is not None
    assert preview_res.error_message is None
    assert preview_res.image is not None

    saved_pipeline = controller.save_pipeline_to(tmp_path / "saved_flow.psapipeline")
    assert saved_pipeline.is_file()

    controller.reset_to_starter_pipeline(EngineKind.PSDTOOLS)
    assert len(controller.graph.pipeline.nodes) == 4
    assert controller.load_pipeline_file(saved_pipeline) is True
    assert len(controller.graph.pipeline.nodes) == 5

    worker = PipelineWorker(graph=controller.graph.pipeline, pipeline_dir=tmp_path)
    summaries = []
    worker.batch_finished.connect(summaries.append)
    worker.run()
    assert len(summaries) == 1
    assert summaries[0].succeeded_rows == 1
    assert (tmp_path / "exports" / "output_1.png").is_file()
    view.close()
    QApplication.processEvents()


def test_sidebar_and_canvas_node_deletion_ui(
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify delete icon loading, sidebar Delete Node button, and canvas delete actions."""
    resources = ImageManager()
    assert "delete" in resources
    assert not resources.icon("delete").isNull()

    sidebar = NodeSidebarWidget(resources=resources)
    assert sidebar._delete_btn.isEnabled() is False  # pylint: disable=protected-access
    assert sidebar._delete_btn.styleSheet() == ""  # pylint: disable=protected-access
    sidebar.set_selected_node(
        NodeInspectorState("n1", "Loader", NodeCategory.PREPROCESSOR, "1.0.0", True, 0)
    )
    assert sidebar._delete_btn.isEnabled() is True  # pylint: disable=protected-access
    assert sidebar._delete_btn.styleSheet() != ""  # pylint: disable=protected-access

    sidebar_deletes: list[str] = []
    sidebar.delete_requested.connect(sidebar_deletes.append)
    sidebar._delete_btn.click()  # pylint: disable=protected-access
    assert sidebar_deletes == ["n1"]

    sidebar.set_selected_node(
        NodeInspectorState(
            "n_req",
            "Spreadsheet",
            NodeCategory.INPUT,
            "1.0.0",
            True,
            0,
            can_delete=False,
        )
    )
    assert sidebar._delete_btn.isEnabled() is False  # pylint: disable=protected-access
    assert sidebar._delete_btn.styleSheet() == ""  # pylint: disable=protected-access
    assert (
        "Starter nodes cannot be deleted." in sidebar._delete_btn.toolTip()
    )  # pylint: disable=protected-access

    canvas = PipelineCanvasView(resources=resources)
    desc = NodeTypeDescriptor(
        type_id="psautomater.preprocessor.load_image",
        name="Load Image",
        category=NodeCategory.PREPROCESSOR,
        input_ports=(),
        output_ports=(),
    )
    canvas.register_node_type(desc)
    canvas.add_node(
        NodeVisualState(
            node_id="dom_1",
            type_id=desc.type_id,
            name="Load Image",
            category=desc.category,
            enabled=True,
            pos=(10.0, 20.0),
            icon_name="preprocessor_node",
            input_ports=(),
        )
    )

    canvas_deletes: list[list[str]] = []
    canvas.delete_requested.connect(canvas_deletes.append)
    v_node = canvas._domain_to_visual["dom_1"]  # pylint: disable=protected-access
    canvas._handle_context_delete_node(  # pylint: disable=protected-access
        canvas.ngq_graph, v_node
    )
    assert canvas_deletes == [["dom_1"]]

    v_node.set_selected(True)
    line_edit = QLineEdit()
    monkeypatch.setattr(QApplication, "focusWidget", lambda: line_edit)
    canvas._handle_shortcut_delete_selected()  # pylint: disable=protected-access
    assert len(canvas_deletes) == 1

    monkeypatch.setattr(QApplication, "focusWidget", lambda: canvas.widget)
    canvas._handle_shortcut_delete_selected()  # pylint: disable=protected-access
    assert canvas_deletes[-1] == ["dom_1"]

    assert canvas.remove_node("dom_1") is True
    assert canvas.remove_node("dom_1") is False
