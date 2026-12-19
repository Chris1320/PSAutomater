from __future__ import annotations

from PIL import Image
from PySide6 import QtGui


def pil_to_qpixmap(pil_img: Image.Image) -> QtGui.QPixmap:
    """Convert an RGBA/RGB Pillow image into a `QPixmap`."""
    rgba = pil_img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QtGui.QImage(
        data,
        rgba.width,
        rgba.height,
        rgba.width * 4,
        QtGui.QImage.Format.Format_RGBA8888,
    ).copy()
    return QtGui.QPixmap.fromImage(qimg)
