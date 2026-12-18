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


class ReplaceTextNode(BaseNode):
    """Single-layer text replacement processor node."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.processor.replace_text"
    NODE_NAME: ClassVar[str] = "Replace Text Layer"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.PROCESSOR
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    ENGINE_KIND: ClassVar[EngineKind | None] = None
    ICON_NAME: ClassVar[str] = "processor_node"
    DESCRIPTION: ClassVar[str] = (
        "Replace text on a single TypeLayer using a {column} template."
    )

    @override
    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="layer_name",
                label="Target Text Layer Name",
                kind=NodeParamKind.STRING,
                default="",
            ),
            NodeParameterSpec(
                name="text_template",
                label="Replacement Text Template",
                kind=NodeParamKind.MULTILINE,
                default="",
                description="Supports {column_name} placeholders from connected Row data.",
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
            raise ValueError("Target text layer name is empty.")

        row_payload = resolve_row_payload(inputs)
        row_values = row_payload.template_values() if row_payload is not None else {}
        rendered = render_template(self.get_parameter("text_template", ""), row_values)

        psd_payload.session.replace_text(layer_name, rendered)
        self.report(context, f"Replaced text on layer '{layer_name}'.")
        return {"psd": psd_payload}
