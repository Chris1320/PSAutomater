from dataclasses import dataclass, field
from pathlib import Path

from psautomater.models.engine import EngineKind
from psautomater.models.error import NodeErrorPolicy


@dataclass
class GenerationConfig:
    """Configuration for running a pipeline generation batch."""

    pipeline_path: Path | None = None
    editing_strategy: EngineKind = EngineKind.PSDTOOLS
    error_policy: NodeErrorPolicy = NodeErrorPolicy.SKIP_ROW
    metadata: dict[str, str] = field(default_factory=dict)
