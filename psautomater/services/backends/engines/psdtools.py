from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Self

from loguru import logger
from PIL import Image, ImageDraw, ImageFont
from psd_tools import PSDImage
from psd_tools.api.layers import Layer, PixelLayer, TypeLayer
from psd_tools.constants import Compression
from psd_tools.psd import engine_data
from PySide6 import QtCore, QtGui

from psautomater.models.engine import ImageFitMode, OutputFileFormat
from psautomater.services.backends import (
    PSDLayerSummary,
    PSDSession,
    fit_image_to_bounds,
)


def _normalize_layer_kind(raw_kind: str) -> str:
    if raw_kind in ("type", "pixel", "smartobject", "group"):
        return raw_kind

    return "other"


def _extract_layer_summaries(psd: PSDImage) -> list[PSDLayerSummary]:
    summaries: list[PSDLayerSummary] = []
    for layer in psd.descendants():
        kind = _normalize_layer_kind(layer.kind)
        text_val = layer.text if isinstance(layer, TypeLayer) else ""
        bbox = tuple(int(v) for v in layer.bbox)
        summaries.append(
            PSDLayerSummary(
                name=layer.name,
                kind=kind,
                visible=bool(layer.visible),
                opacity_percent=round(float(layer.opacity) * 100.0 / 255.0, 1),
                text=text_val,
                bbox=(bbox[0], bbox[1], bbox[2], bbox[3]),
            )
        )

    return summaries


def inspect_psd_layers(psd_path: str | Path) -> list[PSDLayerSummary]:
    """Read layer summaries quickly from disk without starting Photoshop COM.

    Args:
        psd_path: Path to the PSD file to inspect.

    Returns:
        A list of PSDLayerSummary objects for each layer in the PSD.
    """

    psd = PSDImage.open(str(psd_path))  # pyright: ignore[reportUnknownMemberType]
    return _extract_layer_summaries(psd)


class PSDToolsInspector:
    """Read-only `psd-tools` inspector for layer discovery and thumbnails."""

    def __init__(self, psd_path: str | Path) -> None:
        self._psd = PSDImage.open(  # pyright: ignore[reportUnknownMemberType]
            str(psd_path)
        )

    def get_layers(self) -> list[PSDLayerSummary]:
        """Return flattened metadata for all layers in the document."""
        return _extract_layer_summaries(self._psd)

    def render_layer_thumbnail(self, layer_name: str) -> Image.Image | None:
        """Composite a thumbnail image for `layer_name`, or None if unavailable."""
        for layer in self._psd.descendants():
            if layer.name == layer_name:
                try:
                    return layer.composite()  # pyright: ignore[reportUnknownMemberType]

                except Exception:  # pylint: disable=broad-exception-caught
                    return None

        return None


