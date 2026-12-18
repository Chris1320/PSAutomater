from __future__ import annotations

import copy
from collections.abc import Callable, Sequence
from typing import Any, override

from PySide6 import QtCore, QtWidgets

from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.ui import NodeConfigSnapshot, NodeConfigUpdate
from psautomater.views.dialogs.base_dialog import BaseNodeConfigDialog


class KeyValueTableEditor(QtWidgets.QWidget):
    """Two-column table widget for editing `ParamKind.JSON_DICT` string mappings."""

    changed = QtCore.Signal()

    def __init__(
        self,
        initial: dict[str, Any] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._table = QtWidgets.QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels(["Key", "Value / Template"])
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self._table.setMinimumHeight(140)
        layout.addWidget(self._table)

        btn_row = QtWidgets.QHBoxLayout()
        add_btn = QtWidgets.QPushButton("Add Row")
        _ = add_btn.clicked.connect(self._on_add_row)
        remove_btn = QtWidgets.QPushButton("Remove Selected")
        _ = remove_btn.clicked.connect(self._on_remove_selected)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        if initial:
            for key, value in initial.items():
                self._append_row(str(key), str(value))

        _ = self._table.itemChanged.connect(lambda _item: self.changed.emit())

    def _append_row(self, key: str = "", value: str = "") -> None:
        row_idx = self._table.rowCount()
        self._table.insertRow(row_idx)
        self._table.setItem(row_idx, 0, QtWidgets.QTableWidgetItem(key))
        self._table.setItem(row_idx, 1, QtWidgets.QTableWidgetItem(value))

    def _on_add_row(self) -> None:
        self._append_row("", "")
        self.changed.emit()

    def _on_remove_selected(self) -> None:
        selected_rows = sorted(
            {index.row() for index in self._table.selectedIndexes()}, reverse=True
        )
        for row_idx in selected_rows:
            self._table.removeRow(row_idx)
        if selected_rows:
            self.changed.emit()

    def to_dict(self) -> dict[str, str]:
        """Extract non-empty key-value entries from the table."""
        result: dict[str, str] = {}
        for row_idx in range(self._table.rowCount()):
            key_item = self._table.item(row_idx, 0)
            val_item = self._table.item(row_idx, 1)
            key = key_item.text().strip() if key_item is not None else ""
            val = val_item.text() if val_item is not None else ""
            if key:
                result[key] = val
        return result


class NodeParameterDialog(BaseNodeConfigDialog):
    """Auto-generated modal configuration dialog for any `NodeConfigSnapshot`."""

    def __init__(
        self,
        snapshot: NodeConfigSnapshot,
        layer_suggestions: Sequence[str] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(snapshot=snapshot, parent=parent)
        self._layer_suggestions = list(layer_suggestions or [])
        self._getters: dict[str, Callable[[], Any]] = {}

        self.setWindowTitle(f"Configure Node - {snapshot.name}")
        self.setMinimumWidth(520)

        main_layout = QtWidgets.QVBoxLayout(self)

        meta_group = QtWidgets.QGroupBox("Node Identity")
        meta_form = QtWidgets.QFormLayout(meta_group)

        type_lbl = QtWidgets.QLabel(f"{snapshot.type_id} (v{snapshot.version_str})")
        type_lbl.setStyleSheet("color: #90A4AE;")
        meta_form.addRow("Type:", type_lbl)

        self._name_edit = QtWidgets.QLineEdit(snapshot.name)
        meta_form.addRow("Display Name:", self._name_edit)

        self._enabled_chk = QtWidgets.QCheckBox("Node is enabled during execution")
        self._enabled_chk.setChecked(snapshot.enabled)
        meta_form.addRow("Status:", self._enabled_chk)

        if snapshot.description:
            desc_lbl = QtWidgets.QLabel(snapshot.description)
            desc_lbl.setWordWrap(True)
            desc_lbl.setStyleSheet("color: #B0BEC5;")
            meta_form.addRow("Description:", desc_lbl)

        main_layout.addWidget(meta_group)

        specs = snapshot.parameter_specs
        if specs:
            param_group = QtWidgets.QGroupBox("Parameters")
            param_form = QtWidgets.QFormLayout(param_group)
            for spec in specs:
                widget, getter = self._create_spec_editor(spec)
                self._getters[spec.name] = getter
                if spec.description:
                    widget.setToolTip(spec.description)
                param_form.addRow(f"{spec.label}:", widget)
            main_layout.addWidget(param_group)

        main_layout.addWidget(self.create_standard_buttons())

    def _create_spec_editor(
        self, spec: NodeParameterSpec
    ) -> tuple[QtWidgets.QWidget, Callable[[], Any]]:
        current = self._snapshot.parameters.get(spec.name, spec.default)

        if spec.kind == NodeParamKind.BOOL:
            chk = QtWidgets.QCheckBox()
            chk.setChecked(bool(current))
            return chk, chk.isChecked

        if spec.kind == NodeParamKind.INT:
            spin = QtWidgets.QSpinBox()
            spin.setMinimum(
                int(spec.min_value) if spec.min_value is not None else -1_000_000
            )
            spin.setMaximum(
                int(spec.max_value) if spec.max_value is not None else 1_000_000
            )
            spin.setValue(int(current))
            return spin, spin.value

        if spec.kind == NodeParamKind.FLOAT:
            dspin = QtWidgets.QDoubleSpinBox()
            dspin.setDecimals(2)
            dspin.setSingleStep(0.1)
            dspin.setMinimum(
                float(spec.min_value) if spec.min_value is not None else -1_000_000.0
            )
            dspin.setMaximum(
                float(spec.max_value) if spec.max_value is not None else 1_000_000.0
            )
            dspin.setValue(float(current))
            return dspin, dspin.value

        if spec.kind == NodeParamKind.CHOICE:
            combo = QtWidgets.QComboBox()
            combo.addItems(list(spec.choices))
            if str(current) in spec.choices:
                combo.setCurrentText(str(current))
            return combo, combo.currentText

        if spec.kind == NodeParamKind.MULTILINE:
            text_edit = QtWidgets.QPlainTextEdit()
            text_edit.setPlainText(str(current or ""))
            text_edit.setMinimumHeight(90)
            return text_edit, text_edit.toPlainText

        if spec.kind in (NodeParamKind.FILE_OPEN, NodeParamKind.DIR_PATH):
            return self._create_path_picker(spec, str(current or ""))

        if spec.kind == NodeParamKind.JSON_DICT:
            mapping = current if isinstance(current, dict) else {}
            kv_editor = KeyValueTableEditor(initial=mapping, parent=self)
            return kv_editor, kv_editor.to_dict

        line_edit = QtWidgets.QLineEdit(str(current or ""))
        if spec.name == "layer_name" and self._layer_suggestions:
            completer = QtWidgets.QCompleter(self._layer_suggestions, line_edit)
            completer.setCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)
            line_edit.setCompleter(completer)
        return line_edit, line_edit.text

    def _create_path_picker(
        self, spec: NodeParameterSpec, initial_text: str
    ) -> tuple[QtWidgets.QWidget, Callable[[], str]]:
        row = QtWidgets.QWidget(self)
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)

        line_edit = QtWidgets.QLineEdit(initial_text)
        browse_btn = QtWidgets.QPushButton("Browse...")

        def _browse() -> None:
            if spec.kind == NodeParamKind.DIR_PATH:
                chosen = QtWidgets.QFileDialog.getExistingDirectory(
                    self, f"Select {spec.label}", line_edit.text()
                )
            else:
                chosen, _ = QtWidgets.QFileDialog.getOpenFileName(
                    self,
                    f"Select {spec.label}",
                    line_edit.text(),
                    spec.file_filter or "All Files (*)",
                )
            if chosen:
                line_edit.setText(chosen)

        _ = browse_btn.clicked.connect(_browse)
        layout.addWidget(line_edit, stretch=1)
        layout.addWidget(browse_btn)
        return row, line_edit.text

    @override
    def build_update(self) -> NodeConfigUpdate:
        """Collect current form values into a `NodeConfigUpdate`."""
        new_name = self._name_edit.text().strip() or self._snapshot.name
        updated_params = copy.deepcopy(self._snapshot.parameters)
        for param_name, getter in self._getters.items():
            updated_params[param_name] = getter()
        return NodeConfigUpdate(
            name=new_name,
            enabled=self._enabled_chk.isChecked(),
            parameters=updated_params,
        )
