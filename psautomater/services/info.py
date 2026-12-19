from pathlib import Path
from time import strftime
from typing import Final

NAME: Final[str] = "PSAutomater"
VERSION: Final[tuple[int, int, int]] = (0, 3, 1)
VERSION_STR: Final[str] = ".".join(map(str, VERSION))
TITLE: Final[str] = f"{NAME} v{VERSION_STR}"

PACKAGE_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DATA_DIR: Final[Path] = PACKAGE_ROOT / "data"
RESOURCES_DIR: Final[Path] = DATA_DIR / "resources"
ICONS_DIR: Final[Path] = RESOURCES_DIR / "icons"
MODELS_DIR: Final[Path] = RESOURCES_DIR / "models"
YUNET_MODEL_PATH: Final[Path] = MODELS_DIR / "face_detection_yunet_2026may.onnx"

WINDOW_SIZE: dict[str, tuple[int, int]] = {
    "min": (1280, 720),
    "default": (1520, 900),
}

LOGFILE_PATH = DATA_DIR / "logs" / f"log_{strftime('%Y-%m-%d')}.txt"
LOGFILE_FORMAT = "{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}"
LOGGING_DEBUG_MODE = "DEBUG"
LOGGING_RELEASE_MODE = "INFO"
