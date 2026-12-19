from __future__ import annotations

from typing import Any, ClassVar, override

from psautomater.models.engine import EngineKind
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import PSDSessionPayload
from psautomater.services.node.base import BaseNode
from psautomater.services.template_expr import render_template
from psautomater.services.util import resolve_row_payload


class LayerVisibilityNode(BaseNode):
    """Updates layer visibility and opacity."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.processor.layer_visibility"
    NODE_NAME: ClassVar[str] = "Layer Visibility & Opacity"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.PROCESSOR
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    ENGINE_KIND: ClassVar[EngineKind | None] = None
    ICON_NAME: ClassVar[str] = "processor_node"
    DESCRIPTION: ClassVar[str] = (
        "Control layer visibility and opacity on a PSD document."
    )

    @override
    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="layer_name",
                label="Target Layer Name",
                kind=NodeParamKind.STRING,
                default="",
            ),
            NodeParameterSpec(
                name="visible_template",
                label="Visibility ('true'/'false' or {column})",
                kind=NodeParamKind.STRING,
                default="true",
            ),
            NodeParameterSpec(
                name="opacity_percent",
                label="Opacity (%)",
                kind=NodeParamKind.FLOAT,
                default=100.0,
                min_value=0.0,
                max_value=100.0,
            ),
        ]

    @override
    def input_ports(self) -> list[NodePortSpec]:
        return [
            NodePortSpec(name="psd", port_type=NodePortType.PSD_SESSION, label="PSD"),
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
            raise ValueError("Target layer name is empty.")

        row_payload = resolve_row_payload(inputs)
        row_values = row_payload.template_values() if row_payload is not None else {}
        vis_raw = (
            render_template(self.get_parameter("visible_template", "true"), row_values)
            .strip()
            .lower()
        )
        visible = vis_raw not in ("false", "0", "no", "off", "hidden", "")
        opacity = float(self.get_parameter("opacity_percent", 100.0))

        psd_payload.session.set_visibility_and_opacity(
            layer_name, visible=visible, opacity_percent=opacity
        )
        self.report(
            context,
            f"Set layer '{layer_name}' visible={visible}, opacity={opacity:.1f}%.",
        )
        return {"psd": psd_payload}
