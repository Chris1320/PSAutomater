from __future__ import annotations

import copy
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import override

from PIL import Image
from PySide6 import QtCore, QtGui, QtWidgets

from psautomater.models.ui import (
    LayerMapperContext,
    NodeConfigSnapshot,
    NodeConfigUpdate,
)
from psautomater.views._qt_utils import pil_to_qpixmap
from psautomater.views.dialogs.base_dialog import BaseNodeConfigDialog


def _default_port_name(layer_name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", layer_name).strip("_") or "layer"
    return f"img_{cleaned}"


class TemplateTextEdit(QtWidgets.QPlainTextEdit):
    """Plain text editor offering `{column}` popup completion when `{` is typed."""

    def __init__(
        self,
        columns: list[str] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._columns = list(columns or [])
        self._completer = QtWidgets.QCompleter(self._columns, self)
        self._completer.setWidget(self)
        self._completer.setCompletionMode(
            QtWidgets.QCompleter.CompletionMode.PopupCompletion
        )
        self._completer.setCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)
        self._completer.activated.connect(self._insert_completion)

    def set_columns(self, columns: list[str]) -> None:
        """Update the list of autocompletable column names."""
        self._columns = list(columns)
        model = QtCore.QStringListModel(self._columns, self._completer)
        self._completer.setModel(model)

    def _insert_completion(self, completion: str) -> None:
        cursor = self.textCursor()
        doc_text = self.toPlainText()
        pos = cursor.position()
        brace_pos = doc_text.rfind("{", 0, pos)
        if brace_pos != -1:
            cursor.setPosition(brace_pos)
            cursor.setPosition(pos, QtGui.QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(f"{{{completion}}}")
            self.setTextCursor(cursor)

    def keyPressEvent(  # pylint: disable=invalid-name
        self, event: QtGui.QKeyEvent
    ) -> None:
        """Show `{column}` completion popup when typing inside curly braces."""
        popup = self._completer.popup()
        if popup is not None and popup.isVisible():
            if event.key() in (
                QtCore.Qt.Key.Key_Enter,
                QtCore.Qt.Key.Key_Return,
                QtCore.Qt.Key.Key_Escape,
                QtCore.Qt.Key.Key_Tab,
                QtCore.Qt.Key.Key_Backtab,
            ):
                event.ignore()
                return

        super().keyPressEvent(event)
        if not self._columns:
            return

        pos = self.textCursor().position()
        before = self.toPlainText()[:pos]
        last_open = before.rfind("{")
        last_close = before.rfind("}")
        if last_open != -1 and last_open > last_close:
            prefix = before[last_open + 1 :]
            self._completer.setCompletionPrefix(prefix)
            if popup is not None:
                rect = self.cursorRect()
                rect.setWidth(
                    popup.sizeHintForColumn(0)
                    + popup.verticalScrollBar().sizeHint().width()
                    + 24
                )
                self._completer.complete(rect)
        elif popup is not None:
            popup.hide()


@dataclass
class _LayerBindingDraft:
    name: str
    kind: str
    original_text: str = ""
    mode: str = "unchanged"  # unchanged | template | image_port
    template_expr: str = ""
    port_name: str = ""
    fit_mode: str = "fit"  # fit | stretch | none


class LayerMapperDialog(BaseNodeConfigDialog):
    """Configures `layer_templates` and dynamic `wired_image_layers` from a snapshot."""

    def __init__(
        self,
        snapshot: NodeConfigSnapshot,
        context: LayerMapperContext,
        render_thumbnail: Callable[[str], Image.Image | None] | None = None,
        make_port_name: Callable[[str], str] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(snapshot=snapshot, parent=parent)
        self._context = context
        self._columns = list(context.columns)
        self._render_thumbnail_cb = render_thumbnail
        self._make_port_name = make_port_name or _default_port_name

        self._drafts: list[_LayerBindingDraft] = self._build_initial_drafts()
        self._updating_editor: bool = False

        self.setWindowTitle(f"Configure Layer Mapper - {snapshot.name}")
        self.resize(920, 620)
        self._setup_ui()
        self._refresh_table()
        if self._drafts:
            self._table.selectRow(0)

    def _build_initial_drafts(self) -> list[_LayerBindingDraft]:
        raw_templates = self._snapshot.parameters.get("layer_templates", {})
        templates = dict(raw_templates) if isinstance(raw_templates, dict) else {}
        raw_wired = self._snapshot.parameters.get("wired_image_layers", {})
        layer_to_port: dict[str, str] = {}
        if isinstance(raw_wired, dict):
            for p_name, l_name in raw_wired.items():
                layer_to_port[str(l_name)] = str(p_name)

        raw_layer_fits = self._snapshot.parameters.get("layer_fit_modes", {})
        layer_fits: dict[str, str] = (
            dict(raw_layer_fits) if isinstance(raw_layer_fits, dict) else {}
        )
        default_fit = str(self._snapshot.parameters.get("image_fit_mode", "fit"))

        discovered = [
            item
            for item in self._context.layers
            if item.kind in ("type", "pixel", "smartobject")
        ]

        drafts: list[_LayerBindingDraft] = []
        seen: set[str] = set()

        for summary in discovered:
            seen.add(summary.name)
            fit_mode = layer_fits.get(summary.name, default_fit)
            if summary.name in layer_to_port:
                drafts.append(
                    _LayerBindingDraft(
                        name=summary.name,
                        kind=summary.kind,
                        original_text=summary.text,
                        mode="image_port",
                        port_name=layer_to_port[summary.name],
                        fit_mode=fit_mode,
                    )
                )
            elif summary.name in templates and str(templates[summary.name]):
                drafts.append(
                    _LayerBindingDraft(
                        name=summary.name,
                        kind=summary.kind,
                        original_text=summary.text,
                        mode="template",
                        template_expr=str(templates[summary.name]),
                        fit_mode=fit_mode,
                    )
                )
            else:
                drafts.append(
                    _LayerBindingDraft(
                        name=summary.name,
                        kind=summary.kind,
                        original_text=summary.text,
                        mode="unchanged",
                        fit_mode=fit_mode,
                    )
                )

        for l_name, p_name in layer_to_port.items():
            if l_name not in seen:
                seen.add(l_name)
                fit_mode = layer_fits.get(l_name, default_fit)
                drafts.append(
                    _LayerBindingDraft(
                        name=l_name,
                        kind="pixel",
                        mode="image_port",
                        port_name=p_name,
                        fit_mode=fit_mode,
                    )
                )

        for l_name, expr in templates.items():
            if str(l_name) not in seen:
                seen.add(str(l_name))
                fit_mode = layer_fits.get(str(l_name), default_fit)
                drafts.append(
                    _LayerBindingDraft(
                        name=str(l_name),
                        kind="type",
                        mode="template" if expr else "unchanged",
                        template_expr=str(expr),
                        fit_mode=fit_mode,
                    )
                )

        return drafts

    def _setup_ui(self) -> None:  # pylint: disable=too-many-statements
        layout = QtWidgets.QVBoxLayout(self)

        top_bar = QtWidgets.QHBoxLayout()
        top_bar.addWidget(QtWidgets.QLabel("Node Name:"))
        self._name_edit = QtWidgets.QLineEdit(self._snapshot.name)
        top_bar.addWidget(self._name_edit, stretch=1)
        self._enabled_chk = QtWidgets.QCheckBox("Enabled")
        self._enabled_chk.setChecked(self._snapshot.enabled)
        top_bar.addWidget(self._enabled_chk)
        self._preserve_chk = QtWidgets.QCheckBox("Preserve Original Layer Bounds")
        self._preserve_chk.setChecked(
            bool(self._snapshot.parameters.get("preserve_bounds", True))
        )
        top_bar.addWidget(self._preserve_chk)
        layout.addLayout(top_bar)

        tpl_status = (
            f"Connected PSD Template: {self._context.template_name}"
            if self._context.template_name is not None
            else (
                "No PSD Template file configured upstream yet. "
                "You can still add layer bindings manually."
            )
        )
        status_lbl = QtWidgets.QLabel(tpl_status)
        status_lbl.setStyleSheet("color: #90A4AE;")
        layout.addWidget(status_lbl)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)

        left_widget = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)

        self._table = QtWidgets.QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(["Layer", "Kind", "Binding"])
        self._table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self._table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(
            1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self._table.currentCellChanged.connect(self._on_row_selected)
        left_layout.addWidget(self._table)

        add_manual_btn = QtWidgets.QPushButton("Add Layer Name Manually...")
        add_manual_btn.clicked.connect(self._add_manual_layer)
        left_layout.addWidget(add_manual_btn)
        splitter.addWidget(left_widget)

        right_widget = QtWidgets.QGroupBox("Selected Layer Binding")
        right_layout = QtWidgets.QVBoxLayout(right_widget)

        self._thumb_lbl = QtWidgets.QLabel("No preview")
        self._thumb_lbl.setFixedHeight(170)
        self._thumb_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._thumb_lbl.setStyleSheet(
            "background-color: #1E222A; border: 1px solid #37474F; color: #78909C;"
        )
        right_layout.addWidget(self._thumb_lbl)

        self._layer_info_lbl = QtWidgets.QLabel("Select a layer on the left.")
        self._layer_info_lbl.setWordWrap(True)
        right_layout.addWidget(self._layer_info_lbl)

        self._mode_form = QtWidgets.QFormLayout()
        self._mode_combo = QtWidgets.QComboBox()
        self._mode_combo.currentIndexChanged.connect(self._on_editor_modified)
        self._mode_form.addRow("Binding Mode:", self._mode_combo)

        self._fit_combo = QtWidgets.QComboBox()
        self._fit_combo.addItem("Best Fit (Keep Aspect Ratio)", "fit")
        self._fit_combo.addItem("Stretch to Layer Dimensions", "stretch")
        self._fit_combo.addItem("Original Size (Do Not Resize)", "none")
        self._fit_combo.currentIndexChanged.connect(self._on_editor_modified)
        self._mode_form.addRow("Fit Mode:", self._fit_combo)
        right_layout.addLayout(self._mode_form)

        col_bar = QtWidgets.QHBoxLayout()
        col_bar.addWidget(QtWidgets.QLabel("Insert Column:"))
        self._col_combo = QtWidgets.QComboBox()
        self._col_combo.addItems(self._columns or ["(no columns discovered)"])
        col_bar.addWidget(self._col_combo, stretch=1)
        insert_col_btn = QtWidgets.QPushButton("Insert {col}")
        insert_col_btn.setEnabled(bool(self._columns))
        insert_col_btn.clicked.connect(self._insert_selected_column)
        col_bar.addWidget(insert_col_btn)
        right_layout.addLayout(col_bar)

        self._template_edit = TemplateTextEdit(columns=self._columns, parent=self)
        self._template_edit.setPlaceholderText(
            "Type replacement text or {column_name} path template. Type '{' for suggestions."
        )
        self._template_edit.textChanged.connect(self._on_editor_modified)
        right_layout.addWidget(self._template_edit, stretch=1)

        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 4)
        layout.addWidget(splitter, stretch=1)
        layout.addWidget(self.create_standard_buttons())

    def _summary_for_draft(self, draft: _LayerBindingDraft) -> str:
        fit_suffix = ""
        if draft.kind != "type" and draft.mode in ("image_port", "template"):
            fit_labels = {"fit": "Fit", "stretch": "Stretch", "none": "Original"}
            fit_suffix = f" [{fit_labels.get(draft.fit_mode, 'Fit')}]"

        if draft.mode == "image_port":
            port_key = draft.port_name or self._make_port_name(draft.name)
            return f"[Image Port: {port_key}]{fit_suffix}"
        if draft.mode == "template" and draft.template_expr:
            return f"{draft.template_expr.replace(chr(10), ' ')}{fit_suffix}"
        return "(Unchanged)"

    def _refresh_table(self) -> None:
        self._table.setRowCount(len(self._drafts))
        for idx, draft in enumerate(self._drafts):
            self._table.setItem(idx, 0, QtWidgets.QTableWidgetItem(draft.name))
            self._table.setItem(idx, 1, QtWidgets.QTableWidgetItem(draft.kind))
            self._table.setItem(
                idx, 2, QtWidgets.QTableWidgetItem(self._summary_for_draft(draft))
            )

    def _render_layer_thumbnail(self, layer_name: str) -> None:
        if self._render_thumbnail_cb is None:
            self._thumb_lbl.setPixmap(QtGui.QPixmap())
            self._thumb_lbl.setText("No PSD preview available")
            return

        comp = self._render_thumbnail_cb(layer_name)
        if comp is not None:
            pix = pil_to_qpixmap(comp)
            scaled = pix.scaled(
                260,
                156,
                QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            )
            self._thumb_lbl.setText("")
            self._thumb_lbl.setPixmap(scaled)
            return

        self._thumb_lbl.setPixmap(QtGui.QPixmap())
        self._thumb_lbl.setText("Empty or non-compositable layer")

    def _on_row_selected(
        self,
        current_row: int,
        _current_col: int,
        _prev_row: int,
        _prev_col: int,
    ) -> None:
        if current_row < 0 or current_row >= len(self._drafts):
            return
        draft = self._drafts[current_row]
        self._updating_editor = True
        try:
            self._render_layer_thumbnail(draft.name)
            info_text = f"Layer '{draft.name}' ({draft.kind})"
            if draft.kind == "type" and draft.original_text:
                snippet = draft.original_text.replace("\r", " ")[:60]
                info_text += f' | Current text: "{snippet}"'
            self._layer_info_lbl.setText(info_text)

            self._mode_combo.clear()
            self._mode_combo.addItem("Leave Unchanged", "unchanged")
            if draft.kind == "type":
                self._mode_combo.addItem(
                    "Replace Text via {column} Template", "template"
                )
                self._mode_form.setRowVisible(self._fit_combo, False)
            else:
                self._mode_combo.addItem(
                    "Spreadsheet Column / Filepath Template", "template"
                )
                self._mode_combo.addItem(
                    "Expose Image Input Port on Node", "image_port"
                )
                self._mode_form.setRowVisible(self._fit_combo, True)
                fit_idx = self._fit_combo.findData(draft.fit_mode)
                self._fit_combo.setCurrentIndex(max(0, fit_idx))
                self._fit_combo.setEnabled(draft.mode in ("image_port", "template"))

            mode_idx = self._mode_combo.findData(draft.mode)
            self._mode_combo.setCurrentIndex(max(0, mode_idx))
            self._template_edit.setPlainText(draft.template_expr)
            self._template_edit.setEnabled(draft.mode == "template")
        finally:
            self._updating_editor = False

    def _on_editor_modified(self) -> None:
        if self._updating_editor:
            return
        row_idx = self._table.currentRow()
        if row_idx < 0 or row_idx >= len(self._drafts):
            return

        draft = self._drafts[row_idx]
        selected_mode = str(self._mode_combo.currentData() or "unchanged")
        draft.mode = selected_mode
        draft.template_expr = self._template_edit.toPlainText()
        if draft.kind != "type":
            draft.fit_mode = str(self._fit_combo.currentData() or "fit")
            self._fit_combo.setEnabled(selected_mode in ("image_port", "template"))
        if selected_mode == "image_port" and not draft.port_name:
            draft.port_name = self._make_port_name(draft.name)
        self._template_edit.setEnabled(selected_mode == "template")

        item = self._table.item(row_idx, 2)
        if item is not None:
            item.setText(self._summary_for_draft(draft))

    def _insert_selected_column(self) -> None:
        if not self._columns or not self._template_edit.isEnabled():
            return
        col = self._col_combo.currentText().strip()
        if col:
            self._template_edit.insertPlainText(f"{{{col}}}")

    def _add_manual_layer(self) -> None:
        name, ok = QtWidgets.QInputDialog.getText(
            self, "Add Layer Binding", "Exact PSD Layer Name:"
        )
        layer_name = name.strip()
        if not ok or not layer_name:
            return
        kind, ok_kind = QtWidgets.QInputDialog.getItem(
            self,
            "Layer Kind",
            "Select PSD Layer Kind:",
            ["type", "pixel", "smartobject"],
            0,
            False,
        )
        if not ok_kind:
            return
        self._drafts.append(
            _LayerBindingDraft(name=layer_name, kind=str(kind), mode="unchanged")
        )
        self._refresh_table()
        self._table.selectRow(len(self._drafts) - 1)

    @override
    def build_update(self) -> NodeConfigUpdate:
        """Build a `NodeConfigUpdate` containing layer bindings and fit modes."""
        new_name = self._name_edit.text().strip() or self._snapshot.name
        layer_templates: dict[str, str] = {}
        wired_layers: dict[str, str] = {}
        layer_fit_modes: dict[str, str] = {}
        used_ports: set[str] = set()

        for draft in self._drafts:
            if draft.kind != "type" and draft.mode in ("image_port", "template"):
                layer_fit_modes[draft.name] = draft.fit_mode

            if draft.mode == "template" and draft.template_expr:
                layer_templates[draft.name] = draft.template_expr
            elif draft.mode == "image_port":
                base_port = draft.port_name or self._make_port_name(draft.name)
                unique_port = base_port
                suffix = 2
                while unique_port in used_ports:
                    unique_port = f"{base_port}_{suffix}"
                    suffix += 1
                used_ports.add(unique_port)
                wired_layers[unique_port] = draft.name

        updated_params = copy.deepcopy(self._snapshot.parameters)
        updated_params["preserve_bounds"] = self._preserve_chk.isChecked()
        updated_params["layer_templates"] = layer_templates
        updated_params["wired_image_layers"] = wired_layers
        updated_params["layer_fit_modes"] = layer_fit_modes
        return NodeConfigUpdate(
            name=new_name,
            enabled=self._enabled_chk.isChecked(),
            parameters=updated_params,
        )
