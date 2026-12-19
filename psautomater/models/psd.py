from dataclasses import dataclass


@dataclass(frozen=True)
class PSDLayerSummary:
    """Engine-independent metadata describing a layer inside a PSD template."""

    name: str
    kind: str
    visible: bool
    opacity_percent: float
    text: str = ""
    bbox: tuple[int, int, int, int] = (0, 0, 0, 0)
