from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, override

from polars import DataFrame

from psautomater.models.execution import ExecutionContext
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import RowPayload
from psautomater.services.data_reader.spreadsheet import SpreadsheetReader
from psautomater.services.node.input.row.base import BaseRowInputNode


class SpreadsheetNode(BaseRowInputNode):
    """Loads rows from an Excel `.xlsx` sheet and feeds `RowPayload` wires."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.input.spreadsheet"
    NODE_NAME: ClassVar[str] = "Spreadsheet"
    ICON_NAME: ClassVar[str] = "xlsx"
    DESCRIPTION: ClassVar[str] = "Load tabular batch rows from an Excel spreadsheet."

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._cached_key: tuple[str, int] | None = None
        self._cached_sheets: dict[str, DataFrame] = {}

    @override
    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="file_path",
                label="Spreadsheet File",
                kind=NodeParamKind.FILE_OPEN,
                default="",
                file_filter="Spreadsheet Files (*.xlsx)",
                is_path=True,
            ),
            NodeParameterSpec(
                name="target_sheet",
                label="Target Sheet",
                kind=NodeParamKind.STRING,
                default="",
            ),
            NodeParameterSpec(
                name="preview_row",
                label="Preview Row Index",
                kind=NodeParamKind.INT,
                default=0,
                min_value=0,
                max_value=1_000_000,
                description="Zero-based row index used when previewing downstream nodes.",
            ),
        ]

    def load_sheets(self) -> dict[str, DataFrame]:
        """Read and cache all sheets from the configured `.xlsx` file."""

        raw_path = str(self.get_parameter("file_path", "")).strip()
        if not raw_path:
            raise ValueError("Spreadsheet file path is not configured.")

        resolved = Path(raw_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Spreadsheet file not found: {resolved}")

        mtime = resolved.stat().st_mtime_ns
        cache_key = (str(resolved), mtime)
        if self._cached_key != cache_key:
            self._cached_sheets = SpreadsheetReader(resolved).get_data()
            self._cached_key = cache_key

        return self._cached_sheets

    @override
    def get_columns(self) -> list[str]:
        """Return column names for the selected sheet, or empty list if unavailable."""

        try:
            sheets = self.load_sheets()
            sheet_name = str(self.get_parameter("target_sheet", "")).strip()
            if not sheet_name and sheets:
                sheet_name = next(iter(sheets))

            if sheet_name in sheets:
                return list(sheets[sheet_name].columns)

        except Exception:  # pylint: disable=broad-exception-caught
            return []

        return []

    @override
    def load_rows(self, context: ExecutionContext) -> list[RowPayload]:
        """Convert the selected sheet into a list of `RowPayload` items."""

        sheets = self.load_sheets()
        if not sheets:
            raise ValueError("Spreadsheet contains no sheets.")

        sheet_name = str(self.get_parameter("target_sheet", "")).strip()
        if not sheet_name:
            sheet_name = next(iter(sheets))

        if sheet_name not in sheets:
            raise ValueError(
                f"Target sheet '{sheet_name}' not found. Available: {', '.join(sheets)}"
            )

        df = sheets[sheet_name]
        columns = list(df.columns)
        base_dir = Path(str(self.get_parameter("file_path"))).resolve().parent
        rows = [
            RowPayload(
                values={str(k): ("" if v is None else v) for k, v in row_dict.items()},
                row_index=idx,
                base_dir=base_dir,
                columns=columns,
            )
            for idx, row_dict in enumerate(df.iter_rows(named=True))
        ]
        self.report(
            context,
            f"Loaded {len(rows)} row(s) from sheet '{sheet_name}'.",
        )
        return rows

    @override
    def teardown(self) -> None:
        self._cached_key = None
        self._cached_sheets = {}
