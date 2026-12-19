from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from psautomater.models.engine import EngineKind


@dataclass
class ExecutionContext:
    """Per-generation execution context passed to every node."""

    engine: EngineKind
    row_index: int = 0
    total_rows: int = 1
    is_preview: bool = False
    pipeline_dir: Path | None = None
    report_callback: Callable[[str, str], None] | None = None
    flags: dict[str, bool] = field(default_factory=dict)
