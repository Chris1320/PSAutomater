from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image

from psautomater.models.engine import EngineKind

if TYPE_CHECKING:
    from psautomater.services.backends import PSDSession

type RowValue = (
    str
    | int
    | float
    | bool
    | datetime.date
    | datetime.datetime
    | datetime.time
    | Decimal
)


@dataclass
class RowPayload:
    """Data carried on a PortType.ROW wire for a single spreadsheet row."""

    values: dict[str, RowValue]
    row_index: int = 0
    base_dir: Path | None = None
    columns: list[str] = field(default_factory=list)

    def template_values(self) -> dict[str, RowValue]:
        """Return row values augmented with `row_index` and `row_number` defaults."""
        merged = dict(self.values)
        _ = merged.setdefault("row_index", self.row_index)
        _ = merged.setdefault("row_number", self.row_index + 1)
        return merged


@dataclass
class ImagePayload:
    """Data carried on a PortType.IMAGE wire."""

    image: Image.Image
    source_name: str = "image"
    metadata: dict[str, str | int | float | bool] = field(default_factory=dict)
    row: RowPayload | None = None


@dataclass
class PSDSessionPayload:
    """Data carried on a PortType.PSD_SESSION wire."""

    engine: EngineKind
    session: PSDSession
    template_path: Path
    row: RowPayload | None = None
