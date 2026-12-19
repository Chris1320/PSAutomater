from enum import StrEnum


class EngineKind(StrEnum):
    """Supported PSD document manipulation engines."""

    PSDTOOLS = "PSDTools"
    COM = "COM"


class ImageFitMode(StrEnum):
    """Supported image fit modes for resizing and positioning."""

    FIT = "fit"  # Scale proportionally to fit within target bounds, centered on a transparent canvas.
    STRETCH = "stretch"  # Scale non-proportionally to match target bounds exactly.
    NONE = "none"  # Return original image unchanged.


class OutputFileFormat(StrEnum):
    """Supported output file formats for saving."""

    PSD = "psd"
    JPG = "jpg"
    PNG = "png"
    BMP = "bmp"
    WEBP = "webp"
    TIFF = "tiff"
