from pathlib import Path

from loguru import logger
from polars import DataFrame, read_excel


class SpreadsheetReader:
    """Read sheets from an `.xlsx` workbook into Polars DataFrames."""

    def __init__(self, file_path: str | Path) -> None:
        """
        Args:
            file_path: Path to the spreadsheet file to read.
        """

        self.file_path = Path(file_path)
        logger.debug(
            "Initializing SpreadsheetReader with file path: {0}", self.file_path
        )

    def get_data(self) -> dict[str, DataFrame]:
        """Return a mapping of sheet names to Polars DataFrames.

        Returns:
            A dictionary where keys are sheet names and values are Polars DataFrames.
        """

        if not self.file_path.is_file():
            raise FileNotFoundError(f"Spreadsheet file not found: {self.file_path}")

        logger.info("Fetching sheet information from: {0}", self.file_path)
        sheets: dict[str, DataFrame] = read_excel(self.file_path, sheet_id=0)
        logger.debug("Retrieved sheets: {0}", ", ".join(sheets.keys()))
        return sheets
