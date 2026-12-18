from __future__ import annotations

from typing import Any, ClassVar

from PIL import Image, ImageOps

from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload
from psautomater.services.node.preprocessor.base import BasePreProcessor


class ResizeImageNode(BasePreProcessor):
    """Resizes images using fit, fill, or stretch aspect handling."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.preprocessor.resize_image"
    NODE_NAME: ClassVar[str] = "Resize Image"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    DESCRIPTION: ClassVar[str] = "Resize images with Lanczos resampling."

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="width",
                label="Target Width (px)",
                kind=NodeParamKind.INT,
                default=1024,
                min_value=1,
                max_value=16384,
            ),
            NodeParameterSpec(
                name="height",
                label="Target Height (px)",
                kind=NodeParamKind.INT,
                default=1024,
                min_value=1,
                max_value=16384,
            ),
            NodeParameterSpec(
                name="mode",
                label="Aspect Ratio Mode",
                kind=NodeParamKind.CHOICE,
                default="fit",
                choices=("fit", "fill", "stretch"),
            ),
        ]

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        payload: ImagePayload | None = inputs.get("image")
        if payload is None:
            raise ValueError("Resize Image requires an incoming Image wire.")

        width = max(1, int(self.get_parameter("width", 1024)))
        height = max(1, int(self.get_parameter("height", 1024)))
        mode = str(self.get_parameter("mode", "fit"))
        src = payload.image.convert("RGBA")

        if mode == "stretch":
            resized = src.resize((width, height), Image.Resampling.LANCZOS)
        elif mode == "fill":
            resized = ImageOps.fit(
                src, (width, height), method=Image.Resampling.LANCZOS
            )
        else:
            contained = ImageOps.contain(
                src, (width, height), method=Image.Resampling.LANCZOS
            )
            resized = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            offset_x = (width - contained.width) // 2
            offset_y = (height - contained.height) // 2
            resized.paste(contained, (offset_x, offset_y))

        self.report(
            context,
            f"Resized '{payload.source_name}' to {width}x{height} ({mode}).",
        )
        return {
            "image": ImagePayload(
                image=resized,
                source_name=payload.source_name,
                metadata=dict(payload.metadata),
                row=payload.row,
            )
        }
