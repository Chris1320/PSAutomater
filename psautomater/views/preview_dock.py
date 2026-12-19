from __future__ import annotations

from PIL import Image
from PySide6 import QtCore, QtGui, QtWidgets

from psautomater.services.resources import ImageManager
from psautomater.views._qt_utils import pil_to_qpixmap


class _ScaledPixmapCanvas(QtWidgets.QLabel):
    """Aspect-preserving preview canvas that smoothly rescales on widget resize."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._source_pixmap: QtGui.QPixmap | None = None
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(260, 220)
        self.setStyleSheet(
            "background-color: #181C22; border: 1px solid #37474F; color: #90A4AE;"
        )
        self.setText("Select a node to preview its output.")

    def set_source_pixmap(
        self, pixmap: QtGui.QPixmap | None, fallback_text: str = ""
    ) -> None:
        """Display `pixmap` scaled to fit, or `fallback_text` if `None`."""
        self._source_pixmap = pixmap
        if pixmap is None or pixmap.isNull():
            self.setPixmap(QtGui.QPixmap())
            self.setText(fallback_text or "No visual output available.")
            return
        self.setText("")
        self._rescale()

    def _rescale(self) -> None:
        if self._source_pixmap is None or self._source_pixmap.isNull():
            return
        avail = self.size() - QtCore.QSize(12, 12)
        if avail.width() <= 4 or avail.height() <= 4:
            return
        scaled = self._source_pixmap.scaled(
            avail,
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )
        self.setPixmap(scaled)

    def resizeEvent(  # pylint: disable=invalid-name
        self, event: QtGui.QResizeEvent
    ) -> None:
        """Rescale the cached preview pixmap whenever the dock canvas resizes."""
        super().resizeEvent(event)
        self._rescale()


class PreviewDockWidget(QtWidgets.QDockWidget):
    """Pure Live Preview dock displaying images and messages supplied by `PreviewController`."""

    refresh_requested = QtCore.Signal()
    auto_toggled = QtCore.Signal(bool)

    def __init__(
        self,
        resources: ImageManager,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__("Live Preview", parent)
        self.setObjectName("PreviewDockWidget")

        container = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)

        header = QtWidgets.QHBoxLayout()
        self._title_lbl = QtWidgets.QLabel("No node selected")
        self._title_lbl.setStyleSheet("font-weight: bold;")
        header.addWidget(self._title_lbl, stretch=1)

        self._auto_chk = QtWidgets.QCheckBox("Auto")
        self._auto_chk.setChecked(True)
        self._auto_chk.setToolTip(
            "Automatically refresh preview when parameters change."
        )
        self._auto_chk.toggled.connect(self.auto_toggled.emit)
        header.addWidget(self._auto_chk)

        refresh_btn = QtWidgets.QPushButton("Refresh")
        refresh_btn.setIcon(resources.icon("preview"))
        refresh_btn.clicked.connect(self.refresh_requested.emit)
        header.addWidget(refresh_btn)
        layout.addLayout(header)

        self._canvas = _ScaledPixmapCanvas(container)
        layout.addWidget(self._canvas, stretch=1)

        self._status_lbl = QtWidgets.QLabel("Idle")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #90A4AE;")
        layout.addWidget(self._status_lbl)

        self.setWidget(container)

    def is_auto_enabled(self) -> bool:
        """Return True if automatic preview evaluation is enabled."""
        return self._auto_chk.isChecked()

    def set_title(self, title: str) -> None:
        """Set the header title label above the preview canvas."""
        self._title_lbl.setText(title)

    def show_loading(
        self,
        title: str | None = None,
        status_text: str = "Generating preview...",
    ) -> None:
        """Indicate that a preview evaluation is running in the background."""
        if title is not None:
            self._title_lbl.setText(title)
        self._status_lbl.setStyleSheet("color: #4FC3F7;")
        self._status_lbl.setText(status_text)

    def show_idle(self, message: str = "Select a node to preview its output.") -> None:
        """Display the idle placeholder state in the preview dock."""
        self._title_lbl.setText("No node selected")
        self._canvas.set_source_pixmap(None, message)
        self._status_lbl.setStyleSheet("color: #90A4AE;")
        self._status_lbl.setText("Idle")

    def show_image(self, image: Image.Image, status_text: str) -> None:
        """Render `image` onto the preview canvas with a success status readout."""
        self._canvas.set_source_pixmap(pil_to_qpixmap(image))
        self._status_lbl.setStyleSheet("color: #81C784;")
        self._status_lbl.setText(status_text)

    def show_message(
        self, canvas_text: str, status_text: str, *, is_error: bool = False
    ) -> None:
        """Display a non-image placeholder message or error status."""
        self._canvas.set_source_pixmap(None, canvas_text)
        color = "#EF5350" if is_error else "#90A4AE"
        self._status_lbl.setStyleSheet(f"color: {color};")
        self._status_lbl.setText(status_text)
