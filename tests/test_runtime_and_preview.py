from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from psautomater.models.engine import EngineKind
from psautomater.models.error import NodeErrorPolicy, NodeFailureRecord
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.payload import ImagePayload, PSDSessionPayload, RowPayload
from psautomater.models.timing import TimingStats
from psautomater.services.node.input import PSDTemplateNode, SpreadsheetNode
from psautomater.services.node.output import SaveFileNode
from psautomater.services.node.preprocessor.base import BasePreProcessor
from psautomater.services.node.preprocessor.format_row_node import FormatRowNode
from psautomater.services.node.preprocessor.load_image_node import LoadImageNode
from psautomater.services.node.preprocessor.resize_image_node import ResizeImageNode
from psautomater.services.node.processor import LayerMapperNode, make_image_port_name
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.runtime import (
    PipelineExecutor,
    PreviewEvaluator,
    _propagate_row_context,
)
from tests.conftest import build_sample_psd, write_xlsx_workbook


class _CountingImagePreProcessor(BasePreProcessor):
    NODE_TYPE_ID: ClassVar[str] = "test.preprocessors.counting"
    NODE_NAME: ClassVar[str] = "Counting Preprocessor"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.call_count = 0

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE)]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE)]

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        self.call_count += 1
        return inputs


class _FailingRowNode(BasePreProcessor):
    NODE_TYPE_ID: ClassVar[str] = "test.preprocessors.failing"
    NODE_NAME: ClassVar[str] = "Failing Node"

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="row", port_type=NodePortType.ROW)]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="row", port_type=NodePortType.ROW)]

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        raise RuntimeError("intentional failure")


def _build_batch_pipeline(
    tmp_path: Path, error_policy: NodeErrorPolicy = NodeErrorPolicy.SKIP_ROW
) -> tuple[PipelineGraph, Path]:
    img1 = tmp_path / "p1.png"
    img3 = tmp_path / "p3.png"
    Image.new("RGBA", (120, 120), (20, 120, 220, 255)).save(img1)
    Image.new("RGBA", (120, 120), (220, 120, 20, 255)).save(img3)

    wb = write_xlsx_workbook(
        tmp_path / "batch.xlsx",
        {
            "Cards": [
                {"name": "ada lovelace", "photo": "p1.png"},
                {"name": "missing photo", "photo": "does_not_exist.png"},
                {"name": "grace hopper", "photo": "p3.png"},
            ]
        },
    )
    psd = build_sample_psd(tmp_path / "template.psd")
    out_dir = tmp_path / "out"

    graph = PipelineGraph(engine=EngineKind.PSDTOOLS, error_policy=error_policy)
    sheet = graph.add_node(
        SpreadsheetNode(parameters={"file_path": str(wb), "target_sheet": "Cards"})
    )
    fmt = graph.add_node(
        FormatRowNode(parameters={"case_mode": "title", "target_columns": "name"})
    )
    loader = graph.add_node(LoadImageNode(parameters={"path_template": "{photo}"}))
    resizer = graph.add_node(
        ResizeImageNode(
            enabled=False, parameters={"width": 64, "height": 64, "mode": "stretch"}
        )
    )
    tmpl = graph.add_node(PSDTemplateNode(parameters={"template_path": str(psd)}))
    avatar_port = make_image_port_name("Avatar")
    mapper = graph.add_node(
        LayerMapperNode(
            parameters={
                "layer_templates": {"FullName": "{name}"},
                "wired_image_layers": {avatar_port: "Avatar"},
            }
        )
    )
    saver = graph.add_node(
        SaveFileNode(
            parameters={
                "output_dir": str(out_dir),
                "filename_template": "id_{row_number}",
                "file_format": "png",
            }
        )
    )

    graph.connect(sheet.node_id, "row", fmt.node_id, "row")
    graph.connect(fmt.node_id, "row", loader.node_id, "row")
    graph.connect(loader.node_id, "image", resizer.node_id, "image")
    graph.connect(resizer.node_id, "image", mapper.node_id, avatar_port)
    graph.connect(fmt.node_id, "row", mapper.node_id, "row")
    graph.connect(tmpl.node_id, "psd", mapper.node_id, "psd")
    graph.connect(mapper.node_id, "psd", saver.node_id, "psd")
    graph.connect(fmt.node_id, "row", saver.node_id, "row")
    return graph, out_dir


