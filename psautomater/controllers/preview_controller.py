from __future__ import annotations

import copy
import threading
from collections.abc import Callable
from pathlib import Path
from typing import override

from PySide6 import QtCore

from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.runtime import PreviewEvaluator, PreviewResult
from psautomater.views.preview_dock import PreviewDockWidget


def _snapshot_graph(graph: PipelineGraph) -> PipelineGraph:
    """Create an isolated shallow-structure copy of `graph` for background evaluation."""
    snapshot = PipelineGraph(engine=graph.engine, error_policy=graph.error_policy)
    for node in graph.nodes.values():
        cloned_node = type(node)(
            node_id=node.node_id,
            name=node.name,
            enabled=node.enabled,
            pos=node.pos,
            parameters=copy.deepcopy(node.parameters),
        )
        _ = snapshot.add_node(cloned_node)
    for conn in graph.connections:
        _ = snapshot.connect(conn.from_node, conn.from_port, conn.to_node, conn.to_port)
    return snapshot


class _PreviewWorker(QtCore.QThread):
    """Background worker evaluating `PreviewEvaluator.evaluate` off the GUI thread."""

    report_emitted = QtCore.Signal(int, str, str)
    preview_ready = QtCore.Signal(int, object)

    def __init__(
        self,
        request_id: int,
        evaluator: PreviewEvaluator,
        graph: PipelineGraph,
        target_node_id: str,
        preview_row: int,
        pipeline_dir: Path | None,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._request_id = request_id
        self._evaluator = evaluator
        self._graph = graph
        self._target_node_id = target_node_id
        self._preview_row = preview_row
        self._pipeline_dir = pipeline_dir
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        """Signal cooperative cancellation to the running evaluation."""
        self._cancel_event.set()

    def _forward_report(self, node_id: str, message: str) -> None:
        if not self._cancel_event.is_set():
            self.report_emitted.emit(self._request_id, node_id, message)

    @override
    def run(self) -> None:
        """Evaluate the preview snapshot in the background and emit `preview_ready`."""
        try:
            result = self._evaluator.evaluate(
                graph=self._graph,
                target_node_id=self._target_node_id,
                preview_row_index=self._preview_row,
                pipeline_dir=self._pipeline_dir,
                on_report=self._forward_report,
                cancel_event=self._cancel_event,
            )
        finally:
            self._graph.teardown()
        self.preview_ready.emit(self._request_id, result)


class PreviewController(QtCore.QObject):
    """Drives debounced, non-blocking live preview evaluation for `PreviewDockWidget`."""

    preview_completed = QtCore.Signal(object)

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

        self._worker: _PreviewWorker | None = None
        self._request_id: int = 0
        self._rerun_requested: bool = False

        self._debounce = QtCore.QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        _ = self._debounce.timeout.connect(self._start_async_preview)

        _ = self._view.refresh_requested.connect(self.force_refresh)
        _ = self._view.auto_toggled.connect(self._on_auto_toggled)

    def is_running(self) -> bool:
        """Return True while a background preview evaluation thread is active."""
        return self._worker is not None and self._worker.isRunning()

    def invalidate_cache(self) -> None:
        """Clear cached upstream preview outputs and cancel any stale worker."""
        self._request_id += 1
        if self._worker is not None:
            self._worker.cancel()
        self._evaluator.clear_cache()

    def schedule_preview(
        self,
        graph: PipelineGraph,
        node_id: str | None,
        preview_row: int = 0,
        pipeline_dir: Path | None = None,
        on_report: Callable[[str, str], None] | None = None,
    ) -> None:
        """Debounce and schedule an asynchronous preview evaluation for `node_id`."""
        self._pending_graph = graph
        self._pending_node_id = node_id
        self._pending_row = preview_row
        self._pending_dir = pipeline_dir
        self._pending_report = on_report
        self._request_id += 1

        if node_id is None or node_id not in graph.nodes:
            self._debounce.stop()
            self._rerun_requested = False
            if self._worker is not None:
                self._worker.cancel()
            self._view.show_idle()
            return

        if self._view.is_auto_enabled():
            if self._worker is not None:
                self._worker.cancel()
            self._debounce.start()

    def evaluate_now(self) -> PreviewResult | None:
        """Execute any pending preview request synchronously and return its result."""
        self._debounce.stop()
        self._rerun_requested = False
        self._stop_active_worker()
        return self._run_pending_preview()

    def force_refresh(self) -> None:
        """Invalidate the preview cache and start an asynchronous preview immediately."""
        self._debounce.stop()
        self.invalidate_cache()
        self._start_async_preview()

    def shutdown(self, timeout_ms: int = 3000) -> None:
        """Cancel and wait for any active preview worker before teardown."""
        self._debounce.stop()
        self._rerun_requested = False
        self._request_id += 1
        self._stop_active_worker(timeout_ms=timeout_ms)

    def _stop_active_worker(self, timeout_ms: int = 3000) -> None:
        worker = self._worker
        if worker is None:
            return
        worker.cancel()
        if worker.isRunning():
            _ = worker.wait(timeout_ms)
        if not worker.isRunning():
            self._worker = None

    def _on_auto_toggled(self, enabled: bool) -> None:
        if (
            enabled
            and self._pending_graph is not None
            and self._pending_node_id is not None
            and self._pending_node_id in self._pending_graph.nodes
        ):
            self._debounce.start()

    def _start_async_preview(self) -> None:
        if (
            self._pending_graph is None
            or self._pending_node_id is None
            or self._pending_node_id not in self._pending_graph.nodes
        ):
            return

        node = self._pending_graph.nodes[self._pending_node_id]
        if self.is_running():
            self._rerun_requested = True
            if self._worker is not None:
                self._worker.cancel()
            self._view.show_loading(title=f"Preview: {node.name}")
            return

        self._request_id += 1
        request_id = self._request_id
        self._rerun_requested = False

        snapshot = _snapshot_graph(self._pending_graph)
        self._view.show_loading(title=f"Preview: {node.name}")

        worker = _PreviewWorker(
            request_id=request_id,
            evaluator=self._evaluator,
            graph=snapshot,
            target_node_id=self._pending_node_id,
            preview_row=self._pending_row,
            pipeline_dir=self._pending_dir,
            parent=self,
        )
        self._worker = worker
        _ = worker.report_emitted.connect(self._on_worker_report)
        _ = worker.preview_ready.connect(self._on_worker_ready)
        _ = worker.finished.connect(self._on_worker_thread_finished)
        worker.start()

    def _on_worker_report(self, request_id: int, node_id: str, message: str) -> None:
        if request_id != self._request_id:
            return
        if self._pending_report is not None:
            self._pending_report(node_id, message)

    def _on_worker_ready(self, request_id: int, result: PreviewResult) -> None:
        if request_id != self._request_id or result.cancelled:
            return
        self._apply_result(result)
        self.preview_completed.emit(result)

    def _on_worker_thread_finished(self) -> None:
        sender = self.sender()
        if sender is self._worker:
            self._worker = None
        if sender is not None:
            sender.deleteLater()
        if self._rerun_requested:
            self._rerun_requested = False
            self._start_async_preview()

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
        self._apply_result(result)
        self.preview_completed.emit(result)
        return result

    def _apply_result(self, result: PreviewResult) -> None:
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
