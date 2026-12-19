from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Final, override

from loguru import logger
from PySide6 import QtCore

from psautomater.models.error import NodeFailureRecord
from psautomater.models.timing import TimingStats
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.runtime import BatchExecutionSummary, PipelineExecutor


class PipelineWorker(QtCore.QThread):
    """Runs a `PipelineGraph` batch on a worker thread and forwards telemetry signals."""

    report_emitted = QtCore.Signal(str, str)
    progress_updated = QtCore.Signal(int, int)
    timing_updated = QtCore.Signal(object)
    node_failed = QtCore.Signal(object)
    batch_finished = QtCore.Signal(object)

    def __init__(
        self,
        graph: PipelineGraph,
        pipeline_dir: Path | None = None,
        parent: QtCore.QObject | None = None,
        row_index: int | None = None,
    ) -> None:
        """
        Args:
            graph: The `PipelineGraph` to execute.
            pipeline_dir: Optional directory to use for pipeline execution context.
            parent: Optional parent `QObject` for the thread.
            row_index: Optional zero-based row index to execute alone for testing.
        """

        super().__init__(parent)
        logger.debug("Initializing PipelineWorker with graph: {}", graph)
        self._executor: Final = PipelineExecutor(
            graph=graph,
            pipeline_dir=pipeline_dir,
            on_report=self._forward_report,
            on_progress=self._forward_progress,
            on_timing_updated=self._forward_timing,
            on_node_failed=self._forward_failure,
            row_index=row_index,
        )

    def request_stop(self) -> None:
        """Request batch termination after the active node finishes."""

        logger.debug("Requesting stop for PipelineWorker")
        self._executor.request_stop()

    def _forward_report(self, node_id: str, message: str) -> None:
        """Forward a report message from a node to the main thread.

        Args:
            node_id: The ID of the node emitting the report.
            message: The message to forward.
        """

        logger.debug("Forwarding report from node {}: {}", node_id, message)
        self.report_emitted.emit(node_id, message)

    def _forward_progress(self, completed: int, total: int) -> None:
        """Forward progress updates from the executor to the main thread.

        Args:
            completed: The number of completed rows.
            total: The total number of rows in the batch.
        """

        logger.debug("Forwarding progress: {}/{}", completed, total)
        self.progress_updated.emit(completed, total)

    def _forward_timing(self, stats: TimingStats) -> None:
        """Forward timing stats from the executor to the main thread."""

        logger.debug("Forwarding timing stats: {}", stats)
        self.timing_updated.emit(copy.deepcopy(stats))

    def _forward_failure(self, record: NodeFailureRecord) -> None:
        """Forward a node failure record from the executor to the main thread."""

        logger.debug("Forwarding node failure: {}", record)
        self.node_failed.emit(record)

    @override
    def run(self) -> None:
        """Execute the batch and emit `batch_finished` with the final summary."""

        com_initialized = False
        if sys.platform == "win32":
            try:
                import comtypes  # pylint: disable=import-outside-toplevel

                logger.debug("Initializing COM library.")
                comtypes.CoInitialize()
                com_initialized = True

            except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001
                logger.warning("Failed to initialize COM library.")
                com_initialized = False

        try:
            logger.debug("Starting batch execution.")
            summary: BatchExecutionSummary = self._executor.execute()

        finally:
            if com_initialized:
                try:
                    import comtypes  # pylint: disable=import-outside-toplevel

                    logger.debug("Uninitializing COM library.")
                    comtypes.CoUninitialize()

                except (
                    Exception  # pylint: disable=broad-exception-caught  # noqa: BLE001
                ):
                    logger.warning("Failed to uninitialize COM library.")

        logger.debug("Batch execution finished. Emitting summary.")
        self.batch_finished.emit(summary)
