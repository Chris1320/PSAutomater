from collections.abc import Mapping
from pathlib import Path
from typing import Any

from loguru import logger

from psautomater.models.engine import ImageFitMode
from psautomater.models.execution import ExecutionContext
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


def resolve_row_file_path(
    raw_value: str,
    row_payload: RowPayload | None,
    context: ExecutionContext,
) -> Path:
    """Resolve a relative or absolute filepath from a row value against row/pipeline dirs.

    Args:
        raw_value: The raw file path string to resolve.
        row_payload: The `RowPayload` containing the base directory for relative paths.
        context: The execution context containing the pipeline directory for relative paths.
    """

    candidate = Path(raw_value)
    if not candidate.is_absolute():
        if (
            row_payload is not None
            and row_payload.base_dir is not None
            and (row_payload.base_dir / candidate).is_file()
        ):
            return (row_payload.base_dir / candidate).resolve()

        if (
            context.pipeline_dir is not None
            and (context.pipeline_dir / candidate).is_file()
        ):
            return (context.pipeline_dir / candidate).resolve()

        if row_payload is not None and row_payload.base_dir is not None:
            return (row_payload.base_dir / candidate).resolve()

    return candidate.resolve()


def parse_fit_mode(
    raw_value: str, default: ImageFitMode = ImageFitMode.FIT
) -> ImageFitMode:
    """Parse an image fit mode string into an `ImageFitMode` enum value.

    Args:
        raw_value: The raw string value to parse.
        default: The default `ImageFitMode` to return if parsing fails.
    """

    normalized = str(raw_value).strip().lower()
    try:
        return ImageFitMode(normalized)

    except ValueError:
        return default
