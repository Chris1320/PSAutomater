from dataclasses import dataclass


@dataclass(frozen=True)
class PipelineConnection:
    """Directed edge between an output port and an input port."""

    from_node: str
    from_port: str
    to_node: str
    to_port: str