class PSDToolsSession(PSDSession):
    """In-memory cross-platform PSD session preserving editable TypeLayers on save."""

    def __init__(
        self,
        file_path: str | Path,
        *,
        template_bytes: bytes | None = None,
        psd: PSDImage | None = None,
    ) -> None:
        """
        Args:
            file_path: Path to the PSD template file to load into memory.
            template_bytes: Optional preloaded raw bytes of the template PSD.
            psd: Optional pre-opened `PSDImage` instance for cloned sessions.
        """

        self._template_path: Path = Path(file_path).resolve()
        if (template_bytes is None) != (psd is None):
            raise ValueError("template_bytes and psd must be provided together.")

        if template_bytes is not None and psd is not None:
            self._template_bytes: bytes = template_bytes
            self._psd: PSDImage = psd
            return

        if not self._template_path.is_file():
            raise FileNotFoundError(f"PSD template not found: {self._template_path}")

        self._template_bytes = self._template_path.read_bytes()
        self._psd = PSDImage.open(  # pyright: ignore[reportUnknownMemberType]
            io.BytesIO(self._template_bytes)
        )
        logger.debug("Opened PSDToolsSession for '{0}'.", self._template_path)

    @property
    def template_path(self) -> Path:
        return self._template_path

    @staticmethod
    def _extract_type_style(
        layer: TypeLayer,
    ) -> tuple[str, float, tuple[int, int, int, int], int]:
        """Extract (font_family, pixel_size, rgba_color, justification) from a TypeLayer."""
        font_family = "Sans Serif"
        font_size = 24.0
        color_rgba = (0, 0, 0, 255)
        justification = 0  # 0=left, 1=right, 2=center

        scale_y = 1.0
        if len(layer.transform) >= 4 and abs(layer.transform[3]) > 1e-3:
            scale_y = abs(float(layer.transform[3]))

        try:
            eng = layer.engine_dict
            res = layer.resource_dict
            run_array = eng.get("StyleRun", {}).get("RunArray", [])
            if run_array:
                sheet_data = (
                    run_array[0].get("StyleSheet", {}).get("StyleSheetData", {})
                )
                raw_size = sheet_data.get("FontSize")
                if raw_size is not None:
                    font_size = max(6.0, float(raw_size.value) * scale_y)

                font_idx = sheet_data.get("Font")
                font_set = res.get("FontSet", []) if res else []
                if font_idx is not None and 0 <= int(font_idx.value) < len(font_set):
                    ps_name = str(
                        font_set[int(font_idx.value)].get("Name", font_family).value
                    )
                    font_family = ps_name.split("-", maxsplit=1)[0]

                fill_values = sheet_data.get("FillColor", {}).get("Values")
                if fill_values and len(fill_values) >= 4:
                    alpha = int(
                        round(max(0.0, min(1.0, float(fill_values[0].value))) * 255)
                    )
                    red = int(
                        round(max(0.0, min(1.0, float(fill_values[1].value))) * 255)
                    )
                    green = int(
                        round(max(0.0, min(1.0, float(fill_values[2].value))) * 255)
                    )
                    blue = int(
                        round(max(0.0, min(1.0, float(fill_values[3].value))) * 255)
                    )
                    color_rgba = (red, green, blue, alpha)

            para_runs = eng.get("ParagraphRun", {}).get("RunArray", [])
            if para_runs:
                props = para_runs[0].get("ParagraphSheet", {}).get("Properties", {})
                just_val = props.get("Justification")
                if just_val is not None:
                    justification = int(just_val.value)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.debug(
                "Fallback typography used for layer '{0}': {1}", layer.name, exc
            )

        return font_family, font_size, color_rgba, justification

    @staticmethod
    def _render_text_bitmap(
        text: str,
        width: int,
        height: int,
        font_family: str,
        font_size: float,
        color_rgba: tuple[int, int, int, int],
        justification: int,
    ) -> Image.Image:
        """Render replacement text into an RGBA PIL image via QPainter or Pillow fallback."""
        display_text = text.replace("\r", "\n")
        canvas_w = max(4, width)
        canvas_h = max(4, height)

        if QtGui.QGuiApplication.instance() is not None:
            qimg = QtGui.QImage(canvas_w, canvas_h, QtGui.QImage.Format.Format_RGBA8888)
            qimg.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(qimg)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)

            qfont = QtGui.QFont(font_family)
            qfont.setPixelSize(max(6, int(round(font_size))))
            painter.setFont(qfont)
            painter.setPen(QtGui.QColor(*color_rgba))

            metrics = QtGui.QFontMetrics(qfont)
            lines = display_text.split("\n") or [""]
            required_w = max(
                (metrics.horizontalAdvance(line) for line in lines), default=canvas_w
            )
            required_h = max(canvas_h, metrics.lineSpacing() * len(lines) + 4)

            if required_w > canvas_w or required_h > canvas_h:
                painter.end()
                canvas_w = max(canvas_w, required_w + 8)
                canvas_h = max(canvas_h, required_h)
                qimg = QtGui.QImage(
                    canvas_w, canvas_h, QtGui.QImage.Format.Format_RGBA8888
                )
                qimg.fill(QtCore.Qt.GlobalColor.transparent)
                painter = QtGui.QPainter(qimg)
                painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
                painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)
                painter.setFont(qfont)
                painter.setPen(QtGui.QColor(*color_rgba))

            align_flag = QtCore.Qt.AlignmentFlag.AlignLeft
            if justification == 1:
                align_flag = QtCore.Qt.AlignmentFlag.AlignRight
            elif justification == 2:
                align_flag = QtCore.Qt.AlignmentFlag.AlignHCenter

            painter.drawText(
                QtCore.QRect(0, 0, canvas_w, canvas_h),
                int(align_flag | QtCore.Qt.AlignmentFlag.AlignVCenter),
                display_text,
            )
            painter.end()

            ptr = qimg.constBits()
            raw_bytes = bytes(ptr[: qimg.sizeInBytes()])
            return Image.frombytes(
                "RGBA",
                (canvas_w, canvas_h),
                raw_bytes,
                "raw",
                "RGBA",
                qimg.bytesPerLine(),
                1,
            )

        pil_font = ImageFont.load_default(size=max(8, int(round(font_size))))
        dummy = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(dummy)
        tb = draw.multiline_textbbox((0, 0), display_text, font=pil_font)
        canvas_w = max(canvas_w, int(tb[2] - tb[0]) + 8)
        canvas_h = max(canvas_h, int(tb[3] - tb[1]) + 8)
        rendered = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(rendered)
        draw.multiline_text((0, 0), display_text, fill=color_rgba, font=pil_font)
        return rendered

    @staticmethod
    def _update_type_engine_data(layer: TypeLayer, ps_text: str) -> None:
        """Mutate `Txt ` and `EngineData` in place so Photoshop CC retains a live TypeLayer."""
        text_data = layer._data.text_data  # pyright: ignore[reportPrivateUsage]
        if b"Txt " in text_data:
            text_data[b"Txt "].value = ps_text

        eng = layer.engine_dict
        if not eng:
            return

        editor_text = f"{ps_text}\r"
        editor = eng.get("Editor")
        if editor is not None and "Text" in editor:
            editor["Text"] = engine_data.String(editor_text)

        style_run = eng.get("StyleRun")
        if style_run is not None:
            run_array = style_run.get("RunArray")
            if run_array and len(run_array) > 0:
                first_style = run_array[0]
                new_run_array = engine_data.List([first_style])
                new_len_array = engine_data.List(
                    [engine_data.Integer(len(editor_text))]
                )
                style_run["RunArray"] = new_run_array
                style_run["RunLengthArray"] = new_len_array

        para_run = eng.get("ParagraphRun")
        if para_run is not None:
            p_array = para_run.get("RunArray")
            if p_array and len(p_array) > 0:
                first_para = p_array[0]
                para_run["RunArray"] = engine_data.List([first_para])
                para_run["RunLengthArray"] = engine_data.List(
                    [engine_data.Integer(len(editor_text))]
                )

    def clone(self) -> Self:
        """Create an independent in-memory copy of the current session state."""

        buf = io.BytesIO()
        self._psd.save(buf)  # pyright: ignore[reportUnknownMemberType]
        buf.seek(0)
        return type(self)(
            self._template_path,
            template_bytes=self._template_bytes,
            psd=PSDImage.open(buf),  # pyright: ignore[reportUnknownMemberType]
        )

    def _find_layer(self, layer_name: str) -> Layer:
        """Find a layer by name in the PSD, raising KeyError if not found.

        Args:
            layer_name: The name of the layer to find.

        Returns:
            The found layer.
        """

        for layer in self._psd.descendants():
            if layer.name == layer_name:
                return layer

        raise KeyError(
            f"Layer '{layer_name}' not found in '{self._template_path.name}'."
        )

    def get_layers(self) -> list[PSDLayerSummary]:
        """Return a list of PSDLayerSummary objects for each layer in the PSD."""

        summaries: list[PSDLayerSummary] = []
        for layer in self._psd.descendants():
            kind = _normalize_layer_kind(layer.kind)
            text_val = layer.text if isinstance(layer, TypeLayer) else ""
            bbox = tuple(int(v) for v in layer.bbox)
            summaries.append(
                PSDLayerSummary(
                    name=layer.name,
                    kind=kind,
                    visible=bool(layer.visible),
                    opacity_percent=round(float(layer.opacity) * 100.0 / 255.0, 1),
                    text=text_val,
                    bbox=(bbox[0], bbox[1], bbox[2], bbox[3]),
                )
            )

        return summaries

    def _write_layer_channels_in_place(
        self, layer: Layer, rgba_image: Image.Image, left: int, top: int
    ) -> None:
        """Update raster channels on `layer` while preserving its tagged blocks and metadata.

        Args:
            layer: The target layer to update.
            rgba_image: The new RGBA image to write into the layer's channels.
            left: The left coordinate of the layer's bounding box.
            top: The top coordinate of the layer's bounding box.
        """

        mode_image = rgba_image.convert("RGBA")
        if self._psd.pil_mode not in ("RGBA", "RGB"):
            mode_image = rgba_image.convert(self._psd.pil_mode)

        version = (
            self._psd._record.header.version  # pyright: ignore[reportPrivateUsage]
        )
        temp_record, channel_data_list = (
            PixelLayer._build_layer_record_and_channels(  # pyright: ignore[reportPrivateUsage]
                mode_image,
                layer.name,
                left,
                top,
                Compression.RLE,
                version=version,
            )
        )

        record = layer._record  # pylint: disable=protected-access
        record.top = temp_record.top
        record.left = temp_record.left
        record.bottom = temp_record.bottom
        record.right = temp_record.right
        record.channel_info = temp_record.channel_info
        layer._channels = channel_data_list  # pylint: disable=protected-access
        if hasattr(layer, "_invalidate_bbox"):
            layer._invalidate_bbox()  # pylint: disable=protected-access

        self._psd._update_record()  # pylint: disable=protected-access

    def replace_text(self, layer_name: str, new_text: str) -> None:
        """Replace the text content of a TypeLayer while preserving its style and metadata.

        Args:
            layer_name: The name of the TypeLayer to update.
            new_text: The new text content to set in the TypeLayer.
        """

        layer = self._find_layer(layer_name)
        if not isinstance(layer, TypeLayer):
            raise TypeError(
                f"Layer '{layer_name}' is of kind '{layer.kind}', expected 'type'."
            )

        ps_text = str(new_text).replace("\r\n", "\r").replace("\n", "\r")
        left, top, right, bottom = (int(v) for v in layer.bbox)
        orig_w = max(32, right - left)
        orig_h = max(16, bottom - top)

        font_family, font_size, color_rgba, justification = self._extract_type_style(
            layer
        )
        self._update_type_engine_data(layer, ps_text)

        rendered = self._render_text_bitmap(
            ps_text,
            orig_w,
            orig_h,
            font_family,
            font_size,
            color_rgba,
            justification,
        )
        if justification == 2 and rendered.width > orig_w:
            left = max(0, left - (rendered.width - orig_w) // 2)

        elif justification == 1 and rendered.width > orig_w:
            left = max(0, right - rendered.width)

        self._write_layer_channels_in_place(layer, rendered, left, top)
        logger.debug("Updated TypeLayer '{0}' in PSDToolsSession.", layer_name)

    def replace_image(
        self,
        layer_name: str,
        image: Image.Image | Path,
        preserve_bounds: bool = True,
        fit_mode: ImageFitMode = ImageFitMode.FIT,
    ) -> None:
        """Replace the image content of a PixelLayer or SmartObject while preserving its metadata.

        Args:
            layer_name: The name of the PixelLayer or SmartObject to update.
            image: A PIL Image or a Path to an image file to use as the replacement.
            preserve_bounds: If True, the replacement image will be resized to fit the original layer bounds. If False, the replacement image will be used at its original size.
            fit_mode: How to fit the replacement image into the original bounds. Ignored if preserve_bounds is False.
        """

        layer = self._find_layer(layer_name)
        if layer.kind not in ("pixel", "smartobject"):
            raise TypeError(
                f"Layer '{layer_name}' has unsupported kind '{layer.kind}' for image replacement."
            )

        if isinstance(image, Path):
            if not image.is_file():
                raise FileNotFoundError(f"Replacement image file not found: {image}")

            with Image.open(image) as loaded_img:
                pil_img = loaded_img.convert("RGBA")

        else:
            pil_img = image.convert("RGBA")

        left, top, right, bottom = (int(v) for v in layer.bbox)
        orig_w = right - left
        orig_h = bottom - top

        if (orig_w <= 0 or orig_h <= 0) and hasattr(layer, "mask") and layer.mask:
            try:
                m_left, m_top, m_right, m_bottom = (int(v) for v in layer.mask.bbox)
                if (m_right - m_left) > 0 and (m_bottom - m_top) > 0:
                    left, top, right, bottom = m_left, m_top, m_right, m_bottom
                    orig_w = right - left
                    orig_h = bottom - top

            except Exception:  # pylint: disable=broad-exception-caught
                pass

        resolved_fit = fit_mode if preserve_bounds else ImageFitMode.NONE
        if resolved_fit != ImageFitMode.NONE and orig_w > 0 and orig_h > 0:
            pil_img = fit_image_to_bounds(
                pil_img, orig_w, orig_h, fit_mode=resolved_fit
            )

        parent: Any = layer.parent
        if parent is None:
            raise ValueError(f"Layer '{layer_name}' has no parent container.")

        idx = list(parent).index(layer)
        orig_opacity = layer.opacity
        orig_visible = layer.visible
        orig_blend = layer.blend_mode

        new_layer = PixelLayer.frompil(
            pil_img,
            parent,
            name=layer_name,
            top=top,
            left=left,
            compression=Compression.RLE,
        )
        new_layer.opacity = orig_opacity
        new_layer.visible = orig_visible
        new_layer.blend_mode = orig_blend

        parent.remove(layer)
        parent.insert(idx, new_layer)

        logger.debug("Replaced image layer '{0}' in PSDToolsSession.", layer_name)

    def set_visibility_and_opacity(
        self,
        layer_name: str,
        visible: bool | None = None,
        opacity_percent: float | None = None,
    ) -> None:
        """Set the visibility and/or opacity of a layer.

        Args:
            layer_name: The name of the layer to modify.
            visible: If provided, sets the layer's visibility.
            opacity_percent: If provided, sets the layer's opacity as a percentage (0-100).
        """

        layer = self._find_layer(layer_name)
        if visible is not None:
            layer.visible = bool(visible)

        if opacity_percent is not None:
            clamped = max(0.0, min(100.0, float(opacity_percent)))
            layer.opacity = int(round(clamped * 255.0 / 100.0))

    def render_preview(self) -> Image.Image:
        """Render a flattened RGBA preview of the current PSD state.

        Returns:
            A PIL Image in RGBA mode representing the flattened PSD.
        """

        composited = self._psd.composite(  # pyright: ignore[reportUnknownMemberType]
            force=True
        )
        if composited is None:
            return Image.new("RGBA", (self._psd.width, self._psd.height), (0, 0, 0, 0))

        return composited.convert("RGBA")

    def save_as(
        self,
        output_path: Path,
        extension: OutputFileFormat,
        dpi: int = 300,
        quality: int = 95,
    ) -> Path:
        """Save the current PSD state to a file, optionally rendering to a different format.

        Args:
            output_path: The path to save the file to. The extension determines the format.
            extension: Optional override for the output file format, defaults to PSD.
            dpi: The DPI to set for raster formats.
            quality: The quality for formats that support it (1-100).

        Returns:
            The path to the saved file.
        """

        target = Path(output_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)

        if extension == OutputFileFormat.PSD:
            self._psd.save(str(target))  # pyright: ignore[reportUnknownMemberType]
            return target

        rendered = self.render_preview()
        dpi_tuple = (int(dpi), int(dpi))

        if extension == OutputFileFormat.JPG:
            backdrop = Image.new("RGB", rendered.size, (255, 255, 255))
            backdrop.paste(rendered, mask=rendered.getchannel("A"))
            backdrop.save(
                str(target),
                format="JPEG",
                quality=max(1, min(100, int(quality))),
                dpi=dpi_tuple,
                subsampling=0,
            )

        elif extension == OutputFileFormat.PNG:
            rendered.save(str(target), format="PNG", dpi=dpi_tuple)

        elif extension == OutputFileFormat.BMP:
            backdrop = Image.new("RGB", rendered.size, (255, 255, 255))
            backdrop.paste(rendered, mask=rendered.getchannel("A"))
            backdrop.save(str(target), format="BMP", dpi=dpi_tuple)

        elif extension == OutputFileFormat.WEBP:
            rendered.save(
                str(target),
                format="WEBP",
                quality=max(1, min(100, int(quality))),
            )

        elif extension == OutputFileFormat.TIFF:
            rendered.save(
                str(target),
                format="TIFF",
                compression="tiff_deflate",
                dpi=dpi_tuple,
            )

        else:
            raise ValueError(f"Unsupported output file extension '{extension}'.")

        return target

    def reset(self) -> None:
        """Reset the session to its original template state, discarding any changes made in memory."""
        self._psd = PSDImage.open(  # pyright: ignore[reportUnknownMemberType]
            io.BytesIO(self._template_bytes)
        )

    def close(self) -> None:
        """No external handles to close for in-memory PSDToolsSession."""
