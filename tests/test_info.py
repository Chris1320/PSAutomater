from __future__ import annotations

from pathlib import Path
from tomllib import load

from psautomater.exceptions import (
    NodeVersionMismatchError,
    PipelineValidationError,
    TemplateRenderError,
    UnsupportedEngineError,
)
from psautomater.services.info import (
    DATA_DIR,
    ICONS_DIR,
    LOGFILE_FORMAT,
    LOGFILE_PATH,
    LOGGING_DEBUG_MODE,
    LOGGING_RELEASE_MODE,
    MODELS_DIR,
    NAME,
    PACKAGE_ROOT,
    RESOURCES_DIR,
    TITLE,
    VERSION,
    VERSION_STR,
    WINDOW_SIZE,
    YUNET_MODEL_PATH,
)


def test_project_metadata_matches_pyproject() -> None:
    """Verify `psautomater.services.info` metadata matches `pyproject.toml`."""
    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with pyproject_path.open("rb") as file_handle:
        pyproject = load(file_handle)

    project = pyproject["project"]
    expected_version = tuple(int(part) for part in project["version"].split("."))

    assert NAME.casefold() == project["name"].casefold()
    assert VERSION == expected_version
    assert VERSION_STR == project["version"]
    assert TITLE == f"{NAME} v{project['version']}"


def test_info_paths_and_logging_constants() -> None:
    """Verify path layout, window size bounds, and logging defaults."""
    assert PACKAGE_ROOT.is_dir()
    assert DATA_DIR == PACKAGE_ROOT / "data"
    assert RESOURCES_DIR == DATA_DIR / "resources"
    assert ICONS_DIR == RESOURCES_DIR / "icons"
    assert MODELS_DIR == RESOURCES_DIR / "models"
    assert YUNET_MODEL_PATH == MODELS_DIR / "face_detection_yunet_2026may.onnx"
    assert WINDOW_SIZE["min"] == (1280, 720)
    assert WINDOW_SIZE["default"] == (1520, 900)
    assert LOGFILE_PATH.parent == DATA_DIR / "logs"
    assert LOGFILE_PATH.suffix == ".txt"
    assert "{message}" in LOGFILE_FORMAT
    assert LOGGING_DEBUG_MODE == "DEBUG"
    assert LOGGING_RELEASE_MODE == "INFO"


def test_exception_hierarchy() -> None:
    """Verify custom exceptions inherit from the expected standard exceptions."""
    assert issubclass(PipelineValidationError, ValueError)
    assert issubclass(NodeVersionMismatchError, PipelineValidationError)
    assert issubclass(UnsupportedEngineError, PipelineValidationError)
    assert issubclass(TemplateRenderError, ValueError)
