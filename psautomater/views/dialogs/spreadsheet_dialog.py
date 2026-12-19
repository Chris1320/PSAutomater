from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import override

from loguru import logger
from polars import DataFrame
from PySide6 import QtWidgets

from psautomater.models.ui import NodeConfigSnapshot, NodeConfigUpdate
from psautomater.views.dialogs.base_dialog import BaseNodeConfigDialog
from psautomater.views.dialogs.sheet_selection_dialog import SheetSelectionDialog


class SpreadsheetConfigDialog(BaseNodeConfigDialog):
    """Configures `.xlsx` file path, target sheet, and preview row from a snapshot."""

    def __init__(
        self,
        snapshot: NodeConfigSnapshot,
        load_sheets: Callable[[Path], dict[str, DataFrame]],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(snapshot=snapshot, parent=parent)
        self._load_sheets = load_sheets
        self._sheets: dict[str, DataFrame] = {}

        self.setWindowTitle(f"Configure Spreadsheet - {snapshot.name}")
        self.setMinimumWidth(560)

        layout = QtWidgets.QVBoxLayout(self)

        meta_group = QtWidgets.QGroupBox("Node Identity")
        meta_form = QtWidgets.QFormLayout(meta_group)
        self._name_edit = QtWidgets.QLineEdit(snapshot.name)
        self._enabled_chk = QtWidgets.QCheckBox("Node is enabled during execution")
        self._enabled_chk.setChecked(snapshot.enabled)
        meta_form.addRow("Display Name:", self._name_edit)
        meta_form.addRow("Status:", self._enabled_chk)
        layout.addWidget(meta_group)

        src_group = QtWidgets.QGroupBox("Workbook Configuration")
        src_form = QtWidgets.QFormLayout(src_group)

        file_row = QtWidgets.QHBoxLayout()
        self._path_edit = QtWidgets.QLineEdit(
            str(snapshot.parameters.get("file_path", ""))
        )
        browse_btn = QtWidgets.QPushButton("Browse...")
        _ = browse_btn.clicked.connect(self._browse_workbook)
        file_row.addWidget(self._path_edit, stretch=1)
        file_row.addWidget(browse_btn)
        src_form.addRow("Spreadsheet (.xlsx):", file_row)

        sheet_row = QtWidgets.QHBoxLayout()
        self._sheet_combo = QtWidgets.QComboBox()
        self._sheet_combo.setEditable(True)
        _ = self._sheet_combo.currentTextChanged.connect(self._update_sheet_summary)
        preview_btn = QtWidgets.QPushButton("Inspect Sheets...")
        _ = preview_btn.clicked.connect(self._open_sheet_inspector)
        sheet_row.addWidget(self._sheet_combo, stretch=1)
        sheet_row.addWidget(preview_btn)
        src_form.addRow("Target Sheet:", sheet_row)

        self._preview_spin = QtWidgets.QSpinBox()
        self._preview_spin.setMinimum(0)
        self._preview_spin.setMaximum(1_000_000)
        self._preview_spin.setValue(int(snapshot.parameters.get("preview_row", 0)))
        src_form.addRow("Preview Row (0-based):", self._preview_spin)

        self._summary_lbl = QtWidgets.QLabel("No workbook loaded.")
        self._summary_lbl.setWordWrap(True)
        self._summary_lbl.setStyleSheet("color: #90A4AE;")
        src_form.addRow("Columns:", self._summary_lbl)

        layout.addWidget(src_group)
        layout.addWidget(self.create_standard_buttons())

        initial_sheet = str(snapshot.parameters.get("target_sheet", ""))
        if self._path_edit.text().strip():
            _ = self._load_workbook_metadata(
                self._path_edit.text().strip(), initial_sheet
            )
        elif initial_sheet:
            self._sheet_combo.setEditText(initial_sheet)

    def _load_workbook_metadata(self, raw_path: str, preferred_sheet: str = "") -> bool:
        resolved = Path(raw_path)
        if not resolved.is_file():
            self._sheets = {}
            self._summary_lbl.setText(f"File not found: {resolved}")
            return False

        try:
            self._sheets = self._load_sheets(resolved)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error("Failed reading spreadsheet '{0}': {1}", resolved, exc)
            self._sheets = {}
            self._summary_lbl.setText(f"Failed reading workbook: {exc}")
            return False

        self._sheet_combo.blockSignals(True)
        self._sheet_combo.clear()
        self._sheet_combo.addItems(list(self._sheets.keys()))
        if preferred_sheet and preferred_sheet in self._sheets:
            self._sheet_combo.setCurrentText(preferred_sheet)
        elif self._sheets:
            self._sheet_combo.setCurrentIndex(0)
        self._sheet_combo.blockSignals(False)
        self._update_sheet_summary(self._sheet_combo.currentText())
        return True

    def _browse_workbook(self) -> None:
        chosen, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Spreadsheet File",
            self._path_edit.text(),
            "Spreadsheet Files (*.xlsx)",
        )
        if not chosen:
            return
        self._path_edit.setText(chosen)
        if self._load_workbook_metadata(chosen) and len(self._sheets) > 1:
            self._open_sheet_inspector()

    def _open_sheet_inspector(self) -> None:
        raw_path = self._path_edit.text().strip()
        if raw_path and not self._sheets:
            self._load_workbook_metadata(raw_path, self._sheet_combo.currentText())
        if not self._sheets:
            QtWidgets.QMessageBox.information(
                self,
                "No Workbook Loaded",
                "Select a valid .xlsx spreadsheet file first.",
            )
            return

        inspector = SheetSelectionDialog(self._sheets, self)
        if inspector.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            chosen_sheet = inspector.get_selected_sheet()
            if chosen_sheet:
                self._sheet_combo.setCurrentText(chosen_sheet)

    def _update_sheet_summary(self, sheet_name: str) -> None:
        df = self._sheets.get(sheet_name)
        if df is None:
            self._summary_lbl.setText("Select an existing sheet to view columns.")
            return
        max_idx = max(0, df.height - 1)
        self._preview_spin.setMaximum(max_idx)
        cols = ", ".join(df.columns) if df.columns else "(none)"
        self._summary_lbl.setText(f"{df.height} row(s) | {cols}")

    @override
    def build_update(self) -> NodeConfigUpdate:
        """Build a `NodeConfigUpdate` from the current spreadsheet inputs."""
        new_name = self._name_edit.text().strip() or self._snapshot.name
        updated_params = copy.deepcopy(self._snapshot.parameters)
        updated_params["file_path"] = self._path_edit.text().strip()
        updated_params["target_sheet"] = self._sheet_combo.currentText().strip()
        updated_params["preview_row"] = self._preview_spin.value()
        return NodeConfigUpdate(
            name=new_name,
            enabled=self._enabled_chk.isChecked(),
            parameters=updated_params,
        )
