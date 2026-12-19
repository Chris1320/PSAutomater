from __future__ import annotations

from psautomater.models.engine import EngineKind
from psautomater.models.node.category import NodeCategory
from psautomater.services.node.base import BaseNode
from psautomater.services.node.input import PSDTemplateNode, SpreadsheetNode
from psautomater.services.node.output import SaveFileNode
from psautomater.services.node.preprocessor.base import BasePreProcessor
from psautomater.services.node.preprocessor.brightness_normalize_node import (
    BrightnessNormalizeNode,
)
from psautomater.services.node.preprocessor.face_crop_node import FaceCropNode
from psautomater.services.node.preprocessor.format_row_node import FormatRowNode
from psautomater.services.node.preprocessor.load_image_node import LoadImageNode
from psautomater.services.node.preprocessor.photoshop_remove_background_node import (
    PhotoshopRemoveBackgroundNode,
)
from psautomater.services.node.preprocessor.remove_background_node import (
    RemoveBackgroundNode,
)
from psautomater.services.node.preprocessor.resize_image_node import ResizeImageNode
from psautomater.services.node.processor import (
    LayerMapperNode,
    LayerVisibilityNode,
    ReplaceImageNode,
    ReplaceTextNode,
)


class NodeRegistry:
    """Catalog of built-in nodes and user-defined `BasePreProcessor` subclasses."""

    def __init__(self) -> None:
        self._nodes: dict[str, type[BaseNode]] = {}

    def register_builtin(self, node_cls: type[BaseNode]) -> None:
        """Register a built-in node class in any of the four pipeline categories."""

        if not node_cls.NODE_TYPE_ID:
            raise ValueError(f"Node class {node_cls.__name__} is missing NODE_TYPE_ID.")

        if node_cls.NODE_TYPE_ID in self._nodes:
            raise ValueError(f"Duplicate NODE_TYPE_ID '{node_cls.NODE_TYPE_ID}'.")

        self._nodes[node_cls.NODE_TYPE_ID] = node_cls

    def register_preprocessor(self, node_cls: type[BasePreProcessor]) -> None:
        """Register a custom `BasePreProcessor` subclass.

        Args:
            node_cls: The custom `BasePreProcessor` subclass to register.
        """

        if not isinstance(node_cls, type) or not issubclass(node_cls, BasePreProcessor):
            raise TypeError("Custom nodes must subclass BasePreProcessor.")

        if node_cls.NODE_CATEGORY != NodeCategory.PREPROCESSOR:
            raise ValueError(
                "Custom nodes are only allowed in the Pre-processor category."
            )

        if node_cls.ENGINE_KIND is not None:
            raise ValueError(
                "Custom pre-processor nodes must be engine-independent (ENGINE_KIND = None)."
            )

        self.register_builtin(node_cls)

    def get(self, type_id: str) -> type[BaseNode]:
        """Return the registered node class for `type_id`."""
        if type_id not in self._nodes:
            raise KeyError(f"Unregistered node type_id '{type_id}'.")

        return self._nodes[type_id]

    def all_classes(self) -> list[type[BaseNode]]:
        """Return all registered node classes."""
        return list(self._nodes.values())

    def nodes_for_engine(
        self, engine: EngineKind, category: NodeCategory | None = None
    ) -> list[type[BaseNode]]:
        """Return registered node classes compatible with `engine`."""

        matched = [
            cls
            for cls in self._nodes.values()
            if cls.ENGINE_KIND in (None, engine)
            and (category is None or cls.NODE_CATEGORY == category)
        ]
        return matched

    @staticmethod
    def starter_type_ids() -> tuple[str, str, str, str]:
        """Return `(spreadsheet_id, template_id, mapper_id, save_id)` for a new pipeline."""
        return (
            SpreadsheetNode.NODE_TYPE_ID,
            PSDTemplateNode.NODE_TYPE_ID,
            LayerMapperNode.NODE_TYPE_ID,
            SaveFileNode.NODE_TYPE_ID,
        )


def create_default_registry() -> NodeRegistry:
    """Create a fresh `NodeRegistry` populated with all built-in v1.0.0 nodes."""

    registry = NodeRegistry()
    builtin_classes: tuple[type[BaseNode], ...] = (
        SpreadsheetNode,
        PSDTemplateNode,
        LoadImageNode,
        FaceCropNode,
        BrightnessNormalizeNode,
        RemoveBackgroundNode,
        PhotoshopRemoveBackgroundNode,
        ResizeImageNode,
        FormatRowNode,
        LayerMapperNode,
        ReplaceTextNode,
        ReplaceImageNode,
        LayerVisibilityNode,
        SaveFileNode,
    )
    for cls in builtin_classes:
        registry.register_builtin(cls)

    return registry
