from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from loguru import logger
from PySide6 import QtCore

from psautomater.exceptions import PipelineValidationError
from psautomater.models.engine import EngineKind
from psautomater.models.error import NodeErrorPolicy
from psautomater.models.ui import (
    NodeConfigSnapshot,
    NodeConfigUpdate,
    NodeInspectorState,
    NodePaletteItem,
    NodeTypeDescriptor,
    NodeVisualState,
)
from psautomater.services.backends import inspect_psd_layers
from psautomater.services.node.base import BaseNode
from psautomater.services.node.input import BaseRowInputNode
from psautomater.services.node.registry import NodeRegistry
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.views.pipeline_canvas import PipelineCanvasView


class GraphController(QtCore.QObject):
    """Coordinates `PipelineGraph` domain state with `PipelineCanvasView`."""

    selection_changed = QtCore.Signal(object)
    node_double_clicked = QtCore.Signal(str)
    graph_mutated = QtCore.Signal()
    validation_warning = QtCore.Signal(str)
    delete_requested = QtCore.Signal(list)

    def __init__(
        self,
        canvas: PipelineCanvasView,
        registry: NodeRegistry,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.registry = registry
        self.pipeline: PipelineGraph = PipelineGraph(engine=EngineKind.PSDTOOLS)
        self._error_nodes: set[str] = set()

        self._register_all_node_types()
        self._wire_canvas_signals()

    @staticmethod
    def _descriptor_for_class(domain_cls: type[BaseNode]) -> NodeTypeDescriptor:
        temp_domain = domain_cls()
        return NodeTypeDescriptor(
            type_id=domain_cls.NODE_TYPE_ID,
            name=domain_cls.NODE_NAME,
            category=domain_cls.NODE_CATEGORY,
            input_ports=tuple(temp_domain.input_ports()),
            output_ports=tuple(temp_domain.output_ports()),
        )

    def _register_all_node_types(self) -> None:
        for domain_cls in self.registry.all_classes():
            self.canvas.register_node_type(self._descriptor_for_class(domain_cls))

    def _wire_canvas_signals(self) -> None:
        _ = self.canvas.node_selected.connect(self.selection_changed.emit)
        _ = self.canvas.node_double_clicked.connect(self.node_double_clicked.emit)
        _ = self.canvas.connection_requested.connect(self._handle_connection_requested)
        _ = self.canvas.disconnection_requested.connect(
            self._handle_disconnection_requested
        )
        _ = self.canvas.nodes_deleted.connect(self._handle_nodes_deleted)
        _ = self.canvas.delete_requested.connect(self.delete_requested.emit)

    def _to_visual_state(self, node: BaseNode) -> NodeVisualState:
        return NodeVisualState(
            node_id=node.node_id,
            type_id=node.NODE_TYPE_ID,
            name=node.name,
            category=node.NODE_CATEGORY,
            enabled=node.enabled,
            pos=node.pos,
            icon_name=node.ICON_NAME,
            input_ports=tuple(node.input_ports()),
            has_error=node.node_id in self._error_nodes,
        )

    def load_graph(self, graph: PipelineGraph) -> None:
        """Replace the active domain graph and synchronize the canvas view."""
        self.pipeline.teardown()
        self._error_nodes.clear()
        self.pipeline = graph
        self.canvas.clear()

        for domain_node in self.pipeline.nodes.values():
            self.canvas.register_node_type(
                self._descriptor_for_class(type(domain_node))
            )
            self.canvas.add_node(self._to_visual_state(domain_node))

        for conn in list(self.pipeline.connections):
            self.canvas.add_connection(
                conn.from_node, conn.from_port, conn.to_node, conn.to_port
            )

    def create_starter_pipeline(self, engine: EngineKind) -> PipelineGraph:
        """Reset to a starter four-node pipeline for `engine`."""
        graph = PipelineGraph(engine=engine)
        self.load_graph(graph)

        sheet_t, tmpl_t, mapper_t, save_t = self.registry.starter_type_ids()
        sheet_node = self.add_node(sheet_t, pos=(-380.0, -140.0))
        tmpl_node = self.add_node(tmpl_t, pos=(-380.0, 120.0))
        mapper_node = self.add_node(mapper_t, pos=(40.0, 0.0))
        save_node = self.add_node(save_t, pos=(460.0, 0.0))

        self.connect_nodes(sheet_node.node_id, "row", mapper_node.node_id, "row")
        self.connect_nodes(tmpl_node.node_id, "psd", mapper_node.node_id, "psd")
        self.connect_nodes(mapper_node.node_id, "psd", save_node.node_id, "psd")
        self.connect_nodes(sheet_node.node_id, "row", save_node.node_id, "row")
        return self.pipeline

    def add_node(
        self,
        type_id: str,
        pos: tuple[float, float] = (0.0, 0.0),
        name: str | None = None,
    ) -> BaseNode:
        """Instantiate a domain node and render it on the canvas."""
        domain_cls = self.registry.get(type_id)
        self.canvas.register_node_type(self._descriptor_for_class(domain_cls))
        domain_node = domain_cls(name=name, pos=pos)
        _ = self.pipeline.add_node(domain_node)
        self.canvas.add_node(self._to_visual_state(domain_node))
        self.graph_mutated.emit()
        return domain_node

    def is_node_deletable(self, node_id: str) -> bool:
        """Return False when `node_id` is the sole instance of a starter node type."""
        node = self.pipeline.nodes.get(node_id)
        if node is None:
            return False

        if node.NODE_TYPE_ID not in self.registry.starter_type_ids():
            return True

        same_type_count = sum(
            1
            for existing in self.pipeline.nodes.values()
            if existing.NODE_TYPE_ID == node.NODE_TYPE_ID
        )
        return same_type_count > 1

    def remove_node(self, node_id: str) -> BaseNode | None:
        """Remove `node_id` from both the canvas and the domain `PipelineGraph`."""
        if not self.is_node_deletable(node_id):
            return None

        node = self.pipeline.nodes.get(node_id)
        if node is None:
            return None

        self._error_nodes.discard(node_id)
        _ = self.canvas.remove_node(node_id)
        self.pipeline.remove_node(node_id)
        self.graph_mutated.emit()
        return node

    def connect_nodes(
        self, from_id: str, from_port: str, to_id: str, to_port: str
    ) -> None:
        """Create a domain connection and mirror it onto the canvas."""
        _ = self.pipeline.connect(from_id, from_port, to_id, to_port)
        self.canvas.add_connection(from_id, from_port, to_id, to_port)

    def update_node_metadata(
        self, node_id: str, name: str, enabled: bool
    ) -> BaseNode | None:
        """Apply quick-inspector name/enabled edits and refresh the canvas node."""
        node = self.pipeline.nodes.get(node_id)
        if node is None:
            return None
        if name:
            node.name = name
        node.enabled = enabled
        self.canvas.update_node(self._to_visual_state(node))
        self.graph_mutated.emit()
        return node

    def apply_node_config(
        self, node_id: str, update: NodeConfigUpdate
    ) -> BaseNode | None:
        """Apply `NodeConfigUpdate` from a dialog to `node_id` and sync ports."""
        node = self.pipeline.nodes.get(node_id)
        if node is None:
            return None
        if update.name:
            node.name = update.name
        node.enabled = update.enabled
        for key, value in update.parameters.items():
            node.set_parameter(key, value)
        self.canvas.update_node(self._to_visual_state(node))
        self.pipeline.prune_invalid_connections()
        self.graph_mutated.emit()
        return node

    def sync_positions_from_canvas(self) -> None:
        """Copy visual coordinates from `PipelineCanvasView` into `PipelineGraph`."""
        for node_id, pos in self.canvas.node_positions().items():
            if node_id in self.pipeline.nodes:
                self.pipeline.nodes[node_id].pos = pos

    def set_engine(self, engine: EngineKind) -> None:
        """Switch the underlying `PipelineGraph` engine."""
        self.pipeline.set_engine(engine)

    def set_error_policy(self, policy: NodeErrorPolicy) -> None:
        """Update the error policy on `PipelineGraph`."""
        self.pipeline.error_policy = policy

    def mark_node_error(self, node_id: str, has_error: bool = True) -> None:
        """Highlight or clear error styling on a node."""
        if has_error:
            self._error_nodes.add(node_id)
        else:
            self._error_nodes.discard(node_id)
        node = self.pipeline.nodes.get(node_id)
        if node is not None:
            self.canvas.update_node(self._to_visual_state(node))

    def clear_error_highlights(self) -> None:
        """Clear error styling across all nodes."""
        previous = list(self._error_nodes)
        self._error_nodes.clear()
        for node_id in previous:
            node = self.pipeline.nodes.get(node_id)
            if node is not None:
                self.canvas.update_node(self._to_visual_state(node))

    def selected_node_id(self) -> str | None:
        """Return the currently selected node ID on the canvas."""
        return self.canvas.selected_node_id()

    def get_node(self, node_id: str) -> BaseNode | None:
        """Return the domain node for `node_id`, if present."""
        return self.pipeline.nodes.get(node_id)

    def node_names(self) -> dict[str, str]:
        """Return `{node_id: name}` across all nodes in the pipeline."""
        return {nid: node.name for nid, node in self.pipeline.nodes.items()}

    def palette_items_for_engine(self, engine: EngineKind) -> list[NodePaletteItem]:
        """Build `NodePaletteItem` entries compatible with `engine`."""
        return [
            NodePaletteItem(
                type_id=cls.NODE_TYPE_ID,
                name=cls.NODE_NAME,
                category=cls.NODE_CATEGORY,
                description=cls.DESCRIPTION,
                version_str=cls.version_str(),
                icon_name=cls.ICON_NAME,
            )
            for cls in self.registry.nodes_for_engine(engine)
        ]

    def build_inspector_state(
        self, node_id: str | None, failure_count: int = 0
    ) -> NodeInspectorState | None:
        """Create an immutable inspector snapshot for `node_id`, or `None`."""
        if node_id is None:
            return None
        node = self.pipeline.nodes.get(node_id)
        if node is None:
            return None
        return NodeInspectorState(
            node_id=node.node_id,
            name=node.name,
            category=node.NODE_CATEGORY,
            version_str=node.version_str(),
            enabled=node.enabled,
            failure_count=failure_count,
            can_delete=self.is_node_deletable(node.node_id),
        )

    def build_config_snapshot(self, node_id: str) -> NodeConfigSnapshot | None:
        """Create an immutable configuration snapshot for `node_id`."""
        node = self.pipeline.nodes.get(node_id)
        if node is None:
            return None
        return NodeConfigSnapshot(
            node_id=node.node_id,
            type_id=node.NODE_TYPE_ID,
            version_str=node.version_str(),
            name=node.name,
            enabled=node.enabled,
            description=node.DESCRIPTION,
            parameter_specs=tuple(node.parameter_specs()),
            parameters=copy.deepcopy(node.parameters),
        )

    def discover_upstream_template_path(self, node_id: str) -> Path | None:
        """Walk upstream ancestors of `node_id` to locate a configured PSD template."""
        for anc_id in self.pipeline.upstream_subgraph(node_id):
            anc = self.pipeline.nodes[anc_id]
            raw = anc.get_parameter("template_path", "")
            if raw:
                candidate = Path(str(raw))
                if candidate.is_file():
                    return candidate.resolve()
        return None

    def discover_upstream_columns(self, node_id: str) -> list[str]:
        """Collect available `{column}` names from upstream nodes."""
        cols: list[str] = []
        for anc_id in self.pipeline.upstream_subgraph(node_id):
            cols.extend(self.pipeline.nodes[anc_id].provided_columns())
        cols.extend(["row_index", "row_number"])
        return list(dict.fromkeys(cols))

    def discover_layer_suggestions(self, node_id: str) -> list[str]:
        """Return PSD layer names reachable upstream (or anywhere in the graph)."""
        tpl_path = self.discover_upstream_template_path(node_id)
        if tpl_path is None:
            for candidate in self.pipeline.nodes.values():
                raw = candidate.get_parameter("template_path", "")
                if raw and Path(str(raw)).is_file():
                    tpl_path = Path(str(raw)).resolve()
                    break
        if tpl_path is None:
            return []
        try:
            return [item.name for item in inspect_psd_layers(tpl_path)]
        except Exception:  # pylint: disable=broad-exception-caught
            return []

    def get_preview_row_from_inputs(self) -> int | None:
        """Return `preview_row` from the first active `BaseRowInputNode`, if any."""
        for node in self.pipeline.nodes.values():
            if isinstance(node, BaseRowInputNode):
                return int(node.get_parameter("preview_row", 0))
        return None

    def set_preview_row_on_inputs(self, row_idx: int) -> None:
        """Propagate `row_idx` to every `BaseRowInputNode` in the graph."""
        for node in self.pipeline.nodes.values():
            if isinstance(node, BaseRowInputNode):
                node.set_parameter("preview_row", int(row_idx))

    def teardown(self) -> None:
        """Release resources held by nodes in the active `PipelineGraph`."""
        self.pipeline.teardown()

    def _handle_connection_requested(
        self, from_id: str, from_port: str, to_id: str, to_port: str
    ) -> None:
        try:
            _ = self.pipeline.connect(from_id, from_port, to_id, to_port)
            self.graph_mutated.emit()
        except PipelineValidationError as exc:
            logger.warning("Rejected invalid wire connection: {0}", exc)
            self.canvas.remove_connection(from_id, from_port, to_id, to_port)
            self.validation_warning.emit(str(exc))

    def _handle_disconnection_requested(
        self, from_id: str, from_port: str, to_id: str, to_port: str
    ) -> None:
        self.pipeline.disconnect(from_id, from_port, to_id, to_port)
        self.graph_mutated.emit()

    def _handle_nodes_deleted(self, domain_ids: list[Any]) -> None:
        for raw_id in domain_ids:
            domain_id = str(raw_id)
            self._error_nodes.discard(domain_id)
            self.pipeline.remove_node(domain_id)
        self.graph_mutated.emit()
        self.selection_changed.emit(self.selected_node_id())
