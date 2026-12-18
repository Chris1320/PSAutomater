from __future__ import annotations

from PySide6 import QtWidgets

from psautomater.models.timing import TimingStats


class TelemetryFooterBar(QtWidgets.QWidget):
    """Footer bar displaying batch progress, per-node timings, and generation averages."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 6)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Idle")
        layout.addWidget(self.progress_bar, stretch=2)

        self._node_time_lbl = QtWidgets.QLabel("Node: -")
        self._avg_node_lbl = QtWidgets.QLabel("Avg Node: -")
        self._gen_time_lbl = QtWidgets.QLabel("Gen: -")
        self._avg_gen_lbl = QtWidgets.QLabel("Avg Gen: -")

        for lbl in (
            self._node_time_lbl,
            self._avg_node_lbl,
            self._gen_time_lbl,
            self._avg_gen_lbl,
        ):
            lbl.setStyleSheet("padding: 0 8px; color: #CFD8DC;")
            layout.addWidget(lbl)

    def reset(self) -> None:
        """Reset progress and timing indicators prior to a batch run."""
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Preparing...")
        self._node_time_lbl.setText("Node: -")
        self._avg_node_lbl.setText("Avg Node: -")
        self._gen_time_lbl.setText("Gen: -")
        self._avg_gen_lbl.setText("Avg Gen: -")

    def update_progress(self, completed: int, total: int) -> None:
        """Update batch row completion progress."""
        maximum = max(1, total)
        self.progress_bar.setMaximum(maximum)
        self.progress_bar.setValue(min(completed, maximum))
        self.progress_bar.setFormat(f"{completed} / {total} row(s)")

    def update_timings(self, stats: TimingStats, node_names: dict[str, str]) -> None:
        """Update live and average node/generation timing readouts."""
        if stats.last_node_id:
            label = node_names.get(stats.last_node_id, stats.last_node_id)
            last_ms = stats.last_node_duration * 1000.0
            avg_ms = stats.avg_node_times.get(stats.last_node_id, 0.0) * 1000.0
            self._node_time_lbl.setText(f"Node ({label}): {last_ms:.1f} ms")
            self._avg_node_lbl.setText(f"Avg ({label}): {avg_ms:.1f} ms")

        if stats.completed_generations > 0:
            gen_ms = stats.last_generation_duration * 1000.0
            avg_gen_ms = stats.avg_generation_duration * 1000.0
            self._gen_time_lbl.setText(f"Gen: {gen_ms:.1f} ms")
            self._avg_gen_lbl.setText(f"Avg Gen: {avg_gen_ms:.1f} ms")

    def timing_summary_text(self) -> str:
        """Return concatenated footer timing labels for diagnostics and tests."""
        return " | ".join(
            [
                self._node_time_lbl.text(),
                self._avg_node_lbl.text(),
                self._gen_time_lbl.text(),
                self._avg_gen_lbl.text(),
            ]
        )
