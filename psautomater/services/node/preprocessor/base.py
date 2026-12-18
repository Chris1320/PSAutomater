from __future__ import annotations

from abc import ABC
from typing import ClassVar

from psautomater.models.engine import EngineKind
from psautomater.models.node.category import NodeCategory
from psautomater.services.node.base import BaseNode


class BasePreProcessor(BaseNode, ABC):
    """Public base class for pre-processor nodes.

    Users can create custom pre-processors by subclassing `BasePreProcessor`,
    defining `NODE_TYPE_ID`, `NODE_NAME`, `NODE_VERSION`, `input_ports()`,
    `output_ports()`, `parameter_specs()`, and `process()`.
    """

    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.PREPROCESSOR
    ENGINE_KIND: ClassVar[EngineKind | None] = None
    ICON_NAME: ClassVar[str] = "preprocessor_node"