def test_executor_skip_row_policy_callbacks_and_timings(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `SKIP_ROW` captures traceback on row 2, skips it, and finishes row 3."""
    graph, out_dir = _build_batch_pipeline(tmp_path, NodeErrorPolicy.SKIP_ROW)
    reports: list[tuple[str, str]] = []
    progress_events: list[tuple[int, int]] = []
    timings_seen: list[TimingStats] = []
    failures_seen: list[NodeFailureRecord] = []

    executor = PipelineExecutor(
        graph=graph,
        pipeline_dir=tmp_path,
        on_report=lambda nid, msg: reports.append((nid, msg)),
        on_progress=lambda done, total: progress_events.append((done, total)),
        on_timing_updated=timings_seen.append,
        on_node_failed=failures_seen.append,
    )
    summary = executor.execute()

    assert summary.total_rows == 3
    assert summary.succeeded_rows == 2
    assert summary.failed_rows == 1
    assert summary.aborted is False
    assert summary.stopped_by_user is False
    assert (out_dir / "id_1.png").is_file()
    assert not (out_dir / "id_2.png").exists()
    assert (out_dir / "id_3.png").is_file()
    assert summary.timings.completed_generations == 2
    assert summary.timings.avg_generation_duration > 0.0
    assert len(failures_seen) == 1
    failure = failures_seen[0]
    assert failure.row_index == 1
    assert "does_not_exist.png" in failure.error_message
    assert "Traceback" in failure.stack_trace
    assert progress_events[-1] == (3, 3)
    assert reports and timings_seen


def test_executor_abort_policy_and_stop_request(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `ABORT` stops on first failure and `request_stop` halts cleanly."""
    graph, out_dir = _build_batch_pipeline(tmp_path, NodeErrorPolicy.ABORT)
    summary = PipelineExecutor(graph=graph, pipeline_dir=tmp_path).execute()

    assert summary.succeeded_rows == 1
    assert summary.failed_rows == 1
    assert summary.aborted is True
    assert (out_dir / "id_1.png").is_file()
    assert not (out_dir / "id_3.png").exists()

    # Pre-cancelled event stops before processing rows
    cancel_event = threading.Event()
    executor = PipelineExecutor(
        graph=graph, pipeline_dir=tmp_path, cancel_event=cancel_event
    )
    executor.request_stop()
    stopped_summary = executor.execute()
    assert stopped_summary.stopped_by_user is True
    assert stopped_summary.succeeded_rows == 0


def test_executor_no_spreadsheet_synthetic_row_and_teardown_on_error(
    tmp_path: Path,
) -> None:
    """Verify synthetic empty row when no spreadsheet exists and teardown on `load_rows` error."""
    psd = build_sample_psd(tmp_path / "single.psd")
    out_dir = tmp_path / "single_out"
    graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    tmpl = graph.add_node(PSDTemplateNode(parameters={"template_path": str(psd)}))
    saver = graph.add_node(
        SaveFileNode(
            parameters={
                "output_dir": str(out_dir),
                "filename_template": "single_{row_number}",
                "file_format": "png",
            }
        )
    )
    graph.connect(tmpl.node_id, "psd", saver.node_id, "psd")

    summary = PipelineExecutor(graph=graph, pipeline_dir=tmp_path).execute()
    assert summary.total_rows == 1
    assert summary.succeeded_rows == 1
    assert (out_dir / "single_1.png").is_file()

    # Missing workbook triggers teardown in finally
    bad_graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    bad_sheet = bad_graph.add_node(
        SpreadsheetNode(parameters={"file_path": str(tmp_path / "missing.xlsx")})
    )
    teardown_spy = MagicMock()
    bad_sheet.teardown = teardown_spy  # type: ignore[method-assign]
    with pytest.raises(FileNotFoundError):
        PipelineExecutor(graph=bad_graph).execute()
    teardown_spy.assert_called_once()


def test_propagate_row_context_preserves_existing_row() -> None:
    """Verify `_propagate_row_context` attaches missing `.row` without overwriting existing."""
    parent_row = RowPayload(values={"src": "parent"})
    existing_row = RowPayload(values={"src": "existing"})
    img = Image.new("RGBA", (4, 4))

    out = _propagate_row_context(
        {"row": parent_row},
        {
            "img_missing": ImagePayload(image=img, row=None),
            "img_kept": ImagePayload(image=img, row=existing_row),
            "psd_missing": PSDSessionPayload(
                engine=EngineKind.PSDTOOLS,
                session=MagicMock(),
                template_path=Path("t.psd"),
                row=None,
            ),
        },
    )
    assert out["img_missing"].row is parent_row
    assert out["img_kept"].row is existing_row
    assert out["psd_missing"].row is parent_row


def test_preview_evaluator_caching_errors_and_clone_fallback(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `PreviewEvaluator` upstream cache, row card fallback, error capture, and NotImplementedError clone."""
    img_path = tmp_path / "face.png"
    Image.new("RGBA", (100, 100), (60, 160, 100, 255)).save(img_path)
    wb = write_xlsx_workbook(
        tmp_path / "preview.xlsx",
        {
            "Main": [
                {"name": "Edsger Dijkstra", "photo": "face.png"},
                {"name": "Donald Knuth", "photo": "face.png"},
            ]
        },
    )
    psd = build_sample_psd(tmp_path / "preview.psd")

    graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    sheet = graph.add_node(
        SpreadsheetNode(parameters={"file_path": str(wb), "target_sheet": "Main"})
    )
    loader = graph.add_node(LoadImageNode(parameters={"path_template": "{photo}"}))
    counter = _CountingImagePreProcessor()
    graph.add_node(counter)
    tmpl = graph.add_node(PSDTemplateNode(parameters={"template_path": str(psd)}))
    avatar_port = make_image_port_name("Avatar")
    mapper = graph.add_node(
        LayerMapperNode(
            parameters={
                "layer_templates": {"FullName": "{name}"},
                "wired_image_layers": {avatar_port: "Avatar"},
            }
        )
    )

    graph.connect(sheet.node_id, "row", loader.node_id, "row")
    graph.connect(loader.node_id, "image", counter.node_id, "image")
    graph.connect(counter.node_id, "image", mapper.node_id, avatar_port)
    graph.connect(sheet.node_id, "row", mapper.node_id, "row")
    graph.connect(tmpl.node_id, "psd", mapper.node_id, "psd")

    evaluator = PreviewEvaluator()

    row_preview = evaluator.evaluate(graph, sheet.node_id, preview_row_index=0)
    assert row_preview.image is not None

    first = evaluator.evaluate(graph, mapper.node_id, preview_row_index=0)
    assert first.error_message is None
    assert first.image is not None
    assert counter.call_count == 1

    # Downstream change reuses cached upstream node
    mapper.set_parameter("layer_templates", {"FullName": "Prof. {name}"})
    second = evaluator.evaluate(graph, mapper.node_id, preview_row_index=0)
    assert second.error_message is None
    assert counter.call_count == 1

    # Changing preview row or clearing cache re-runs upstream
    evaluator.evaluate(graph, mapper.node_id, preview_row_index=1)
    assert counter.call_count == 2
    evaluator.clear_cache()
    evaluator.evaluate(graph, mapper.node_id, preview_row_index=1)
    assert counter.call_count == 3

    # Error capture for missing target node or failing node
    missing_res = evaluator.evaluate(graph, "no_such_node")
    assert missing_res.image is None and missing_res.error_message is not None

    fail_node = graph.add_node(_FailingRowNode())
    graph.connect(sheet.node_id, "row", fail_node.node_id, "row")
    fail_res = evaluator.evaluate(graph, fail_node.node_id)
    assert fail_res.image is None
    assert "intentional failure" in (fail_res.error_message or "")
    assert "Traceback" in (fail_res.stack_trace or "")

    # _clone_outputs_for_downstream falls back cleanly when session.clone() raises NotImplementedError
    unclonable_session = MagicMock()
    unclonable_session.clone.side_effect = NotImplementedError()
    psd_payload = PSDSessionPayload(
        engine=EngineKind.PSDTOOLS,
        session=unclonable_session,
        template_path=psd,
    )
    cloned = PreviewEvaluator._clone_outputs_for_downstream(  # pylint: disable=protected-access
        {"psd": psd_payload}
    )
    assert cloned["psd"] is psd_payload


def test_preview_evaluator_cancellation_and_cache_epoch(tmp_path: Path) -> None:
    """Verify `PreviewEvaluator.evaluate` honors `cancel_event` and `clear_cache` epoch."""
    wb = write_xlsx_workbook(tmp_path / "p.xlsx", {"Main": [{"name": "Ada"}]})
    graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    sheet = graph.add_node(
        SpreadsheetNode(parameters={"file_path": str(wb), "target_sheet": "Main"})
    )
    loader = graph.add_node(LoadImageNode(parameters={"path_template": "{name}.png"}))
    graph.connect(sheet.node_id, "row", loader.node_id, "row")

    evaluator = PreviewEvaluator()
    pre_cancelled = threading.Event()
    pre_cancelled.set()
    res = evaluator.evaluate(graph, loader.node_id, cancel_event=pre_cancelled)
    assert res.cancelled is True
    assert res.image is None
    assert res.error_message is None

    # Cancel mid-flight after sheet node runs so loader never runs and epoch stays clean
    mid_cancel = threading.Event()

    def _cancel_on_report(_nid: str, _msg: str) -> None:
        evaluator.clear_cache()
        mid_cancel.set()

    mid_res = evaluator.evaluate(
        graph,
        sheet.node_id,
        on_report=_cancel_on_report,
        cancel_event=mid_cancel,
    )
    assert mid_res.cancelled is True
    assert not evaluator._cache  # pylint: disable=protected-access


def test_executor_single_row_mode_and_clamping(
    tmp_path: Path,
    qapp: QApplication,  # pylint: disable=unused-argument
) -> None:
    """Verify `PipelineExecutor(row_index=...)` executes only one row and clamps bounds."""
    exact_dir = tmp_path / "exact"
    exact_dir.mkdir()
    graph, out_dir = _build_batch_pipeline(exact_dir, NodeErrorPolicy.SKIP_ROW)
    progress_events: list[tuple[int, int]] = []
    summary = PipelineExecutor(
        graph=graph,
        pipeline_dir=exact_dir,
        on_progress=lambda done, total: progress_events.append((done, total)),
        row_index=2,
    ).execute()

    assert summary.total_rows == 1
    assert summary.succeeded_rows == 1
    assert summary.failed_rows == 0
    assert progress_events == [(0, 1), (1, 1)]
    assert (out_dir / "id_3.png").is_file()
    assert not (out_dir / "id_1.png").exists()
    assert not (out_dir / "id_2.png").exists()

    # Negative row_index clamps to first row; out-of-range high clamps to last row
    low_dir = tmp_path / "low"
    low_dir.mkdir()
    low_graph, low_out = _build_batch_pipeline(low_dir, NodeErrorPolicy.SKIP_ROW)
    low_summary = PipelineExecutor(
        graph=low_graph, pipeline_dir=low_dir, row_index=-5
    ).execute()
    assert low_summary.succeeded_rows == 1
    assert (low_out / "id_1.png").is_file()
    assert not (low_out / "id_3.png").exists()

    high_dir = tmp_path / "high"
    high_dir.mkdir()
    high_graph, high_out = _build_batch_pipeline(high_dir, NodeErrorPolicy.SKIP_ROW)
    high_summary = PipelineExecutor(
        graph=high_graph, pipeline_dir=high_dir, row_index=999
    ).execute()
    assert high_summary.succeeded_rows == 1
    assert (high_out / "id_3.png").is_file()
    assert not (high_out / "id_1.png").exists()

    # Single-row failure reports actual spreadsheet row index (1-based Row 2)
    fail_dir = tmp_path / "fail"
    fail_dir.mkdir()
    fail_graph, _ = _build_batch_pipeline(fail_dir, NodeErrorPolicy.SKIP_ROW)
    failures_seen: list[NodeFailureRecord] = []
    reports: list[tuple[str, str]] = []
    fail_summary = PipelineExecutor(
        graph=fail_graph,
        pipeline_dir=fail_dir,
        on_report=lambda nid, msg: reports.append((nid, msg)),
        on_node_failed=failures_seen.append,
        row_index=1,
    ).execute()
    assert fail_summary.failed_rows == 1
    assert failures_seen[0].row_index == 1
    assert any("Row 2:" in msg for _, msg in reports)
