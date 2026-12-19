from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from psautomater.models.node import NodePortSpec
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec
from psautomater.models.psd import PSDLayerSummary


@dataclass(frozen=True)
class NodePaletteItem:
    """Display metadata describing a node entry in the palette tree."""

    type_id: str
    name: str
    category: NodeCategory
    description: str
    version_str: str
    icon_name: str


@dataclass(frozen=True)
class NodeInspectorState:
    """Snapshot displayed in the selected-node sidebar inspector."""

    node_id: str
    name: str
    category: NodeCategory
    version_str: str
    enabled: bool
    failure_count: int = 0
    can_delete: bool = True


@dataclass(frozen=True)
class NodeTypeDescriptor:
    """Canvas visual registration metadata derived from a domain node class."""

    type_id: str
    name: str
    category: NodeCategory
    input_ports: tuple[NodePortSpec, ...]
    output_ports: tuple[NodePortSpec, ...]


@dataclass(frozen=True)
class NodeVisualState:
    """State required to render or synchronize a node on the canvas."""

    node_id: str
    type_id: str
    name: str
    category: NodeCategory
    enabled: bool
    pos: tuple[float, float]
    icon_name: str
    input_ports: tuple[NodePortSpec, ...]
    has_error: bool = False


@dataclass(frozen=True)
class NodeConfigSnapshot:
    """Immutable snapshot passed to configuration dialogs."""

    node_id: str
    type_id: str
    version_str: str
    name: str
    enabled: bool
    description: str
    parameter_specs: tuple[NodeParameterSpec, ...]
    parameters: dict[str, Any]


@dataclass(frozen=True)
class NodeConfigUpdate:
    """Validated form changes returned by configuration dialogs."""

    name: str
    enabled: bool
    parameters: dict[str, Any]


@dataclass(frozen=True)
class LayerMapperContext:
    """Preloaded PSD metadata and upstream column names for `LayerMapperDialog`."""

    template_name: str | None
    columns: tuple[str, ...]
    layers: tuple[PSDLayerSummary, ...]
