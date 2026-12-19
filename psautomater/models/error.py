from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from psautomater.models.payload import RowValue


@dataclass
class NodeFailureRecord:
    """Contains failure details when a node raises an exception on an input row."""

    node_id: str
    node_name: str
    row_index: int
    row_data: dict[str, RowValue]
    error_message: str
    stack_trace: str
    timestamp: str


class NodeErrorPolicy(StrEnum):
    """Batch error handling policies."""

    SKIP_ROW = "skip_row"
    ABORT = "abort"


NODE_ERROR_POLICY_LABELS: dict[NodeErrorPolicy, str] = {
    NodeErrorPolicy.SKIP_ROW: "Skip failed row and continue",
    NodeErrorPolicy.ABORT: "Abort batch on first error",
}
