from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, ClassVar, override

from PIL import Image

from psautomater.exceptions import UnsupportedEngineError
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec
from psautomater.models.payload import ImagePayload
from psautomater.services.node.preprocessor.base import BasePreProcessor


class PhotoshopRemoveBackgroundNode(BasePreProcessor):
    """Removes image backgrounds using Adobe Photoshop's native COM action (Windows only)."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.preprocessor.remove_background_photoshop"
    NODE_NAME: ClassVar[str] = "Photoshop: Remove Background"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    DESCRIPTION: ClassVar[str] = (
        "Cut out foreground subjects using Adobe Photoshop's native Remove Background "
        "via COM (Windows only)."
    )

    @override
    def parameter_specs(self) -> list[NodeParameterSpec]:
        return []

    @override
    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    @override
    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    @staticmethod
    def _remove_with_photoshop_com(rgba_img: Image.Image) -> Image.Image:
        if sys.platform != "win32":
            raise UnsupportedEngineError(
                "Photoshop COM background removal is only available on Windows."
            )

        import photoshop.api as ps_api  # pylint: disable=import-outside-toplevel

        token = uuid.uuid4().hex
        temp_dir = Path(tempfile.gettempdir())
        temp_in = temp_dir / f"psautomater_rmbg_in_{token}.png"
        temp_out = temp_dir / f"psautomater_rmbg_out_{token}.png"

        try:
            rgba_img.save(str(temp_in), format="PNG")
            app = ps_api.Application()
            try:
                app.displayDialogs = ps_api.DialogModes.DisplayNoDialogs
            except Exception:  # pylint: disable=broad-exception-caught
                pass

            try:
                prev_doc = getattr(app, "activeDocument", None)
            except Exception:  # pylint: disable=broad-exception-caught
                prev_doc = None

            doc = app.load(str(temp_in))
            try:
                try:
                    active_layer = getattr(doc, "activeLayer", None)
                    if active_layer is not None and getattr(
                        active_layer, "isBackgroundLayer", False
                    ):
                        active_layer.isBackgroundLayer = False
                except Exception:  # pylint: disable=broad-exception-caught
                    pass

                app.executeAction(
                    app.stringIDToTypeID("removeBackground"),
                    ps_api.ActionDescriptor(),
                    ps_api.DialogModes.DisplayNoDialogs,
                )
                doc.saveAs(str(temp_out), ps_api.PNGSaveOptions(), asCopy=True)
            finally:
                try:
                    doc.close(ps_api.SaveOptions.DoNotSaveChanges)
                except Exception:  # pylint: disable=broad-exception-caught
                    pass
                if prev_doc is not None:
                    try:
                        app.activeDocument = prev_doc
                    except Exception:  # pylint: disable=broad-exception-caught
                        pass

            with (
                temp_out.open("rb") as file_handle,
                Image.open(file_handle) as saved_img,
            ):
                return saved_img.convert("RGBA")
        finally:
            for path in (temp_in, temp_out):
                if path.exists():
                    try:
                        os.remove(path)
                    except OSError:
                        pass

    @override
    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        payload: ImagePayload | None = inputs.get("image")
        if payload is None:
            raise ValueError(
                "Remove Background (Photoshop) requires an incoming Image wire."
            )

        rgba_img = payload.image.convert("RGBA")
        if context.is_preview:
            self.report(
                context,
                "[Preview] Photoshop COM background removal is skipped in preview; use 'Process One' to test with Photoshop.",
            )
            result_img = rgba_img
        else:
            result_img = self._remove_with_photoshop_com(rgba_img)
            self.report(
                context,
                f"Removed background on '{payload.source_name}' using Photoshop COM.",
            )

        return {
            "image": ImagePayload(
                image=result_img,
                source_name=payload.source_name,
                metadata=dict(payload.metadata),
                row=payload.row,
            )
        }
