from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, ClassVar

from PIL import Image

from psautomater.models.engine import EngineKind
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload, PSDSessionPayload
from psautomater.services.util import format_version_tuple


class BaseNode(ABC):
    """Abstract base class for all nodes in a PSAutomater pipeline."""

    NODE_TYPE_ID: ClassVar[str] = ""
    NODE_NAME: ClassVar[str] = ""
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.PREPROCESSOR
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    ENGINE_KIND: ClassVar[EngineKind | None] = None
    ICON_NAME: ClassVar[str] = "processor_node"
    DESCRIPTION: ClassVar[str] = ""

    def __init__(
        self,
        node_id: str = "",
        name: str | None = None,
        enabled: bool = True,
        pos: tuple[float, float] = (0.0, 0.0),
        parameters: Mapping[str, Any] | None = None,
    ) -> None:
        """
        Args:
            node_id: Unique identifier for this node instance.
            name: Optional display name for this node instance.
            enabled: Whether this node is enabled for processing.
            pos: Optional (x, y) position for this node in the UI graph.
            parameters: Optional mapping of parameter names to initial values.
        """

        self.node_id: str = node_id
        self.name: str = name or self.NODE_NAME
        self.enabled: bool = enabled
        self.pos: tuple[float, float] = (float(pos[0]), float(pos[1]))
        self._specs_by_name: dict[str, NodeParameterSpec] = {
            spec.name: spec for spec in self.parameter_specs()
        }
        self.parameters: dict[str, Any] = {
            spec.name: (
                dict(spec.default) if isinstance(spec.default, dict) else spec.default
            )
            for spec in self.parameter_specs()
        }
        if parameters:
            for key, value in parameters.items():
                self.set_parameter(key, value)

    @classmethod
    def version_str(cls) -> str:
        """Return this node class's semantic version string."""
        return format_version_tuple(cls.NODE_VERSION)

    def parameter_specs(self) -> list[NodeParameterSpec]:
        """Return the declarative parameter definitions for this node."""
        return []

    def input_ports(self) -> list[NodePortSpec]:
        """Return the active input ports on this node."""
        return []

    def output_ports(self) -> list[NodePortSpec]:
        """Return the active output ports on this node."""
        return []

    def provided_columns(self) -> list[str]:
        """Return column names supplied or derived by this node for template autocomplete."""
        return []

    def get_parameter(self, name: str, default: Any = None) -> Any:
        """Return the current value of parameter `name`."""
        return self.parameters.get(name, default)

    def set_parameter(self, name: str, value: Any) -> None:
        """Update parameter `name` with type coercion for known specs."""
        spec = self._specs_by_name.get(name)
        if spec is not None and value is not None:
            if spec.kind == NodeParamKind.INT:
                value = int(value)

            elif spec.kind == NodeParamKind.FLOAT:
                value = float(value)

            elif spec.kind == NodeParamKind.BOOL:
                value = bool(value)

            elif spec.kind in (
                NodeParamKind.STRING,
                NodeParamKind.MULTILINE,
                NodeParamKind.FILE_OPEN,
                NodeParamKind.DIR_PATH,
                NodeParamKind.CHOICE,
            ):
                value = str(value)

            elif spec.kind == NodeParamKind.JSON_DICT and isinstance(value, Mapping):
                value = dict(value)

        self.parameters[name] = value

    def report(self, context: ExecutionContext, message: str) -> None:
        """Emit a status or diagnostic report message for the UI log window."""
        if context.report_callback is not None:
            context.report_callback(self.node_id, message)

    def passthrough(self, inputs: dict[str, Any]) -> dict[str, Any]:
        """Forward compatible inputs unchanged when this node is disabled."""
        outputs: dict[str, Any] = {}
        in_by_type: dict[NodePortType, Any] = {}
        for in_spec in self.input_ports():
            if in_spec.name in inputs and in_spec.port_type not in in_by_type:
                in_by_type[in_spec.port_type] = inputs[in_spec.name]

        for out_spec in self.output_ports():
            if out_spec.port_type in in_by_type:
                outputs[out_spec.name] = in_by_type[out_spec.port_type]

        return outputs

    @abstractmethod
    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        """Execute this node's operation on `inputs` and return port outputs."""

    def render_preview(
        self,
        outputs: dict[str, Any],
        inputs: dict[str, Any],
        context: ExecutionContext,  # pylint: disable=unused-argument
    ) -> Image.Image | None:
        """Extract or render a PIL preview image representing this node's output."""
        for payload in list(outputs.values()) + list(inputs.values()):
            if isinstance(payload, ImagePayload):
                return payload.image.copy()

            if isinstance(payload, PSDSessionPayload):
                return payload.session.render_preview()

        return None

    def teardown(self) -> None:
        """Release any resources or cached sessions held by this node."""
