from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from PySide6 import QtGui, QtWidgets


@dataclass(frozen=True)
class _LogEntry:
    timestamp: str
    node_id: str
    node_name: str
    message: str


class LogDockWidget(QtWidgets.QDockWidget):
    """Filterable log panel receiving node `report` messages."""

    _ALL_FILTER = "__all__"
    _SELECTED_FILTER = "__selected__"

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__("Node Reports & Logs", parent)
        self.setObjectName("LogDockWidget")

        self._entries: list[_LogEntry] = []
        self._selected_node_id: str | None = None
        self._known_nodes: dict[str, str] = {}

        container = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)

        toolbar = QtWidgets.QHBoxLayout()
        toolbar.addWidget(QtWidgets.QLabel("Show:"))
        self._filter_combo = QtWidgets.QComboBox()
        self._filter_combo.addItem("All Nodes", self._ALL_FILTER)
        self._filter_combo.addItem("Selected Node Only", self._SELECTED_FILTER)
        self._filter_combo.currentIndexChanged.connect(self._rerender_entries)
        toolbar.addWidget(self._filter_combo, stretch=1)

        clear_btn = QtWidgets.QPushButton("Clear")
        clear_btn.clicked.connect(self.clear_logs)
        toolbar.addWidget(clear_btn)
        layout.addLayout(toolbar)

        self._text_view = QtWidgets.QPlainTextEdit()
        self._text_view.setReadOnly(True)
        mono = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        self._text_view.setFont(mono)
        layout.addWidget(self._text_view, stretch=1)

        self.setWidget(container)

    def set_selected_node_id(self, node_id: str | None) -> None:
        """Update the active canvas node selection for the 'Selected Node Only' filter."""
        self._selected_node_id = node_id
        if self._filter_combo.currentData() == self._SELECTED_FILTER:
            self._rerender_entries()

    def append_report(self, node_id: str, node_name: str, message: str) -> None:
        """Record and display a report emitted by `node_id`."""
        ts = datetime.now().strftime("%H:%M:%S")
        entry = _LogEntry(
            timestamp=ts,
            node_id=node_id,
            node_name=node_name,
            message=message,
        )
        self._entries.append(entry)

        if node_id and node_id not in self._known_nodes:
            self._known_nodes[node_id] = node_name
            self._filter_combo.addItem(f"Node: {node_name}", node_id)

        if self._matches_filter(entry):
            self._text_view.appendPlainText(self._format_entry(entry))

    def append_system(self, message: str) -> None:
        """Append a pipeline-level lifecycle message."""
        self.append_report("", "Pipeline", message)

    def clear_logs(self) -> None:
        """Clear all stored log messages."""
        self._entries.clear()
        self._text_view.clear()

    def log_text(self) -> str:
        """Return currently displayed log text."""
        return self._text_view.toPlainText()

    @staticmethod
    def _format_entry(entry: _LogEntry) -> str:
        return f"[{entry.timestamp}] [{entry.node_name}] {entry.message}"

    def _matches_filter(self, entry: _LogEntry) -> bool:
        mode = self._filter_combo.currentData()
        if mode == self._ALL_FILTER or mode is None:
            return True
        if mode == self._SELECTED_FILTER:
            return (
                bool(self._selected_node_id) and entry.node_id == self._selected_node_id
            )
        return entry.node_id == str(mode)

    def _rerender_entries(self) -> None:
        lines = [
            self._format_entry(entry)
            for entry in self._entries
            if self._matches_filter(entry)
        ]
        self._text_view.setPlainText("\n".join(lines))
