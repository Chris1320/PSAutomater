from __future__ import annotations

from loguru import logger
from polars import DataFrame
from PySide6 import QtCore, QtWidgets


class SheetSelectionDialog(QtWidgets.QDialog):
    """Dialog to select a sheet from a spreadsheet and preview its contents."""

    def __init__(
        self,
        sheets: dict[str, DataFrame],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.sheets = sheets
        self.selected_sheet: str | None = None

        self.setWindowTitle("Select Sheet")
        self.resize(800, 600)

        self.setup_ui()
        self.populate_sheets()

    def setup_ui(self) -> None:
        """Set up the user interface of the dialog."""
        main_layout = QtWidgets.QVBoxLayout(self)
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)

        self.sheet_list = QtWidgets.QListWidget()
        self.sheet_list.currentItemChanged.connect(self.on_sheet_selected)
        splitter.addWidget(self.sheet_list)

        self.preview_table = QtWidgets.QTableWidget()
        self.preview_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        splitter.addWidget(self.preview_table)

        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 4)
        main_layout.addWidget(splitter)

        button_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        main_layout.addWidget(button_box)

    def populate_sheets(self) -> None:
        """Populate the list widget with the sheet names."""
        for sheet_name in self.sheets:
            self.sheet_list.addItem(sheet_name)

        if self.sheet_list.count() > 0:
            self.sheet_list.setCurrentRow(0)

    def on_sheet_selected(
        self,
        current: QtWidgets.QListWidgetItem | None,
        previous: QtWidgets.QListWidgetItem | None,  # pylint: disable=unused-argument
    ) -> None:
        """Update the preview table when a new sheet is selected."""
        if not current:
            return

        sheet_name = current.text()
        self.selected_sheet = sheet_name
        df: DataFrame = self.sheets[sheet_name]
        self.update_preview(df)

    def update_preview(self, df: DataFrame, max_rows: int = 100) -> None:
        """Update the preview table with the contents of the selected sheet."""
        preview_df = df.head(max_rows)
        columns = preview_df.columns
        rows = preview_df.iter_rows()

        self.preview_table.clear()
        self.preview_table.setRowCount(preview_df.height)
        self.preview_table.setColumnCount(len(columns))
        self.preview_table.setHorizontalHeaderLabels(columns)

        for row_idx, row_data in enumerate(rows):
            for col_idx, value in enumerate(row_data):
                item = QtWidgets.QTableWidgetItem(str(value))
                self.preview_table.setItem(row_idx, col_idx, item)

    def get_selected_sheet(self) -> str | None:
        """Return the name of the selected sheet, or None if no sheet is selected."""
        return self.selected_sheet

    def accept(self) -> None:
        """Log the selection before accepting and closing the dialog."""
        if self.selected_sheet:
            logger.info("User confirmed sheet selection: {0}", self.selected_sheet)
            logger.debug(
                "Total rows in selected sheet: {0}",
                self.sheets[self.selected_sheet].height,
            )
        else:
            logger.warning("User accepted the dialog but no sheet is selected.")

        super().accept()
