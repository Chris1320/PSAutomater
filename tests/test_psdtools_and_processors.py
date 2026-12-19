from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image
from psd_tools import PSDImage
from PySide6 import QtGui
from PySide6.QtWidgets import QApplication

from psautomater.models.engine import EngineKind, ImageFitMode, OutputFileFormat
from psautomater.models.error import NodeErrorPolicy
from psautomater.models.execution import ExecutionContext
from psautomater.models.payload import ImagePayload, PSDSessionPayload, RowPayload
from psautomater.services.backends import (
    fit_image_to_bounds,
    is_engine_available,
    open_psd_inspector,
    open_psd_session,
)
from psautomater.services.backends.engines.psdtools import (
    PSDToolsInspector,
    PSDToolsSession,
    inspect_psd_layers,
)
from psautomater.services.node.input import PSDTemplateNode, SpreadsheetNode
from psautomater.services.node.output import SaveFileNode
from psautomater.services.node.preprocessor.load_image_node import LoadImageNode
from psautomater.services.node.preprocessor.resize_image_node import ResizeImageNode
from psautomater.services.node.processor import (
    LayerMapperNode,
    LayerVisibilityNode,
    ReplaceImageNode,
    ReplaceTextNode,
    make_image_port_name,
)
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.runtime import PipelineExecutor, PreviewEvaluator
from tests.conftest import build_sample_psd, write_xlsx_workbook


def test_backend_availability_open_session_and_fit_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `is_engine_available`, `open_psd_session`, and `fit_image_to_bounds`."""
    assert is_engine_available(EngineKind.PSDTOOLS) is True
    monkeypatch.setattr(sys, "platform", "win32")
    assert is_engine_available(EngineKind.COM) is True
    monkeypatch.setattr(sys, "platform", "linux")
    assert is_engine_available(EngineKind.COM) is False

    psd_path = build_sample_psd(tmp_path / "open.psd")
    session, kind = open_psd_session(EngineKind.COM, psd_path, is_preview=True)
    assert kind == EngineKind.PSDTOOLS
    assert isinstance(session, PSDToolsSession)

    fake_com_cls = MagicMock(return_value="fake_com_session")
    monkeypatch.setattr(
        "psautomater.services.backends.engines.photoshop_com.PhotoshopCOMSession",
        fake_com_cls,
    )
    com_sess, com_kind = open_psd_session(EngineKind.COM, psd_path, is_preview=False)
    assert com_sess == "fake_com_session"
    assert com_kind == EngineKind.COM

    with pytest.raises(ValueError):
        open_psd_session("BAD", psd_path)  # type: ignore[arg-type]

    # fit_image_to_bounds edge cases
    wide = Image.new("RGBA", (200, 100), (255, 0, 0, 255))
    fitted = fit_image_to_bounds(wide, 100, 100, fit_mode=ImageFitMode.FIT)
    assert fitted.size == (100, 100)
    assert fitted.getpixel((50, 10))[3] == 0
    assert fitted.getpixel((50, 50)) == (255, 0, 0, 255)

    exact_rgba = Image.new("RGBA", (100, 100), (1, 2, 3, 255))
    assert fit_image_to_bounds(exact_rgba, 100, 100, ImageFitMode.FIT) is exact_rgba

    exact_rgb = Image.new("RGB", (100, 100), (1, 2, 3))
    assert fit_image_to_bounds(exact_rgb, 100, 100, ImageFitMode.FIT).mode == "RGBA"

    stretched = fit_image_to_bounds(wide, 100, 100, fit_mode=ImageFitMode.STRETCH)
    assert stretched.size == (100, 100)
    assert fit_image_to_bounds(exact_rgb, 100, 100, ImageFitMode.STRETCH) is exact_rgb
    assert fit_image_to_bounds(wide, 100, 100, ImageFitMode.NONE) is wide
    assert fit_image_to_bounds(wide, 0, 100, ImageFitMode.FIT) is wide


def test_psdtools_inspector_and_session_validation(tmp_path: Path) -> None:
    """Verify `PSDToolsInspector`, `open_psd_inspector`, and `PSDToolsSession` validation."""
    psd_path = build_sample_psd(tmp_path / "inspect.psd")
    inspector = open_psd_inspector(psd_path)
    assert isinstance(inspector, PSDToolsInspector)
    assert [lyr.name for lyr in inspector.get_layers()] == [
        "Background",
        "Avatar",
        "FullName",
    ]
    thumb = inspector.render_layer_thumbnail("Avatar")
    assert thumb is not None and thumb.size == (100, 100)
    assert inspector.render_layer_thumbnail("Missing") is None

    with pytest.raises(FileNotFoundError):
        PSDToolsSession(tmp_path / "missing.psd")

    with pytest.raises(ValueError):
        PSDToolsSession(psd_path, template_bytes=b"abc", psd=None)


def test_psdtools_session_preserves_editable_typelayer_and_exports_all_formats(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `PSDToolsSession` edits TypeLayers in place, supports Pillow fallback, and exports."""
    template_psd = build_sample_psd(
        tmp_path / "template.psd", initial_text="Placeholder", justification=2
    )
    layers = inspect_psd_layers(template_psd)
    assert [(item.name, item.kind) for item in layers] == [
        ("Background", "pixel"),
        ("Avatar", "pixel"),
        ("FullName", "type"),
    ]

    session = PSDToolsSession(template_psd)
    session.replace_text("FullName", "Margaret Hamilton")
    session.replace_image(
        "Avatar",
        Image.new("RGBA", (80, 80), (20, 180, 90, 255)),
        preserve_bounds=True,
        fit_mode=ImageFitMode.FIT,
    )
    session.set_visibility_and_opacity(
        "Background", visible=True, opacity_percent=150.0
    )
    assert [lyr for lyr in session.get_layers() if lyr.name == "Background"][
        0
    ].opacity_percent == 100.0

    for fmt in OutputFileFormat:
        saved = session.save_as(
            tmp_path / f"edited.{fmt.value}", extension=fmt, dpi=300, quality=92
        )
        assert saved.is_file()

    with Image.open(tmp_path / "edited.jpg") as jpg_img:
        dpi_meta = jpg_img.info.get("dpi")
        assert dpi_meta is not None
        assert round(dpi_meta[0]) == 300

    reopened = PSDImage.open(str(tmp_path / "edited.psd"))
    by_name = {lyr.name: lyr for lyr in reopened.descendants()}
    assert by_name["FullName"].kind == "type"
    assert by_name["FullName"].text == "Margaret Hamilton"
    assert by_name["Avatar"].bbox == (20, 20, 120, 120)

    # Error branches & Pillow text fallback
    with pytest.raises(KeyError):
        session.replace_text("NoSuchLayer", "Hi")
    with pytest.raises(TypeError):
        session.replace_text("Avatar", "Not a text layer")
    with pytest.raises(TypeError):
        session.replace_image("FullName", Image.new("RGBA", (8, 8)))
    with pytest.raises(FileNotFoundError):
        session.replace_image("Avatar", tmp_path / "no_img.png")
    with pytest.raises(ValueError):
        session.save_as(tmp_path / "bad.xyz", extension="xyz")  # type: ignore[arg-type]

    monkeypatch.setattr(QtGui.QGuiApplication, "instance", staticmethod(lambda: None))
    session.replace_text("FullName", "Pillow Fallback")
    assert session.render_preview().size == (360, 260)

    cloned = session.clone()
    assert len(cloned.get_layers()) == 3
    session.reset()
    reset_layers = {item.name: item for item in session.get_layers()}
    assert reset_layers["FullName"].text == "Placeholder"
    session.close()


