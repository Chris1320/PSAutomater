from __future__ import annotations

import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger
from PIL import Image, ImageDraw

from psautomater.models.error import NodeErrorPolicy, NodeFailureRecord
from psautomater.models.execution import ExecutionContext
from psautomater.models.payload import ImagePayload, PSDSessionPayload, RowPayload
from psautomater.models.timing import TimingStats
from psautomater.services.node.input import BaseRowInputNode
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.util import resolve_row_payload


def _propagate_row_context(
    node_inputs: dict[str, Any], node_outputs: dict[str, Any]
) -> dict[str, Any]:
    """Ensure `ImagePayload` and `PSDSessionPayload` outputs inherit upstream `RowPayload`."""
    inherited_row = resolve_row_payload(node_inputs)
    if inherited_row is None:
        return node_outputs

    propagated: dict[str, Any] = {}
    for port_name, val in node_outputs.items():
        if isinstance(val, ImagePayload) and val.row is None:
            propagated[port_name] = ImagePayload(
                image=val.image,
                source_name=val.source_name,
                metadata=val.metadata,
                row=inherited_row,
            )
        elif isinstance(val, PSDSessionPayload) and val.row is None:
            propagated[port_name] = PSDSessionPayload(
                engine=val.engine,
                session=val.session,
                template_path=val.template_path,
                row=inherited_row,
            )
        else:
            propagated[port_name] = val
    return propagated


@dataclass
class BatchExecutionSummary:
    """Final summary returned when a pipeline run completes or aborts."""

    total_rows: int = 0
    succeeded_rows: int = 0
    failed_rows: int = 0
    aborted: bool = False
    stopped_by_user: bool = False
    timings: TimingStats = field(default_factory=TimingStats)
    failures_by_node: dict[str, list[NodeFailureRecord]] = field(default_factory=dict)


