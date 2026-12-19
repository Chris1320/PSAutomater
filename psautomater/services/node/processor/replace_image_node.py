from __future__ import annotations

from typing import Any, ClassVar, override

from psautomater.models.engine import EngineKind, ImageFitMode
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload, PSDSessionPayload
from psautomater.services.node.base import BaseNode
from psautomater.services.template_expr import render_template
from psautomater.services.util import (
    parse_fit_mode,
    resolve_row_file_path,
    resolve_row_payload,
)


class ReplaceImageNode(BaseNode):
    """Single-layer image replacement processor node."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.processor.replace_image"
    NODE_NAME: ClassVar[str] = "Replace Image Layer"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.PROCESSOR
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    ENGINE_KIND: ClassVar[EngineKind | None] = None
    ICON_NAME: ClassVar[str] = "processor_node"
    DESCRIPTION: ClassVar[str] = (
        "Replace a PixelLayer or Smart Object from an Image wire or filepath template."
    )

    @override
    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="layer_name",
                label="Target Image Layer Name",
                kind=NodeParamKind.STRING,
                default="",
            ),
            NodeParameterSpec(
                name="image_path_template",
                label="Fallback Image Path Template",
                kind=NodeParamKind.STRING,
                default="",
                description="Used when no incoming Image wire is connected.",
            ),
            NodeParameterSpec(
                name="preserve_bounds",
                label="Preserve Original Layer Bounds",
                kind=NodeParamKind.BOOL,
                default=True,
            ),
            NodeParameterSpec(
                name="fit_mode",
                label="Image Fit Mode",
                kind=NodeParamKind.CHOICE,
                default=ImageFitMode.FIT.value,
                choices=tuple(mode.value for mode in ImageFitMode),
                description="Fitting mode for replacement image: fit, stretch, or none.",
            ),
        ]

    @override
    def input_ports(self) -> list[NodePortSpec]:
        return [
            NodePortSpec(name="psd", port_type=NodePortType.PSD_SESSION, label="PSD"),
            NodePortSpec(
                name="image", port_type=NodePortType.IMAGE, label="Image", optional=True
            ),
            NodePortSpec(
                name="row", port_type=NodePortType.ROW, label="Row", optional=True
            ),
        ]

    @override
    def output_ports(self) -> list[NodePortSpec]:
        return [
            NodePortSpec(name="psd", port_type=NodePortType.PSD_SESSION, label="PSD")
        ]

    @override
    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        psd_payload: PSDSessionPayload | None = inputs.get("psd")
        if psd_payload is None:
            raise ValueError(f"{self.name} requires an incoming PSD wire.")

        layer_name = str(self.get_parameter("layer_name", "")).strip()
        if not layer_name:
            raise ValueError("Target image layer name is empty.")

        preserve_bounds = bool(self.get_parameter("preserve_bounds", True))
        fit_mode = parse_fit_mode(
            str(self.get_parameter("fit_mode", ImageFitMode.FIT.value))
        )
        image_payload: ImagePayload | None = inputs.get("image")
        row_payload = resolve_row_payload(inputs)

        if image_payload is not None:
            psd_payload.session.replace_image(
                layer_name,
                image_payload.image,
                preserve_bounds=preserve_bounds,
                fit_mode=fit_mode,
            )
            self.report(
                context,
                f"Replaced layer '{layer_name}' from Image wire '{image_payload.source_name}'.",
            )
            return {"psd": psd_payload}

        row_values = row_payload.template_values() if row_payload is not None else {}
        path_template = str(self.get_parameter("image_path_template", "")).strip()
        if not path_template:
            raise ValueError(
                f"{self.name} has neither an incoming Image wire nor an image path template."
            )

        rendered_path = render_template(path_template, row_values).strip()
        resolved = resolve_row_file_path(rendered_path, row_payload, context)
        psd_payload.session.replace_image(
            layer_name,
            resolved,
            preserve_bounds=preserve_bounds,
            fit_mode=fit_mode,
        )
        self.report(context, f"Replaced layer '{layer_name}' with '{resolved.name}'.")
        return {"psd": psd_payload}
