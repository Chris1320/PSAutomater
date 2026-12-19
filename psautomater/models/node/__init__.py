from dataclasses import dataclass
from enum import StrEnum


class NodePortType(StrEnum):
    """Typed data wires connecting node ports."""

    ROW = "row"
    IMAGE = "image"
    PSD_SESSION = "psd_session"


NODE_PORT_COLORS: dict[NodePortType, tuple[int, int, int]] = {
    NodePortType.ROW: (79, 195, 247),
    NodePortType.IMAGE: (255, 183, 77),
    NodePortType.PSD_SESSION: (186, 104, 200),
}


@dataclass(frozen=True)
class NodePortSpec:
    """Specification for an input or output port on a node."""

    name: str
    port_type: NodePortType
    label: str = ""
    optional: bool = False
