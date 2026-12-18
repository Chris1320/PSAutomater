from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, override

from psautomater.models.engine import EngineKind
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.category import NodeCategory
from psautomater.models.payload import RowPayload
from psautomater.services.node.base import BaseNode


class BaseRowInputNode(BaseNode, ABC):
    """Shared implementation for tabular input nodes emitting `RowPayload` wires."""

    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.INPUT
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    ENGINE_KIND: ClassVar[EngineKind | None] = None

    @override
    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="row", port_type=NodePortType.ROW, label="Row")]

    @override
    def provided_columns(self) -> list[str]:
        return self.get_columns()

    @abstractmethod
    def get_columns(self) -> list[str]:
        """Return available column names for `{column}` autocompletion."""

    @abstractmethod
    def load_rows(self, context: ExecutionContext) -> list[RowPayload]:
        """Load all records from the configured data source."""

    @override
    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        rows = self.load_rows(context)
        if not rows:
            return {"row": RowPayload(values={}, row_index=0)}

        index = context.row_index
        if context.is_preview:
            configured_preview = int(self.get_parameter("preview_row", 0))
            index = configured_preview if context.row_index == 0 else context.row_index

        clamped = max(0, min(len(rows) - 1, index))
        return {"row": rows[clamped]}