def test_processor_nodes_and_save_file_node(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `LayerMapperNode`, `ReplaceTextNode`, `ReplaceImageNode`, `LayerVisibilityNode`, `SaveFileNode`."""
    template_psd = build_sample_psd(tmp_path / "card.psd")
    photo_file = tmp_path / "headshot.png"
    Image.new("RGBA", (64, 64), (10, 140, 220, 255)).save(photo_file)

    session = PSDToolsSession(template_psd)
    psd_payload = PSDSessionPayload(
        engine=EngineKind.PSDTOOLS,
        session=session,
        template_path=template_psd,
    )
    row_payload = RowPayload(
        values={
            "name": "Katherine Johnson",
            "photo": "headshot.png",
            "show_bg": "false",
        },
        row_index=0,
        base_dir=tmp_path,
    )

    port_key = make_image_port_name("Avatar")
    assert make_image_port_name("!!!") == "img_layer"
    mapper = LayerMapperNode(
        parameters={
            "layer_templates": {
                "FullName": "{name}",
                "Avatar": "ignored_when_wired.png",
            },
            "wired_image_layers": {port_key: "Avatar"},
            "layer_fit_modes": {"Avatar": "stretch"},
            "preserve_bounds": True,
        }
    )
    assert port_key in [spec.name for spec in mapper.input_ports()]

    ctx = ExecutionContext(engine=EngineKind.PSDTOOLS, row_index=0)
    wired_img = ImagePayload(
        image=Image.new("RGBA", (100, 100), (240, 180, 20, 255)),
        source_name="processed.png",
    )
    mapper_out = mapper.process(
        {"psd": psd_payload, "row": row_payload, port_key: wired_img}, ctx
    )

    vis_node = LayerVisibilityNode(
        parameters={
            "layer_name": "Background",
            "visible_template": "{show_bg}",
            "opacity_percent": 90.0,
        }
    )
    vis_out = vis_node.process({"psd": mapper_out["psd"], "row": row_payload}, ctx)
    bg_layer = [lyr for lyr in session.get_layers() if lyr.name == "Background"][0]
    assert bg_layer.visible is False
    assert bg_layer.opacity_percent == 90.2

    txt_node = ReplaceTextNode(
        parameters={"layer_name": "FullName", "text_template": "Dr. {name}"}
    )
    txt_out = txt_node.process({"psd": vis_out["psd"], "row": row_payload}, ctx)

    img_node = ReplaceImageNode(
        parameters={"layer_name": "Avatar", "image_path_template": "{photo}"}
    )
    img_out = img_node.process({"psd": txt_out["psd"], "row": row_payload}, ctx)

    # Validation error checks
    for bad_node in (
        LayerMapperNode(),
        ReplaceTextNode(),
        ReplaceImageNode(),
        LayerVisibilityNode(),
    ):
        with pytest.raises(ValueError):
            bad_node.process({}, ctx)
    with pytest.raises(ValueError):
        ReplaceImageNode(parameters={"layer_name": "Avatar"}).process(
            {"psd": psd_payload}, ctx
        )
    with pytest.raises(KeyError):
        LayerMapperNode(parameters={"layer_templates": {"Missing": "x"}}).process(
            {"psd": psd_payload}, ctx
        )

    out_dir = tmp_path / "renders"
    saver = SaveFileNode(
        parameters={
            "output_dir": str(out_dir),
            "filename_template": "badge_{row_number}",
            "file_format": "psd",
        }
    )
    preview_ctx = ExecutionContext(
        engine=EngineKind.PSDTOOLS, row_index=0, is_preview=True
    )
    saver.process({"psd": img_out["psd"], "row": row_payload}, preview_ctx)
    assert not (out_dir / "badge_1.psd").exists()

    saver.process({"psd": img_out["psd"], "row": row_payload}, ctx)
    exported = out_dir / "badge_1.psd"
    assert exported.is_file()
    reopened = PSDImage.open(str(exported))
    full_name_layer = [lyr for lyr in reopened.descendants() if lyr.name == "FullName"][
        0
    ]
    assert full_name_layer.text == "Dr. Katherine Johnson"

    # SaveFileNode extension override & validation
    ext_saver = SaveFileNode(
        parameters={
            "output_dir": "rel_renders",
            "filename_template": "custom.jpeg",
            "file_format": "png",
        }
    )
    ext_saver.process(
        {"psd": img_out["psd"]},
        ExecutionContext(
            engine=EngineKind.PSDTOOLS, row_index=2, pipeline_dir=tmp_path
        ),
    )
    assert (tmp_path / "rel_renders" / "custom.jpeg").is_file()
    with pytest.raises(ValueError):
        SaveFileNode(parameters={"output_dir": ""}).process(
            {"psd": img_out["psd"]}, ctx
        )


def test_layer_mapper_resolves_row_via_image_port_wire_when_row_port_disconnected(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `LayerMapperNode` and `SaveFileNode` inherit `RowPayload` across `Image` wires."""
    img_path = tmp_path / "student1.png"
    Image.new("RGBA", (80, 80), (40, 120, 220, 255)).save(img_path)

    xlsx_path = write_xlsx_workbook(
        tmp_path / "Data.xlsx",
        {
            "Test Data 1": [
                {
                    "Student Name": "Alice Rivera",
                    "ID Number": "2026-001",
                    "Student Image": "student1.png",
                }
            ]
        },
    )
    psd_path = build_sample_psd(tmp_path / "Pattern.psd", initial_text="Placeholder")
    out_dir = tmp_path / "out"

    graph = PipelineGraph(
        engine=EngineKind.PSDTOOLS, error_policy=NodeErrorPolicy.SKIP_ROW
    )
    sheet = SpreadsheetNode(
        parameters={"file_path": str(xlsx_path), "target_sheet": "Test Data 1"}
    )
    tmpl = PSDTemplateNode(parameters={"template_path": str(psd_path)})
    loader = LoadImageNode(parameters={"path_template": "{Student Image}"})
    resizer = ResizeImageNode(parameters={"width": 100, "height": 100, "mode": "fill"})
    port_key = make_image_port_name("Avatar")
    mapper = LayerMapperNode(
        parameters={
            "layer_templates": {"FullName": "{Student Name} ({row_number})"},
            "wired_image_layers": {port_key: "Avatar"},
            "preserve_bounds": True,
        }
    )
    saver = SaveFileNode(
        parameters={
            "output_dir": str(out_dir),
            "filename_template": "{ID Number}_{Student Name}",
            "file_format": "psd",
        }
    )

    for node in (sheet, tmpl, loader, resizer, mapper, saver):
        graph.add_node(node)

    graph.connect(sheet.node_id, "row", loader.node_id, "row")
    graph.connect(loader.node_id, "image", resizer.node_id, "image")
    graph.connect(resizer.node_id, "image", mapper.node_id, port_key)
    graph.connect(tmpl.node_id, "psd", mapper.node_id, "psd")
    graph.connect(mapper.node_id, "psd", saver.node_id, "psd")

    preview = PreviewEvaluator().evaluate(graph, mapper.node_id, preview_row_index=0)
    assert preview.error_message is None
    assert preview.image is not None

    summary = PipelineExecutor(graph).execute()
    assert summary.failed_rows == 0
    assert summary.succeeded_rows == 1

    saved_psd = out_dir / "2026-001_Alice Rivera.psd"
    assert saved_psd.is_file()
    reopened = PSDImage.open(str(saved_psd))
    full_name_layer = [lyr for lyr in reopened.descendants() if lyr.name == "FullName"][
        0
    ]
    assert full_name_layer.text == "Alice Rivera (1)"
