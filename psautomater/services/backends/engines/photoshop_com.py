from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

from loguru import logger
from PIL import Image

from psautomater.exceptions import UnsupportedEngineError
from psautomater.models.engine import ImageFitMode, OutputFileFormat
from psautomater.services.backends import (
    PSDLayerSummary,
    PSDSession,
    fit_image_to_bounds,
)
from psautomater.services.backends.engines.psdtools import inspect_psd_layers


class PhotoshopCOMSession(PSDSession):
    """Controls Adobe Photoshop on Windows via COM automation."""

    def __init__(self, file_path: str | Path) -> None:
        if sys.platform != "win32":
            raise UnsupportedEngineError(
                "Photoshop COM engine is only available on Windows."
            )

        self._template_path = Path(file_path).resolve()
        if not self._template_path.is_file():
            raise FileNotFoundError(f"PSD template not found: {self._template_path}")

        import photoshop.api as ps_api  # pylint: disable=import-outside-toplevel

        self._ps_api: Any = ps_api
        self._app: Any = ps_api.Application()
        try:
            self._app.displayDialogs = ps_api.DialogModes.DisplayNoDialogs

        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.debug("Could not suppress Photoshop dialogs: {0}", exc)

        try:
            self._app.preferences.rulerUnits = getattr(
                getattr(ps_api, "Units", None), "Pixels", 1
            )

        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.debug("Could not set initial ruler units to Pixels: {0}", exc)

        self._doc: Any = self._app.load(str(self._template_path))
        logger.debug("Opened PhotoshopCOMSession for '{0}'.", self._template_path)

    @property
    def template_path(self) -> Path:
        return self._template_path

    @staticmethod
    def _load_rgba_image(image: Image.Image | Path) -> Image.Image:
        """Load an image from a file path or convert an existing PIL Image to RGBA mode.

        Args:
            image: A PIL Image object or a Path to an image file.

        Returns:
            A PIL Image object in RGBA mode.
        """

        if isinstance(image, Path):
            if not image.is_file():
                raise FileNotFoundError(f"Replacement image not found: {image}")

            with Image.open(image) as loaded_img:
                return loaded_img.convert("RGBA")

        return image.convert("RGBA")

    @staticmethod
    def _cleanup_temp_files(temp_files: list[Path]) -> None:
        """Delete temporary files created during image replacement.

        Args:
            temp_files: A list of Path objects representing temporary files to delete.
        """

        for temp_file in temp_files:
            if temp_file.exists():
                try:
                    os.remove(temp_file)

                except OSError:
                    pass

    def _get_layer_by_name(self, layer_name: str) -> Any:
        """Recursively search for a layer or layer set by name in the Photoshop document.

        Args:
            layer_name: The name of the layer or layer set to find.

        Returns:
            Any: The found layer or layer set, or None if not found.
        """

        def search(container: Any) -> Any:
            try:
                for art_layer in getattr(container, "artLayers", []):
                    if getattr(art_layer, "name", None) == layer_name:
                        return art_layer

            except Exception:  # pylint: disable=broad-exception-caught
                pass

            try:
                for layer_set in getattr(container, "layerSets", []):
                    if getattr(layer_set, "name", None) == layer_name:
                        return layer_set

                    found = search(layer_set)
                    if found is not None:
                        return found

            except Exception:  # pylint: disable=broad-exception-caught
                pass

            return None

        found_layer = search(self._doc)
        if found_layer is None:

            def search_fallback(collection: Any) -> Any:
                for item in collection:
                    if getattr(item, "name", None) == layer_name:
                        return item

                    if getattr(item, "typename", "") == "LayerSet":
                        try:
                            res = search_fallback(item.layers)
                            if res is not None:
                                return res

                        except Exception:  # pylint: disable=broad-exception-caught
                            pass

                return None

            try:
                found_layer = search_fallback(self._doc.layers)

            except Exception:  # pylint: disable=broad-exception-caught
                found_layer = None

        if found_layer is None:
            raise KeyError(
                f"Layer '{layer_name}' not found in '{self._template_path.name}'."
            )

        return found_layer

    def _get_target_bounds(
        self, layer: Any, layer_name: str
    ) -> tuple[float, float, float, float]:
        """Query layer bounds in pixels with fallback to PSD template summaries.

        Args:
            layer: The Photoshop layer object to query.
            layer_name: The name of the layer.

        Returns:
            tuple[float, float, float, float]: The width, height, and center coordinates of the layer.
        """

        try:
            bounds = layer.bounds
            left, top, right, bottom = (float(v) for v in bounds)
            width, height = right - left, bottom - top
            if width > 0.0 and height > 0.0:
                return width, height, (left + right) / 2.0, (top + bottom) / 2.0

        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.debug(
                "Could not read COM bounds for layer '{0}': {1}", layer_name, exc
            )

        try:
            for summary in self.get_layers():
                if summary.name == layer_name:
                    s_left, s_top, s_right, s_bottom = summary.bbox
                    s_w = float(s_right - s_left)
                    s_h = float(s_bottom - s_top)
                    if s_w > 0.0 and s_h > 0.0:
                        return (
                            s_w,
                            s_h,
                            float(s_left + s_right) / 2.0,
                            float(s_top + s_bottom) / 2.0,
                        )

                    break

        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.debug(
                "Fallback layer summary lookup failed for '{0}': {1}",
                layer_name,
                exc,
            )

        return (0.0, 0.0, 0.0, 0.0)

    def _replace_placed_contents(self, layer: Any, source_path: Path) -> Any:
        """Ensure layer is a Smart Object, replace its contents, and return active layer.

        Args:
            layer: The Photoshop layer object to replace.
            source_path: The path to the new image file to place into the Smart Object.

        Returns:
            The active layer after replacement.
        """

        self._app.activeDocument = self._doc
        self._doc.activeLayer = layer

        try:
            is_so = (
                getattr(layer, "kind", None) == self._ps_api.LayerKind.SmartObjectLayer
            )
            if not is_so:
                self._app.executeAction(
                    self._app.stringIDToTypeID("newPlacedLayer"),
                    self._ps_api.ActionDescriptor(),
                    self._ps_api.DialogModes.DisplayNoDialogs,
                )

        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.debug("Smart Object conversion skipped: {0}", exc)

        desc = self._ps_api.ActionDescriptor()
        desc.putPath(self._app.charIDToTypeID("null"), str(source_path))
        self._app.executeAction(
            self._app.stringIDToTypeID("placedLayerReplaceContents"),
            desc,
            self._ps_api.DialogModes.DisplayNoDialogs,
        )

        return getattr(self._doc, "activeLayer", layer) or layer

    def _enforce_layer_bounds(
        self,
        layer: Any,
        target_bounds: tuple[float, float, float, float],
        fit_mode: ImageFitMode,
    ) -> None:
        """Constrain and re-center the replaced layer to target template dimensions.

        Args:
            layer: The Photoshop layer object to adjust.
            target_bounds: A tuple of (width, height, center_x, center_y) for the target bounds.
            fit_mode: The fit mode to apply.
        """

        target_w, target_h, target_cx, target_cy = target_bounds
        if fit_mode == ImageFitMode.NONE or target_w <= 0.0 or target_h <= 0.0:
            return

        try:
            bounds = layer.bounds
            curr_w = float(bounds[2]) - float(bounds[0])
            curr_h = float(bounds[3]) - float(bounds[1])

        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.warning("Could not read layer bounds after replacement: {0}", exc)
            return

        if curr_w <= 0.0 or curr_h <= 0.0:
            return

        anchor_center = getattr(
            getattr(self._ps_api, "AnchorPosition", None), "MiddleCenter", 5
        )

        if fit_mode == ImageFitMode.FIT:
            scale = min(target_w / curr_w, target_h / curr_h) * 100.0
            if scale > 0.0 and abs(scale - 100.0) > 0.01:
                try:
                    layer.resize(scale, scale, anchor_center)

                except Exception as exc:  # pylint: disable=broad-exception-caught
                    logger.warning("Could not resize layer after replacement: {0}", exc)

        elif fit_mode == ImageFitMode.STRETCH:
            scale_x = (target_w / curr_w) * 100.0
            scale_y = (target_h / curr_h) * 100.0
            if (
                scale_x > 0.0
                and scale_y > 0.0
                and (abs(scale_x - 100.0) > 0.01 or abs(scale_y - 100.0) > 0.01)
            ):
                try:
                    layer.resize(scale_x, scale_y, anchor_center)

                except Exception as exc:  # pylint: disable=broad-exception-caught
                    logger.warning(
                        "Could not stretch layer after replacement: {0}", exc
                    )

        try:
            b_after = layer.bounds
            curr_cx = (float(b_after[0]) + float(b_after[2])) / 2.0
            curr_cy = (float(b_after[1]) + float(b_after[3])) / 2.0
            dx = target_cx - curr_cx
            dy = target_cy - curr_cy
            if abs(dx) > 0.5 or abs(dy) > 0.5:
                layer.translate(dx, dy)

        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.debug("Could not translate layer to target center: {0}", exc)

    def get_layers(self) -> list[PSDLayerSummary]:
        """Get a summary of all layers in the PSD template, including their names and bounding boxes."""
        return inspect_psd_layers(self._template_path)

    def replace_text(self, layer_name: str, new_text: str) -> None:
        """Replace the text content of a text layer while attempting to preserve its original width.

        Args:
            layer_name: The name of the text layer to modify.
            new_text: The new text content to set for the layer.
        """

        layer = self._get_layer_by_name(layer_name)
        text_item = layer.textItem
        original_width: float | None = None
        try:
            original_width = float(text_item.width)

        except Exception:  # pylint: disable=broad-exception-caught
            try:
                bounds = layer.bounds
                original_width = float(bounds[2]) - float(bounds[0])

            except Exception:  # pylint: disable=broad-exception-caught
                original_width = None

        text_item.contents = str(new_text).replace("\r\n", "\r").replace("\n", "\r")
        if original_width is not None:
            try:
                text_item.width = original_width

            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.debug("Could not preserve width on '{0}': {1}", layer_name, exc)

    def replace_image(
        self,
        layer_name: str,
        image: Image.Image | Path,
        preserve_bounds: bool = True,
        fit_mode: ImageFitMode = ImageFitMode.FIT,
    ) -> None:
        """Replace the contents of a Smart Object layer with a new image.

        Args:
            layer_name: The name of the Smart Object layer to replace.
            image: A PIL Image object or a Path to an image file to place into the Smart Object.
            preserve_bounds: Whether to preserve the original layer bounds after replacement.
            fit_mode: The fit mode to apply when resizing the new image to the layer bounds.
        """

        layer = self._get_layer_by_name(layer_name)
        temp_files: list[Path] = []
        original_units: Any = None

        try:
            try:
                original_units = getattr(self._app.preferences, "rulerUnits", None)
                self._app.preferences.rulerUnits = getattr(
                    getattr(self._ps_api, "Units", None), "Pixels", 1
                )

            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.debug("Could not set ruler units to Pixels: {0}", exc)

            pil_img = self._load_rgba_image(image)
            resolved_fit = fit_mode if preserve_bounds else ImageFitMode.NONE
            target_bounds = self._get_target_bounds(layer, layer_name)
            target_w, target_h = target_bounds[0], target_bounds[1]

            if resolved_fit != ImageFitMode.NONE and target_w > 0.0 and target_h > 0.0:
                pil_img = fit_image_to_bounds(
                    pil_img,
                    int(round(target_w)),
                    int(round(target_h)),
                    fit_mode=resolved_fit,
                )

            doc_dpi = max(
                72,
                int(round(float(getattr(self._doc, "resolution", 300.0) or 300.0))),
            )
            temp_in = Path(tempfile.gettempdir()) / (
                f"psautomater_in_{uuid.uuid4().hex}.png"
            )
            pil_img.save(str(temp_in), format="PNG", dpi=(doc_dpi, doc_dpi))
            temp_files.append(temp_in)

            active_layer = self._replace_placed_contents(layer, temp_in)
            if getattr(active_layer, "name", None) != layer_name:
                try:
                    active_layer = self._get_layer_by_name(layer_name)

                except Exception:  # pylint: disable=broad-exception-caught
                    pass

            if resolved_fit != ImageFitMode.NONE:
                self._enforce_layer_bounds(
                    active_layer, target_bounds, fit_mode=resolved_fit
                )

        finally:
            if original_units is not None:
                try:
                    self._app.preferences.rulerUnits = original_units

                except Exception:  # pylint: disable=broad-exception-caught
                    pass

            self._cleanup_temp_files(temp_files)

    def set_visibility_and_opacity(
        self,
        layer_name: str,
        visible: bool | None = None,
        opacity_percent: float | None = None,
    ) -> None:
        """Set the visibility and opacity of a layer.

        Args:
            layer_name: The name of the layer to modify.
            visible: Optional; whether the layer should be visible (True) or hidden (False).
            opacity_percent: Optional; the opacity percentage (0.0 to 100.0)
        """

        layer = self._get_layer_by_name(layer_name)
        if visible is not None:
            layer.visible = bool(visible)

        if opacity_percent is not None:
            layer.opacity = max(0.0, min(100.0, float(opacity_percent)))

    def render_preview(self) -> Image.Image:
        """Render a preview of the current Photoshop document as a PIL Image in RGBA mode.

        Returns:
            A PIL Image object representing the rendered preview of the document.
        """

        temp_png = Path(tempfile.gettempdir()) / (
            f"psautomater_preview_{uuid.uuid4().hex}.png"
        )
        try:
            options = self._ps_api.PNGSaveOptions()
            self._doc.saveAs(str(temp_png), options, asCopy=True)
            with Image.open(temp_png) as img:
                return img.convert("RGBA")

        finally:
            if temp_png.exists():
                try:
                    os.remove(temp_png)

                except OSError:
                    pass

    def save_as(
        self,
        output_path: Path,
        extension: OutputFileFormat,
        dpi: int = 300,
        quality: int = 95,
    ) -> Path:
        """Save the current Photoshop document to a specified output path with the given format.

        Args:
            output_path: The path where the document should be saved.
            extension: The desired output file format (e.g., PSD, JPEG, PNG, WEBP).
            dpi: The desired DPI for the output image (default is 300).
            quality: The desired quality for JPEG or WEBP output (default is 95).

        Returns:
            The Path to the saved output file.
        """

        target = Path(output_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)

        if extension == OutputFileFormat.PSD:
            options = self._ps_api.PhotoshopSaveOptions()
            options.layers = True
            self._doc.saveAs(str(target), options, asCopy=True)
            return target

        if extension == OutputFileFormat.JPG:
            ps_quality = max(1, min(12, round(int(quality) * 12 / 100)))
            options = self._ps_api.JPEGSaveOptions(quality=ps_quality)
            self._doc.saveAs(str(target), options, asCopy=True)
            with target.open("rb") as file_handle, Image.open(file_handle) as saved_img:
                rgb = saved_img.convert("RGB")

            rgb.save(
                str(target),
                format="JPEG",
                quality=max(1, min(100, int(quality))),
                dpi=(int(dpi), int(dpi)),
            )

            return target

        if extension == OutputFileFormat.PNG:
            options = self._ps_api.PNGSaveOptions()
            self._doc.saveAs(str(target), options, asCopy=True)
            with target.open("rb") as file_handle, Image.open(file_handle) as saved_img:
                rgba = saved_img.convert("RGBA")

            rgba.save(str(target), format="PNG", dpi=(int(dpi), int(dpi)))

            return target

        if extension == OutputFileFormat.BMP:
            options = self._ps_api.BMPSaveOptions()
            self._doc.saveAs(str(target), options, asCopy=True)
            with target.open("rb") as file_handle, Image.open(file_handle) as saved_img:
                rgb = saved_img.convert("RGB")

            rgb.save(str(target), format="BMP", dpi=(int(dpi), int(dpi)))

            return target

        if extension == OutputFileFormat.WEBP:
            preview_img = self.render_preview()
            preview_img.save(
                str(target),
                format="WEBP",
                quality=max(1, min(100, int(quality))),
            )
            return target

        if extension == OutputFileFormat.TIFF:
            options = self._ps_api.TIFFSaveOptions()
            self._doc.saveAs(str(target), options, asCopy=True)
            with target.open("rb") as file_handle, Image.open(file_handle) as saved_img:
                rgba = saved_img.convert("RGBA")

            rgba.save(str(target), format="TIFF", dpi=(int(dpi), int(dpi)))

            return target

        raise ValueError(f"Unsupported output file extension '{extension}'.")

    def clone(self) -> PSDSession:
        """Photoshop COM sessions cannot be cloned in memory."""
        raise NotImplementedError(
            "PhotoshopCOMSession does not support in-memory cloning."
        )

    def reset(self) -> None:
        """Reset the Photoshop document to its original template state."""
        self._doc.close(self._ps_api.SaveOptions.DoNotSaveChanges)
        self._doc = self._app.load(str(self._template_path))

    def close(self) -> None:
        """Close the Photoshop document and release resources."""
        if self._doc is not None:
            try:
                self._doc.close(self._ps_api.SaveOptions.DoNotSaveChanges)

            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.debug("Error closing Photoshop COM document: {0}", exc)

            finally:
                self._doc = None
