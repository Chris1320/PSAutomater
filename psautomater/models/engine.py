from enum import StrEnum


class EngineKind(StrEnum):
    """Supported PSD document manipulation engines."""

    PSDTOOLS = "PSDTools"
    COM = "COM"
