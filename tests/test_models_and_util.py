from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from psautomater.models.engine import EngineKind, ImageFitMode, OutputFileFormat
from psautomater.models.error import (
    NODE_ERROR_POLICY_LABELS,
    NodeErrorPolicy,
    NodeFailureRecord,
)
from psautomater.models.execution import ExecutionContext
from psautomater.models.generation import GenerationConfig
from psautomater.models.node import NODE_PORT_COLORS, NodePortSpec, NodePortType
from psautomater.models.node.category import NODE_CATEGORY_LABELS, NodeCategory
from psautomater.models.node.connection import PipelineConnection
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload, PSDSessionPayload, RowPayload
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
from psautomater.services.resources import ImageManager
from psautomater.services.util import (
    format_version_tuple,
    parse_fit_mode,
    parse_version_str,
    resolve_row_file_path,
    resolve_row_payload,
)
from tests.conftest import write_xlsx_workbook


def test_enums_and_labels_cover_expected_members() -> None:
    """Verify domain enums and label/color lookup dictionaries are complete."""
    assert set(EngineKind) == {"PSDTools", "COM"}
    assert set(ImageFitMode) == {"fit", "stretch", "none"}
    assert set(OutputFileFormat) == {"psd", "jpg", "png", "bmp", "webp", "tiff"}
    assert set(NODE_ERROR_POLICY_LABELS) == set(NodeErrorPolicy)
    assert set(NODE_CATEGORY_LABELS) == set(NodeCategory)
    assert set(NODE_PORT_COLORS) == set(NodePortType)
    assert NodeParamKind.JSON_DICT == "json_dict"


def test_row_payload_template_values_defaults_and_non_mutation() -> None:
    """Verify `RowPayload.template_values()` injects defaults without mutating or overwriting."""
    original = {"name": "Ada"}
    row = RowPayload(values=original, row_index=2)
    templated = row.template_values()

    assert templated == {"name": "Ada", "row_index": 2, "row_number": 3}
    assert "row_index" not in original
    assert "row_number" not in original

    explicit = RowPayload(
        values={"name": "Grace", "row_index": 99, "row_number": 100},
        row_index=0,
    )
    assert explicit.template_values() == {
        "name": "Grace",
        "row_index": 99,
        "row_number": 100,
    }


def test_dataclass_defaults_and_ui_dto_immutability() -> None:
    """Verify defaults on mutable models and frozen immutability on UI DTOs."""
    ctx = ExecutionContext(engine=EngineKind.PSDTOOLS)
    assert ctx.row_index == 0
    assert ctx.total_rows == 1
    assert ctx.is_preview is False
    assert ctx.flags == {}

    gen = GenerationConfig()
    assert gen.editing_strategy == EngineKind.PSDTOOLS
    assert gen.error_policy == NodeErrorPolicy.SKIP_ROW

    timing = TimingStats()
    assert timing.completed_generations == 0
    assert timing.node_times == {}

    failure = NodeFailureRecord(
        node_id="n1",
        node_name="Load",
        row_index=0,
        row_data={"a": "b"},
        error_message="boom",
        stack_trace="trace",
        timestamp="now",
    )
    assert failure.node_id == "n1"

    layer = PSDLayerSummary(
        name="Title", kind="type", visible=True, opacity_percent=100.0
    )
    assert layer.bbox == (0, 0, 0, 0)

    port = NodePortSpec(name="row", port_type=NodePortType.ROW)
    conn = PipelineConnection(
        from_node="a", from_port="row", to_node="b", to_port="row"
    )
    param = NodeParameterSpec(
        name="k", label="K", kind=NodeParamKind.STRING, default="v"
    )
    assert port.optional is False
    assert conn.to_port == "row"
    assert param.choices == ()

    frozen_dtos = [
        NodePaletteItem("id", "Name", NodeCategory.INPUT, "desc", "1.0.0", "icon"),
        NodeInspectorState("n1", "Name", NodeCategory.INPUT, "1.0.0", True, 0),
        NodeTypeDescriptor("id", "Name", NodeCategory.INPUT, (), ()),
        NodeVisualState(
            "n1", "id", "Name", NodeCategory.INPUT, True, (0.0, 0.0), "i", ()
        ),
        NodeConfigSnapshot("n1", "id", "1.0.0", "Name", True, "d", (), {}),
        NodeConfigUpdate("Name", True, {}),
        LayerMapperContext("tpl.psd", ("col",), (layer,)),
    ]
    for dto in frozen_dtos:
        with pytest.raises(FrozenInstanceError):
            setattr(dto, "name", "mutated")


