from PySide6 import QtCore, QtGui, QtWidgets

from psautomater.models.error import NodeFailureRecord


class ErrorInspectorDialog(QtWidgets.QDialog):
    """Displays captured `NodeFailureRecord` entries and stack traces for a node."""

    def __init__(
        self,
        node_name: str,
        failures: list[NodeFailureRecord],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._failures = failures
        self.setWindowTitle(f"Node Failures - {node_name}")
        self.resize(860, 560)

        layout = QtWidgets.QVBoxLayout(self)
        header = QtWidgets.QLabel(
            f"Captured {len(failures)} failure(s) on node '{node_name}':"
        )
        layout.addWidget(header)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)

        self._list_widget = QtWidgets.QListWidget()
        for idx, rec in enumerate(failures):
            label = f"Row #{rec.row_index + 1} ({rec.timestamp}): {rec.error_message}"
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, idx)
            self._list_widget.addItem(item)
        self._list_widget.currentItemChanged.connect(self._on_failure_selected)
        splitter.addWidget(self._list_widget)

        detail_widget = QtWidgets.QWidget()
        detail_layout = QtWidgets.QVBoxLayout(detail_widget)
        detail_layout.setContentsMargins(0, 0, 0, 0)

        self._summary_lbl = QtWidgets.QLabel()
        self._summary_lbl.setWordWrap(True)
        self._summary_lbl.setStyleSheet("color: #EF5350; font-weight: bold;")
        detail_layout.addWidget(self._summary_lbl)

        self._trace_edit = QtWidgets.QPlainTextEdit()
        self._trace_edit.setReadOnly(True)
        mono_font = QtGui.QFontDatabase.systemFont(
            QtGui.QFontDatabase.SystemFont.FixedFont
        )
        self._trace_edit.setFont(mono_font)
        detail_layout.addWidget(self._trace_edit)

        splitter.addWidget(detail_widget)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter)

        footer = QtWidgets.QHBoxLayout()
        copy_btn = QtWidgets.QPushButton("Copy Stack Trace")
        copy_btn.clicked.connect(self._copy_trace)
        footer.addWidget(copy_btn)
        footer.addStretch()

        close_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Close
        )
        close_box.rejected.connect(self.reject)
        close_box.accepted.connect(self.accept)
        footer.addWidget(close_box)
        layout.addLayout(footer)

        if self._list_widget.count() > 0:
            self._list_widget.setCurrentRow(0)

    def _on_failure_selected(
        self,
        current: QtWidgets.QListWidgetItem | None,
        previous: QtWidgets.QListWidgetItem | None,  # pylint: disable=unused-argument
    ) -> None:
        if current is None:
            return
        idx = int(current.data(QtCore.Qt.ItemDataRole.UserRole))
        rec = self._failures[idx]
        self._summary_lbl.setText(
            f"Row #{rec.row_index + 1} failed at {rec.timestamp}: {rec.error_message}"
        )
        row_preview = "\n".join(f"  {k}: {v}" for k, v in rec.row_data.items())
        content = (
            f"Row Data:\n{row_preview or '  (empty)'}\n\n"
            f"Stack Trace:\n{rec.stack_trace}"
        )
        self._trace_edit.setPlainText(content)

    def _copy_trace(self) -> None:
        clipboard = QtWidgets.QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._trace_edit.toPlainText())
