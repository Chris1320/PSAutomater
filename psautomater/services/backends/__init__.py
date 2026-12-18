import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Protocol

from PIL import Image

from psautomater.models.engine import EngineKind, ImageFitMode, OutputFileFormat
from psautomater.models.psd import PSDLayerSummary


def is_engine_available(engine: EngineKind) -> bool:
    """Return True if `engine` can run on the current OS."""

    if engine == EngineKind.COM:
        return sys.platform == "win32"

    return True


def fit_image_to_bounds(
    image: Image.Image,
    target_width: int,
    target_height: int,
    fit_mode: ImageFitMode = ImageFitMode.FIT,
) -> Image.Image:
    """Scale and position an image into target bounding dimensions.

    Args:
        image: PIL Image to be resized and positioned.
        target_width: Target bounding width in pixels.
        target_height: Target bounding height in pixels.
        fit_mode: How to scale and position the image within the target bounds.
    """

    if fit_mode == ImageFitMode.NONE or target_width <= 0 or target_height <= 0:
        return image

    img_w, img_h = image.size
    if img_w <= 0 or img_h <= 0:
        return image

    if fit_mode == ImageFitMode.STRETCH:
        if img_w == target_width and img_h == target_height:
            return image
        return image.resize((target_width, target_height), Image.Resampling.LANCZOS)

    if img_w == target_width and img_h == target_height and image.mode == "RGBA":
        return image

    scale = min(target_width / img_w, target_height / img_h)
    new_w = max(1, int(round(img_w * scale)))
    new_h = max(1, int(round(img_h * scale)))

    resized = image.resize((new_w, new_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (target_width, target_height), (0, 0, 0, 0))
    offset_x = (target_width - new_w) // 2
    offset_y = (target_height - new_h) // 2
    canvas.paste(resized, (offset_x, offset_y))
    return canvas


class PSDSession(ABC):
    """Interface for a single PSD document session, including layer manipulation and export."""

    @property
    @abstractmethod
    def template_path(self) -> Path:
        """Return the source PSD template path."""

    @abstractmethod
    def get_layers(self) -> list[PSDLayerSummary]:
        """Return flattened metadata for all layers in the document."""

    @abstractmethod
    def replace_text(self, layer_name: str, new_text: str) -> None:
        """Replace text content on a type layer named `layer_name`."""

    @abstractmethod
    def replace_image(
        self,
        layer_name: str,
        image: Image.Image | Path,
        preserve_bounds: bool = True,
        fit_mode: ImageFitMode = ImageFitMode.FIT,
    ) -> None:
        """Replace pixel or smart-object layer `layer_name` with `image`."""

    @abstractmethod
    def set_visibility_and_opacity(
        self,
        layer_name: str,
        visible: bool | None = None,
        opacity_percent: float | None = None,
    ) -> None:
        """Update visibility and/or opacity percentage (0-100) on `layer_name`."""

    @abstractmethod
    def render_preview(self) -> Image.Image:
        """Composite the current document state into an RGBA PIL image."""

    @abstractmethod
    def save_as(
        self,
        output_path: Path,
        extension: OutputFileFormat,
        dpi: int = 300,
        quality: int = 95,
    ) -> Path:
        """Export the current document state to a supported output file format."""

    @abstractmethod
    def clone(self) -> PSDSession:
        """Return an independent in-memory copy of this session for preview caching."""

    @abstractmethod
    def reset(self) -> None:
        """Restore the document back to its clean template state for the next row."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying document handles or temporary files."""


class PSDInspector(Protocol):
    """Read-only PSD document inspector for layer discovery and thumbnails."""

    def get_layers(self) -> list[PSDLayerSummary]:
        """Return flattened metadata for all layers in the document."""

    def render_layer_thumbnail(self, layer_name: str) -> Image.Image | None:
        """Composite a thumbnail image for `layer_name`, or None if unavailable.

        Args:
            layer_name: The name of the layer to render a thumbnail for.

        Returns:
            A PIL Image of the thumbnail, or None if the layer is not found or cannot be rendered.
        """


def open_psd_session(
    engine: EngineKind,
    file_path: str | Path,
    *,
    is_preview: bool = False,
) -> tuple[PSDSession, EngineKind]:
    """Open a PSD session for `engine`, always using PSDTools during previews.

    Args:
        engine: The PSD engine to use for this session.
        file_path: Path to the PSD template file.
        is_preview: If True, always use PSDTools for faster previews.

    Returns:
        A tuple of the opened PSD session and the engine kind used.
    """

    if is_preview or engine == EngineKind.PSDTOOLS:
        from psautomater.services.backends.engines.psdtools import (  # pylint: disable=import-outside-toplevel
            PSDToolsSession,
        )

        return PSDToolsSession(file_path), EngineKind.PSDTOOLS

    if engine == EngineKind.COM:
        from psautomater.services.backends.engines.photoshop_com import (  # pylint: disable=import-outside-toplevel
            PhotoshopCOMSession,
        )

        return PhotoshopCOMSession(file_path), EngineKind.COM

    raise ValueError(f"Unsupported PSD engine: {engine}")


def inspect_psd_layers(psd_path: str | Path) -> list[PSDLayerSummary]:
    """Read layer summaries quickly from disk without starting Photoshop COM.

    Args:
        psd_path: Path to the PSD template file.

    Returns:
        A list of `PSDLayerSummary` objects representing the layers in the PSD file.
    """

    from psautomater.services.backends.engines.psdtools import (  # pylint: disable=import-outside-toplevel
        inspect_psd_layers as psdtools_inspect_psd_layers,
    )

    return psdtools_inspect_psd_layers(psd_path)


def open_psd_inspector(psd_path: str | Path) -> PSDInspector:
    """Open a read-only PSD inspector backed by `psd-tools`.

    Args:
        psd_path: Path to the PSD template file.

    Returns:
        A `PSDInspector` instance for inspecting the PSD file.
    """

    from psautomater.services.backends.engines.psdtools import (  # pylint: disable=import-outside-toplevel
        PSDToolsInspector,
    )

    return PSDToolsInspector(psd_path)