def test_version_parsing_and_formatting() -> None:
    """Verify `parse_version_str` and `format_version_tuple` handle valid and invalid inputs."""
    assert parse_version_str("1.2.3") == (1, 2, 3)
    assert parse_version_str(" 0 . 10 . 25 ") == (0, 10, 25)
    assert format_version_tuple((2, 0, 15)) == "2.0.15"

    for invalid in ("", "1.2", "1.2.3.4", "1.a.3", "-1.0.0", "1..3"):
        with pytest.raises(ValueError):
            parse_version_str(invalid)


def test_resolve_row_payload_precedence() -> None:
    """Verify `resolve_row_payload` follows direct > any Row > Image.row > PSD.row > None."""
    r_direct = RowPayload(values={"src": "direct"})
    r_other = RowPayload(values={"src": "other"})
    r_img = RowPayload(values={"src": "img"})
    r_psd = RowPayload(values={"src": "psd"})

    img = Image.new("RGBA", (4, 4))
    img_with_row = ImagePayload(image=img, row=r_img)
    img_no_row = ImagePayload(image=img, row=None)
    psd_with_row = PSDSessionPayload(
        engine=EngineKind.PSDTOOLS,
        session=MagicMock(),
        template_path=Path("t.psd"),
        row=r_psd,
    )
    psd_no_row = PSDSessionPayload(
        engine=EngineKind.PSDTOOLS,
        session=MagicMock(),
        template_path=Path("t.psd"),
        row=None,
    )

    assert (
        resolve_row_payload({"other": r_other, "row": r_direct, "img": img_with_row})
        is r_direct
    )
    assert (
        resolve_row_payload({"row": "not_a_row", "other": r_other, "img": img_with_row})
        is r_other
    )
    assert (
        resolve_row_payload(
            {"img_empty": img_no_row, "img": img_with_row, "psd": psd_with_row}
        )
        is r_img
    )
    assert resolve_row_payload({"psd_empty": psd_no_row, "psd": psd_with_row}) is r_psd
    assert resolve_row_payload({"img": img_no_row, "psd": psd_no_row}) is None


def test_resolve_row_file_path_precedence(tmp_path: Path) -> None:
    """Verify relative and absolute path resolution rules against `base_dir` and `pipeline_dir`."""
    row_dir = tmp_path / "row_dir"
    pipe_dir = tmp_path / "pipe_dir"
    row_dir.mkdir()
    pipe_dir.mkdir()

    in_both_row = row_dir / "shared.png"
    in_both_pipe = pipe_dir / "shared.png"
    in_pipe_only = pipe_dir / "pipe_only.png"
    in_both_row.write_bytes(b"r")
    in_both_pipe.write_bytes(b"p")
    in_pipe_only.write_bytes(b"po")

    row = RowPayload(values={}, base_dir=row_dir)
    ctx = ExecutionContext(engine=EngineKind.PSDTOOLS, pipeline_dir=pipe_dir)

    abs_target = tmp_path / "abs.png"
    assert resolve_row_file_path(str(abs_target), row, ctx) == abs_target.resolve()
    assert resolve_row_file_path("shared.png", row, ctx) == in_both_row.resolve()
    assert resolve_row_file_path("pipe_only.png", row, ctx) == in_pipe_only.resolve()
    assert (
        resolve_row_file_path("missing.png", row, ctx)
        == (row_dir / "missing.png").resolve()
    )
    assert (
        resolve_row_file_path("missing.png", None, ctx) == Path("missing.png").resolve()
    )