class PipelineExecutor:
    """Executes a `PipelineGraph` across input rows while recording timings and errors."""

    def __init__(
        self,
        graph: PipelineGraph,
        pipeline_dir: Path | None = None,
        on_report: Callable[[str, str], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        on_timing_updated: Callable[[TimingStats], None] | None = None,
        on_node_failed: Callable[[NodeFailureRecord], None] | None = None,
        cancel_event: threading.Event | None = None,
        row_index: int | None = None,
    ) -> None:
        self.graph = graph
        self.pipeline_dir = pipeline_dir
        self._on_report = on_report
        self._on_progress = on_progress
        self._on_timing_updated = on_timing_updated
        self._on_node_failed = on_node_failed
        self._cancel_event = cancel_event or threading.Event()
        self._row_index: int | None = row_index

    def request_stop(self) -> None:
        """Signal the executor to stop cleanly at the next node or row boundary."""
        self._cancel_event.set()

    def _is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def _find_spreadsheet_node(self, order: list[str]) -> BaseRowInputNode | None:
        for node_id in order:
            node = self.graph.nodes[node_id]
            if isinstance(node, BaseRowInputNode) and node.enabled:
                return node

        return None

    def _gather_inputs(
        self, node_id: str, outputs_by_node: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        gathered: dict[str, Any] = {}
        for conn in self.graph.incoming_connections(node_id):
            upstream = outputs_by_node.get(conn.from_node, {})
            if conn.from_port in upstream:
                gathered[conn.to_port] = upstream[conn.from_port]
        return gathered

    @staticmethod
    def _reset_psd_sessions(outputs_by_node: dict[str, dict[str, Any]]) -> None:
        seen_sessions: set[int] = set()
        for node_outputs in outputs_by_node.values():
            for val in node_outputs.values():
                if (
                    isinstance(val, PSDSessionPayload)
                    and id(val.session) not in seen_sessions
                ):
                    seen_sessions.add(id(val.session))
                    try:
                        val.session.reset()
                    except (
                        Exception
                    ) as exc:  # pylint: disable=broad-exception-caught  # noqa: BLE001
                        logger.warning(
                            "Failed to reset PSD session after error: {0}", exc
                        )

    def execute(self) -> BatchExecutionSummary:
        """Run the full pipeline batch synchronously and return a `BatchExecutionSummary`."""
        order = self.graph.topological_order()
        summary = BatchExecutionSummary()
        node_totals: dict[str, float] = {}
        node_counts: dict[str, int] = {}
        generation_total_time: float = 0.0

        spreadsheet_node = self._find_spreadsheet_node(order)
        rows: list[RowPayload] = []

        try:
            if spreadsheet_node is not None:
                init_ctx = ExecutionContext(
                    engine=self.graph.engine,
                    pipeline_dir=self.pipeline_dir,
                    report_callback=self._on_report,
                )
                rows = spreadsheet_node.load_rows(init_ctx)
            else:
                rows = [RowPayload(values={}, row_index=0)]

            if self._row_index is not None and rows:
                rows = [rows[max(0, min(len(rows) - 1, int(self._row_index)))]]

            summary.total_rows = len(rows)
            if self._on_progress is not None:
                self._on_progress(0, summary.total_rows)

            for idx, row_payload in enumerate(rows):
                if self._is_cancelled():
                    summary.stopped_by_user = True
                    break

                gen_start = time.perf_counter()
                context = ExecutionContext(
                    engine=self.graph.engine,
                    row_index=row_payload.row_index,
                    total_rows=summary.total_rows,
                    is_preview=False,
                    pipeline_dir=self.pipeline_dir,
                    report_callback=self._on_report,
                )
                outputs_by_node: dict[str, dict[str, Any]] = {}
                row_failed = False

                for node_id in order:
                    if self._is_cancelled():
                        summary.stopped_by_user = True
                        break

                    node = self.graph.nodes[node_id]
                    node_inputs = self._gather_inputs(node_id, outputs_by_node)

                    node_start = time.perf_counter()
                    try:
                        if not node.enabled:
                            raw_out = node.passthrough(node_inputs)
                        elif node is spreadsheet_node:
                            raw_out = {"row": row_payload}
                        else:
                            raw_out = node.process(node_inputs, context)
                        outputs_by_node[node_id] = _propagate_row_context(
                            node_inputs, raw_out
                        )
                    except Exception as exc:  # pylint: disable=broad-exception-caught
                        duration = time.perf_counter() - node_start
                        node_totals[node_id] = node_totals.get(node_id, 0.0) + duration
                        node_counts[node_id] = node_counts.get(node_id, 0) + 1

                        record = NodeFailureRecord(
                            node_id=node_id,
                            node_name=node.name,
                            row_index=row_payload.row_index,
                            row_data=dict(row_payload.values),
                            error_message=str(exc),
                            stack_trace=traceback.format_exc(),
                            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        )
                        summary.failures_by_node.setdefault(node_id, []).append(record)
                        logger.error(
                            "Node '{0}' failed on row {1}: {2}",
                            node.name,
                            row_payload.row_index + 1,
                            exc,
                        )
                        if self._on_report is not None:
                            self._on_report(
                                node_id,
                                f"[ERROR] Row {row_payload.row_index + 1}: {exc}",
                            )
                        if self._on_node_failed is not None:
                            self._on_node_failed(record)

                        self._reset_psd_sessions(outputs_by_node)
                        row_failed = True
                        summary.failed_rows += 1
                        break

                    duration = time.perf_counter() - node_start
                    node_totals[node_id] = node_totals.get(node_id, 0.0) + duration
                    node_counts[node_id] = node_counts.get(node_id, 0) + 1
                    summary.timings.node_times[node_id] = duration
                    summary.timings.avg_node_times[node_id] = (
                        node_totals[node_id] / node_counts[node_id]
                    )
                    summary.timings.last_node_id = node_id
                    summary.timings.last_node_duration = duration
                    if self._on_timing_updated is not None:
                        self._on_timing_updated(summary.timings)

                if summary.stopped_by_user:
                    break

                if row_failed and self.graph.error_policy == NodeErrorPolicy.ABORT:
                    summary.aborted = True
                    break

                if not row_failed:
                    gen_duration = time.perf_counter() - gen_start
                    summary.succeeded_rows += 1
                    generation_total_time += gen_duration
                    summary.timings.completed_generations = summary.succeeded_rows
                    summary.timings.last_generation_duration = gen_duration
                    summary.timings.avg_generation_duration = (
                        generation_total_time / summary.succeeded_rows
                    )
                    if self._on_timing_updated is not None:
                        self._on_timing_updated(summary.timings)

                if self._on_progress is not None:
                    self._on_progress(idx + 1, summary.total_rows)

        finally:
            self.graph.teardown()

        return summary


@dataclass
class PreviewResult:
    """Result returned by `PreviewEvaluator.evaluate`."""

    image: Image.Image | None
    summary_text: str
    duration_seconds: float
    error_message: str | None = None
    stack_trace: str | None = None
    cancelled: bool = False


class PreviewEvaluator:
    """Evaluates only the upstream subgraph of a selected node with output caching."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache_epoch: int = 0
        self._cache: dict[str, tuple[str, dict[str, Any]]] = {}

    def clear_cache(self) -> None:
        """Invalidate all cached preview node outputs."""
        with self._lock:
            self._cache_epoch += 1
            self._cache.clear()

    @staticmethod
    def _clone_row(row: RowPayload | None) -> RowPayload | None:
        if row is None:
            return None
        return RowPayload(
            values=dict(row.values),
            row_index=row.row_index,
            base_dir=row.base_dir,
            columns=list(row.columns),
        )

    @classmethod
    def _clone_outputs_for_downstream(cls, outputs: dict[str, Any]) -> dict[str, Any]:
        cloned: dict[str, Any] = {}
        for port_name, val in outputs.items():
            if isinstance(val, ImagePayload):
                cloned[port_name] = ImagePayload(
                    image=val.image.copy(),
                    source_name=val.source_name,
                    metadata=dict(val.metadata),
                    row=cls._clone_row(val.row),
                )
            elif isinstance(val, RowPayload):
                cloned[port_name] = cls._clone_row(val)
            elif isinstance(val, PSDSessionPayload):
                try:
                    cloned_session = val.session.clone()
                except NotImplementedError:
                    cloned[port_name] = val
                else:
                    cloned[port_name] = PSDSessionPayload(
                        engine=val.engine,
                        session=cloned_session,
                        template_path=val.template_path,
                        row=cls._clone_row(val.row),
                    )
            else:
                cloned[port_name] = val
        return cloned

    @staticmethod
    def _render_row_card(row: RowPayload) -> Image.Image:
        """Render a clean key-value preview card when a RowPayload node is selected."""
        lines = [f"Row #{row.row_index + 1}"] + [
            f"{k}: {v}" for k, v in list(row.values.items())[:16]
        ]
        height = max(180, 32 + len(lines) * 22)
        card = Image.new("RGBA", (640, height), (30, 34, 42, 255))
        draw = ImageDraw.Draw(card)
        y_pos = 16
        for idx, line in enumerate(lines):
            fill = (129, 212, 250, 255) if idx == 0 else (224, 228, 235, 255)
            draw.text((20, y_pos), line[:78], fill=fill)
            y_pos += 22
        return card

    def evaluate(
        self,
        graph: PipelineGraph,
        target_node_id: str,
        preview_row_index: int = 0,
        pipeline_dir: Path | None = None,
        on_report: Callable[[str, str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> PreviewResult:
        """Evaluate upstream nodes up to `target_node_id` in memory for `preview_row_index`."""
        start = time.perf_counter()
        with self._lock:
            epoch = self._cache_epoch
        try:
            subgraph_ids = graph.upstream_subgraph(target_node_id)
            context = ExecutionContext(
                engine=graph.engine,
                row_index=max(0, int(preview_row_index)),
                total_rows=1,
                is_preview=True,
                pipeline_dir=pipeline_dir,
                report_callback=on_report,
            )

            outputs_by_node: dict[str, dict[str, Any]] = {}
            signatures_by_node: dict[str, str] = {}
            last_inputs: dict[str, Any] = {}

            for node_id in subgraph_ids:
                if cancel_event is not None and cancel_event.is_set():
                    return PreviewResult(
                        image=None,
                        summary_text="Preview cancelled.",
                        duration_seconds=time.perf_counter() - start,
                        cancelled=True,
                    )

                node = graph.nodes[node_id]
                incoming = graph.incoming_connections(node_id)
                upstream_sigs = tuple(
                    (
                        c.from_node,
                        c.from_port,
                        c.to_port,
                        signatures_by_node[c.from_node],
                    )
                    for c in incoming
                )
                node_sig = repr(
                    (
                        node.NODE_TYPE_ID,
                        node.enabled,
                        sorted(node.parameters.items()),
                        preview_row_index if not incoming else 0,
                        upstream_sigs,
                    )
                )
                signatures_by_node[node_id] = node_sig

                node_inputs: dict[str, Any] = {}
                for conn in incoming:
                    src_out = outputs_by_node.get(conn.from_node, {})
                    if conn.from_port in src_out:
                        node_inputs[conn.to_port] = src_out[conn.from_port]
                node_inputs = self._clone_outputs_for_downstream(node_inputs)
                last_inputs = node_inputs

                with self._lock:
                    cached = (
                        self._cache.get(node_id) if self._cache_epoch == epoch else None
                    )
                if cached is not None and cached[0] == node_sig:
                    outputs_by_node[node_id] = self._clone_outputs_for_downstream(
                        cached[1]
                    )
                    continue

                if not node.enabled:
                    computed = node.passthrough(node_inputs)
                else:
                    computed = node.process(node_inputs, context)

                if cancel_event is not None and cancel_event.is_set():
                    return PreviewResult(
                        image=None,
                        summary_text="Preview cancelled.",
                        duration_seconds=time.perf_counter() - start,
                        cancelled=True,
                    )

                computed = _propagate_row_context(node_inputs, computed)
                cached_copy = self._clone_outputs_for_downstream(computed)
                with self._lock:
                    if self._cache_epoch == epoch:
                        self._cache[node_id] = (node_sig, cached_copy)
                outputs_by_node[node_id] = computed

            if cancel_event is not None and cancel_event.is_set():
                return PreviewResult(
                    image=None,
                    summary_text="Preview cancelled.",
                    duration_seconds=time.perf_counter() - start,
                    cancelled=True,
                )

            target_node = graph.nodes[target_node_id]
            target_outputs = outputs_by_node.get(target_node_id, {})
            preview_img = target_node.render_preview(
                target_outputs, last_inputs, context
            )
            if preview_img is None:
                for val in list(target_outputs.values()) + list(last_inputs.values()):
                    if isinstance(val, RowPayload):
                        preview_img = self._render_row_card(val)
                        break

            elapsed = time.perf_counter() - start
            return PreviewResult(
                image=preview_img,
                summary_text=f"{target_node.name} ({elapsed * 1000.0:.1f} ms)",
                duration_seconds=elapsed,
            )
        except (
            Exception
        ) as exc:  # pylint: disable=broad-exception-caught  # noqa: BLE001
            elapsed = time.perf_counter() - start
            return PreviewResult(
                image=None,
                summary_text=f"Preview unavailable: {exc}",
                duration_seconds=elapsed,
                error_message=str(exc),
                stack_trace=traceback.format_exc(),
            )
