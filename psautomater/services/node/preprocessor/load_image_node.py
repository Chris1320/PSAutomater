from __future__ import annotations

from typing import Any, ClassVar

from PIL import Image, ImageOps

from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload, RowPayload
from psautomater.services.node.preprocessor.base import BasePreProcessor
from psautomater.services.template_expr import render_template
from psautomater.services.util import resolve_row_file_path


class LoadImageNode(BasePreProcessor):
    """Resolves an image filepath from a `RowPayload` column into an `ImagePayload`."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.preprocessor.load_image"
    NODE_NAME: ClassVar[str] = "Load Image from Column"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    DESCRIPTION: ClassVar[str] = (
        "Load an image referenced by a spreadsheet column or template path."
    )

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="path_template",
                label="Image Column / Path Template",
                kind=NodeParamKind.STRING,
                default="{photo}",
                description="Use {column_name} to read the image filepath from each row.",
            ),
        ]

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="row", port_type=NodePortType.ROW, label="Row")]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        row_payload: RowPayload | None = inputs.get("row")
        if row_payload is None:
            raise ValueError("Load Image from Column requires an incoming Row wire.")

        template = str(self.get_parameter("path_template", "")).strip()
        if not template:
            raise ValueError("Image column or path template is empty.")

        rendered_path = render_template(template, row_payload.template_values()).strip()
        if not rendered_path:
            raise ValueError(
                f"Template '{template}' resolved to an empty filepath on row {row_payload.row_index + 1}."
            )

        resolved = resolve_row_file_path(rendered_path, row_payload, context)
        if not resolved.is_file():
            raise FileNotFoundError(f"Image file not found: {resolved}")

        with Image.open(resolved) as raw_img:
            transposed = ImageOps.exif_transpose(raw_img)
            rgba_img = transposed.convert("RGBA")

        self.report(
            context,
            f"Loaded image '{resolved.name}' ({rgba_img.width}x{rgba_img.height}).",
        )
        return {
            "image": ImagePayload(
                image=rgba_img,
                source_name=resolved.name,
                metadata={"source_path": str(resolved)},
                row=row_payload,
            )
        }
