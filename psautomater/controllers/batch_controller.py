from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore

from psautomater.controllers.pipeline_worker import PipelineWorker
from psautomater.models.error import NodeFailureRecord
from psautomater.models.timing import TimingStats
from psautomater.services.node.registry import NodeRegistry
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.runtime import BatchExecutionSummary


class BatchController(QtCore.QObject):
    """Owns the background `PipelineWorker` lifecycle and captures node failure records."""

    batch_started = QtCore.Signal(str, str)
    stop_requested = QtCore.Signal()
    report_emitted = QtCore.Signal(str, str)
    progress_updated = QtCore.Signal(int, int)
    timing_updated = QtCore.Signal(object)
    node_failed = QtCore.Signal(object)
    batch_finished = QtCore.Signal(object)

    def __init__(self, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._worker: PipelineWorker | None = None
        self._active_row_index: int | None = None
        self._failures_by_node: dict[str, list[NodeFailureRecord]] = {}

    def is_running(self) -> bool:
        """Return True when a batch worker thread is actively executing."""
        return self._worker is not None and self._worker.isRunning()

    def active_row_index(self) -> int | None:
        """Return the targeted single-row index for the active run, or None for full batch."""
        return self._active_row_index

    def failures_for_node(self, node_id: str) -> list[NodeFailureRecord]:
        """Return captured failure records for `node_id` in the most recent run."""
        return list(self._failures_by_node.get(node_id, []))

    def clear_failures(self) -> None:
        """Discard recorded per-node failures."""
        self._failures_by_node.clear()

    def start(
        self,
        graph: PipelineGraph,
        registry: NodeRegistry,
        pipeline_dir: Path,
        row_index: int | None = None,
    ) -> None:
        """Validate/clone `graph` and launch asynchronous `PipelineWorker` execution."""
        if self.is_running():
            return

        snapshot_dict = graph.to_dict(base_dir=pipeline_dir)
        execution_graph = PipelineGraph.from_dict(
            snapshot_dict,
            registry=registry,
            base_dir=pipeline_dir,
            check_host_engine=True,
        )
        _ = execution_graph.topological_order()

        self._failures_by_node.clear()
        self._active_row_index = row_index
        worker = PipelineWorker(
            graph=execution_graph,
            pipeline_dir=pipeline_dir,
            parent=self,
            row_index=row_index,
        )
        self._worker = worker
        _ = worker.report_emitted.connect(self.report_emitted.emit)
        _ = worker.progress_updated.connect(self.progress_updated.emit)
        _ = worker.timing_updated.connect(self._on_timing_updated)
        _ = worker.node_failed.connect(self._on_worker_node_failed)
        _ = worker.batch_finished.connect(self._on_worker_finished)

        self.batch_started.emit(
            execution_graph.engine.value, execution_graph.error_policy.value
        )
        worker.start()

    def request_stop(self) -> None:
        """Ask the running worker thread to cancel cleanly at the next boundary."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_stop()
            self.stop_requested.emit()

    def shutdown(self, timeout_ms: int = 3000) -> None:
        """Stop any running worker thread and wait up to `timeout_ms` before exit."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_stop()
            _ = self._worker.wait(timeout_ms)

    def _on_timing_updated(self, stats: TimingStats) -> None:
        self.timing_updated.emit(stats)

    def _on_worker_node_failed(self, record: NodeFailureRecord) -> None:
        self._failures_by_node.setdefault(record.node_id, []).append(record)
        self.node_failed.emit(record)

    def _on_worker_finished(self, summary: BatchExecutionSummary) -> None:
        self._worker = None
        self._active_row_index = None
        self.batch_finished.emit(summary)
