from abc import ABC, abstractmethod
from pathlib import Path

from PIL import Image

from psautomater.models.engine import ImageFitMode, OutputFileFormat
from psautomater.models.psd import PSDLayerSummary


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
    def reset(self) -> None:
        """Restore the document back to its clean template state for the next row."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying document handles or temporary files."""
