from pathlib import Path
from typing import Final

from loguru import logger
from PySide6 import QtCore, QtGui
from PySide6.QtSvg import QSvgRenderer

from psautomater.services import info


class ImageManager:
    """Lazy-loads and caches QPixmap and QIcon resources from the `icons/` directory."""

    SUPPORTED_EXTENSIONS: tuple[str, ...] = (".png", ".svg")

    def __init__(self, icons_dir: Path | None = None) -> None:
        """

        :param icons_dir: The directory to load icons from.
        """

        self._icons_dir: Final[Path] = icons_dir or info.ICONS_DIR
        self._paths: dict[str, Path] = {}
        self._pixmaps: dict[str, QtGui.QPixmap] = {}
        self._discover_icons()

    def __contains__(self, image_name: str) -> bool:
        """Return True if image_name is a registered resource."""

        return image_name in self._paths

    def __getitem__(self, image_name: str) -> QtGui.QPixmap:
        """Return the cached QPixmap for `image_name`, loading on first access."""

        if image_name not in self._paths:
            raise ValueError(f"Unknown resource name: {image_name}")

        if image_name not in self._pixmaps:
            logger.debug("Lazy-loading icon resource '{0}'.", image_name)
            self._pixmaps[image_name] = self._load_pixmap(self._paths[image_name])

        return self._pixmaps[image_name]

    @staticmethod
    def _load_pixmap(path: Path, size: int = 64) -> QtGui.QPixmap:
        """Render an image file into a QPixmap.

        Arguments:
            path: The path to the image file.
            size: The size of the resulting QPixmap (width and height in pixels).

        Returns:
            A QPixmap object containing the rendered image.
        """

        if path.suffix.lower() == ".svg":
            renderer = QSvgRenderer(str(path))
            if renderer.isValid():
                image = QtGui.QImage(
                    size, size, QtGui.QImage.Format.Format_ARGB32_Premultiplied
                )
                image.fill(QtCore.Qt.GlobalColor.transparent)
                painter = QtGui.QPainter(image)
                renderer.render(painter)
                _ = painter.end()
                return QtGui.QPixmap.fromImage(image)

        return QtGui.QPixmap(str(path))

    def _discover_icons(self) -> None:
        """Register all supported icon files in the `icons/` directory."""

        if not self._icons_dir.exists():
            logger.warning("Icons directory does not exist: {0}", self._icons_dir)
            return

        # Sort so that PNGs are loaded before SVGs, and then by name.
        for entry in sorted(
            self._icons_dir.iterdir(),
            key=lambda p: (p.suffix.lower() != ".png", p.name),
        ):
            if (
                entry.is_file() and entry.suffix.lower() in self.SUPPORTED_EXTENSIONS
            ) and entry.stem not in self._paths:
                logger.debug(
                    "Registering icon resource '{0}' from {1}.", entry.stem, entry
                )
                self.add_image(entry.stem, entry)

    def icon(self, image_name: str) -> QtGui.QIcon:
        """Return a QIcon for `image_name`."""

        logger.debug("Creating QIcon for resource '{0}'.", image_name)
        return QtGui.QIcon(self[image_name])

    def path(self, image_name: str) -> Path:
        """Return the filesystem Path for `image_name`."""

        logger.debug("Retrieving path for resource '{0}'.", image_name)
        if image_name not in self._paths:
            raise ValueError(f"Unknown resource name: {image_name}")

        return self._paths[image_name]

    def add_image(
        self,
        image_name: str,
        image_path: str | Path,
        overwrite: bool = False,
        load: bool = False,
    ) -> None:
        """Register an image asset by stem name.

        Arguments:
            image_name: The stem name of the image.
            image_path: The path to the image file.
            overwrite: If True, overwrite an existing image with the same name.
            load: If True, load the image into memory immediately.
        """

        if image_name in self._paths and not overwrite:
            raise ValueError(f"{image_name} already exists in the image manager.")

        resolved = Path(image_path)
        self._paths[image_name] = resolved
        if load:
            logger.debug("Loading image resource '{0}' into memory.", image_name)
            self._pixmaps[image_name] = self._load_pixmap(resolved)
        else:
            logger.debug("Registered image resource '{0}' without loading.", image_name)
            _ = self._pixmaps.pop(image_name, None)
