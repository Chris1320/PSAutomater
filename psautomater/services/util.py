from collections.abc import Mapping
from typing import Any

from loguru import logger

from psautomater.models.payload import ImagePayload, PSDSessionPayload, RowPayload


def parse_version_str(version_text: str) -> tuple[int, int, int]:
    """Parse an 'x.y.z' string into a 3-integer version tuple."""

    logger.debug(f"Parsing version string: {version_text}")
    parts = [part.strip() for part in str(version_text).split(".")]
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError(f"Invalid version string '{version_text}'. Expected 'x.y.z'.")

    logger.debug(f"Parsed version tuple: {parts}")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


def format_version_tuple(version: tuple[int, int, int]) -> str:
    """Format a 3-integer version tuple into 'x.y.z'."""

    logger.debug(f"Formatting version tuple: {version}")
    return f"{version[0]}.{version[1]}.{version[2]}"


def resolve_row_payload(inputs: Mapping[str, Any]) -> RowPayload | None:
    """Extract `RowPayload` from a direct `row` wire or upstream `Image` / `PSD` payloads."""

    direct = inputs.get("row")
    if isinstance(direct, RowPayload):
        return direct

    for value in inputs.values():
        if isinstance(value, RowPayload):
            return value

    for value in inputs.values():
        if isinstance(value, ImagePayload) and value.row is not None:
            return value.row

    for value in inputs.values():
        if isinstance(value, PSDSessionPayload) and value.row is not None:
            return value.row

    return None