def test_parse_fit_mode() -> None:
    """Verify `parse_fit_mode` normalizes strings and falls back on unrecognized values."""
    assert parse_fit_mode("  STRETCH ") == ImageFitMode.STRETCH
    assert parse_fit_mode("none") == ImageFitMode.NONE
    assert parse_fit_mode("unknown") == ImageFitMode.FIT
    assert parse_fit_mode("bad", default=ImageFitMode.NONE) == ImageFitMode.NONE


def test_spreadsheet_reader(tmp_path: Path) -> None:
    """Verify `SpreadsheetReader` reads multi-sheet `.xlsx` files and validates paths."""
    missing = tmp_path / "missing.xlsx"
    with pytest.raises(FileNotFoundError):
        SpreadsheetReader(missing).get_data()

    with pytest.raises(FileNotFoundError):
        SpreadsheetReader(tmp_path).get_data()

    wb = write_xlsx_workbook(
        tmp_path / "data.xlsx",
        {
            "First": [{"name": "Ada", "age": 36}],
            "Second": [{"city": "London"}],
        },
    )
    sheets = SpreadsheetReader(wb).get_data()
    assert list(sheets.keys()) == ["First", "Second"]
    assert sheets["First"].to_dicts() == [{"name": "Ada", "age": 36}]
    assert sheets["Second"].to_dicts() == [{"city": "London"}]


def test_image_manager_discovery_precedence_and_cache(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `ImageManager` PNG-over-SVG precedence, lazy loading, overwrite, and error handling."""
    bundled = ImageManager()
    assert "icon" in bundled
    assert "new_pipeline" in bundled
    assert not bundled["icon"].isNull()
    assert not bundled.icon("preprocessor_node").isNull()
    assert bundled.path("icon").is_file()

    missing_mgr = ImageManager(icons_dir=tmp_path / "no_such_dir")
    assert "anything" not in missing_mgr

    icons_dir = tmp_path / "icons"
    icons_dir.mkdir()
    (icons_dir / "nested").mkdir()
    (icons_dir / "ignored.txt").write_text("txt", encoding="utf-8")

    png_path = icons_dir / "logo.png"
    svg_collision = icons_dir / "logo.svg"
    svg_only = icons_dir / "vector.svg"
    bad_svg = icons_dir / "broken.svg"

    Image.new("RGBA", (16, 16), (255, 0, 0, 255)).save(png_path)
    svg_content = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
        '<rect width="32" height="32" fill="#00ff00"/></svg>'
    )
    svg_collision.write_text(svg_content, encoding="utf-8")
    svg_only.write_text(svg_content, encoding="utf-8")
    bad_svg.write_text("not-valid-svg", encoding="utf-8")

    mgr = ImageManager(icons_dir=icons_dir)
    assert "ignored" not in mgr
    assert "nested" not in mgr
    assert mgr.path("logo") == png_path
    assert mgr.path("vector") == svg_only
    assert not mgr["logo"].isNull()
    assert mgr["logo"] is mgr["logo"]
    assert not mgr["vector"].isNull()
    assert mgr["broken"].isNull()

    with pytest.raises(ValueError):
        mgr.add_image("logo", svg_only, overwrite=False)

    alt_png = tmp_path / "alt.png"
    Image.new("RGBA", (24, 24), (0, 0, 255, 255)).save(alt_png)
    mgr.add_image("logo", alt_png, overwrite=True, load=False)
    assert mgr["logo"].width() == 24

    mgr.add_image("preloaded", png_path, load=True)
    assert mgr["preloaded"].width() == 16

    for action in (
        lambda: mgr["missing"],
        lambda: mgr.icon("missing"),
        lambda: mgr.path("missing"),
    ):
        with pytest.raises(ValueError):
            action()
