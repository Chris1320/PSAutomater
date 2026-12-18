from __future__ import annotations

from collections.abc import Callable
from typing import Any

from loguru import logger

from psautomater.exceptions import PipelineValidationError
from psautomater.models.engine import EngineKind
from psautomater.models.node import NODE_PORT_COLORS
from psautomater.models.node.category import NodeCategory
from psautomater.services.node import BaseNode
from psautomater.services.node.registry import NodeRegistry
from psautomater.services.pipeline.pipeline_graph import PipelineGraph
from psautomater.services.resources import ImageManager
from psautomater.views._qt_compat import install_nodegraphqt_compat

install_nodegraphqt_compat()
from NodeGraphQt import BaseNode as NGQBaseNode  # pylint: disable=wrong-import-position
from NodeGraphQt import NodeGraph  # pylint: disable=wrong-import-position

CATEGORY_FILL_COLORS: dict[NodeCategory, tuple[int, int, int]] = {
    NodeCategory.INPUT: (30, 62, 68),
    NodeCategory.PREPROCESSOR: (68, 56, 28),
    NodeCategory.PROCESSOR: (56, 36, 68),
    NodeCategory.OUTPUT: (32, 64, 42),
}

DEFAULT_BORDER_COLOR: tuple[int, int, int, int] = (84, 96, 108, 255)
ERROR_FILL_COLOR: tuple[int, int, int] = (92, 26, 26)
ERROR_BORDER_COLOR: tuple[int, int, int, int] = (239, 83, 80, 255)


def _build_visual_class(domain_cls: type[BaseNode]) -> type[NGQBaseNode]:
    parts = domain_cls.NODE_TYPE_ID.split(".")
    identifier = ".".join(parts[:-1])
    short_name = parts[-1]

    def _init(self: Any) -> None:
        NGQBaseNode.__init__(self)
        self.set_port_deletion_allowed(True)
        temp_domain = domain_cls()
        for in_spec in temp_domain.input_ports():
            self.add_input(
                in_spec.name,
                color=NODE_PORT_COLORS[in_spec.port_type],
                multi_input=False,
                display_name=True,
            )
        for out_spec in temp_domain.output_ports():
            self.add_output(
                out_spec.name,
                color=NODE_PORT_COLORS[out_spec.port_type],
                multi_output=True,
                display_name=True,
            )
        fill = CATEGORY_FILL_COLORS.get(domain_cls.NODE_CATEGORY, (45, 50, 58))
        self.set_color(*fill)

    attrs = {
        "__identifier__": identifier,
        "NODE_NAME": domain_cls.NODE_NAME,
        "DOMAIN_CLS": domain_cls,
        "__init__": _init,
    }
    return type(short_name, (NGQBaseNode,), attrs)


class PipelineGraphBridge:
    """Two-way adapter keeping `NodeGraphQt.NodeGraph` and `PipelineGraph` in sync."""

    def __init__(
        self,
        registry: NodeRegistry,
        resource_manager: ImageManager,
        on_selection_changed: Callable[[str | None], None] | None = None,
        on_node_double_clicked: Callable[[str], None] | None = None,
        on_graph_mutated: Callable[[], None] | None = None,
        on_validation_warning: Callable[[str], None] | None = None,
    ) -> None:
        self.registry = registry
        self.resources = resource_manager
        self._on_selection_changed = on_selection_changed
        self._on_node_double_clicked = on_node_double_clicked
        self._on_graph_mutated = on_graph_mutated
        self._on_validation_warning = on_validation_warning

        self.ngq_graph = NodeGraph()
        self.pipeline = PipelineGraph(engine=EngineKind.PSDTOOLS)

        self._visual_classes: dict[str, type[NGQBaseNode]] = {}
        self._domain_to_visual: dict[str, Any] = {}
        self._visual_to_domain: dict[str, str] = {}
        self._error_nodes: set[str] = set()
        self._syncing: bool = False

        self._register_all_visual_classes()
        self._wire_signals()

    def _register_all_visual_classes(self) -> None:
        for domain_cls in self.registry.all_classes():
            v_cls = _build_visual_class(domain_cls)
            self._visual_classes[domain_cls.NODE_TYPE_ID] = v_cls
            self.ngq_graph.register_node(v_cls)

    def _wire_signals(self) -> None:
        self.ngq_graph.node_selected.connect(self._handle_node_selected)
        self.ngq_graph.node_selection_changed.connect(
            self._handle_selection_list_changed
        )
        self.ngq_graph.node_double_clicked.connect(self._handle_node_double_clicked)
        self.ngq_graph.port_connected.connect(self._handle_port_connected)
        self.ngq_graph.port_disconnected.connect(self._handle_port_disconnected)
        self.ngq_graph.nodes_deleted.connect(self._handle_nodes_deleted)

    @property
    def widget(self) -> Any:
        """Return the Qt widget hosting the `NodeGraphQt` scene."""
        return self.ngq_graph.widget

    def sync_positions_from_canvas(self) -> None:
        """Copy current visual `[x, y]` positions into `PipelineGraph` nodes."""
        for domain_id, v_node in self._domain_to_visual.items():
            if domain_id in self.pipeline.nodes:
                pos = v_node.pos()
                self.pipeline.nodes[domain_id].pos = (float(pos[0]), float(pos[1]))

    def _apply_node_appearance(self, domain_id: str) -> None:
        domain_node = self.pipeline.nodes.get(domain_id)
        v_node = self._domain_to_visual.get(domain_id)
        if domain_node is None or v_node is None:
            return

        if domain_node.ICON_NAME in self.resources:
            v_node.set_icon(str(self.resources.path(domain_node.ICON_NAME)))

        v_node.set_disabled(not domain_node.enabled)
        if domain_id in self._error_nodes:
            v_node.set_color(*ERROR_FILL_COLOR)
            v_node.set_property("border_color", ERROR_BORDER_COLOR)
        else:
            fill = CATEGORY_FILL_COLORS.get(domain_node.NODE_CATEGORY, (45, 50, 58))
            v_node.set_color(*fill)
            v_node.set_property("border_color", DEFAULT_BORDER_COLOR)

    def sync_node_ports_and_appearance(self, domain_id: str) -> None:
        """Update dynamic ports, name, disabled state, and colors for `domain_id`."""
        domain_node = self.pipeline.nodes.get(domain_id)
        v_node = self._domain_to_visual.get(domain_id)
        if domain_node is None or v_node is None:
            return

        self._syncing = True
        try:
            if v_node.name() != domain_node.name:
                v_node.set_name(domain_node.name)

            desired_inputs = domain_node.input_ports()
            desired_names = [spec.name for spec in desired_inputs]
            existing_inputs = dict(v_node.inputs())

            for existing_name in list(existing_inputs.keys()):
                if existing_name not in desired_names:
                    for connected in list(
                        existing_inputs[existing_name].connected_ports()
                    ):
                        existing_inputs[existing_name].disconnect_from(connected)
                    v_node.delete_input(existing_name)

            current_inputs = dict(v_node.inputs())
            for spec in desired_inputs:
                if spec.name not in current_inputs:
                    v_node.add_input(
                        spec.name,
                        color=NODE_PORT_COLORS[spec.port_type],
                        multi_input=False,
                        display_name=True,
                    )

            self.pipeline.prune_invalid_connections()
            self._apply_node_appearance(domain_id)
        finally:
            self._syncing = False

    def create_node_on_canvas(
        self,
        type_id: str,
        pos: tuple[float, float] = (0.0, 0.0),
        name: str | None = None,
    ) -> BaseNode:
        """Instantiate a domain node and its matching `NodeGraphQt` visual node."""
        domain_cls = self.registry.get(type_id)
        if type_id not in self._visual_classes:
            v_cls = _build_visual_class(domain_cls)
            self._visual_classes[type_id] = v_cls
            self.ngq_graph.register_node(v_cls)

        domain_node = domain_cls(name=name, pos=pos)
        self.pipeline.add_node(domain_node)

        self._syncing = True
        try:
            v_node = self.ngq_graph.create_node(
                type_id,
                name=domain_node.name,
                pos=[pos[0], pos[1]],
                push_undo=False,
            )
            self._domain_to_visual[domain_node.node_id] = v_node
            self._visual_to_domain[v_node.id] = domain_node.node_id
            self.sync_node_ports_and_appearance(domain_node.node_id)
        finally:
            self._syncing = False

        if self._on_graph_mutated is not None:
            self._on_graph_mutated()
        return domain_node

    def connect_nodes(
        self, from_id: str, from_port: str, to_id: str, to_port: str
    ) -> None:
        """Create both a domain connection and a visual wire on the canvas."""
        self.pipeline.connect(from_id, from_port, to_id, to_port)
        self._syncing = True
        try:
            src_v = self._domain_to_visual[from_id]
            dst_v = self._domain_to_visual[to_id]
            src_port_obj = src_v.outputs()[from_port]
            dst_port_obj = dst_v.inputs()[to_port]
            for prev in list(dst_port_obj.connected_ports()):
                dst_port_obj.disconnect_from(prev)
            src_port_obj.connect_to(dst_port_obj, push_undo=False)
        finally:
            self._syncing = False

    def load_pipeline_graph(self, graph: PipelineGraph) -> None:
        """Replace the active canvas and domain model with `graph`."""
        self._syncing = True
        try:
            self.pipeline.teardown()
            self.ngq_graph.clear_session()
            self._domain_to_visual.clear()
            self._visual_to_domain.clear()
            self._error_nodes.clear()
            self.pipeline = graph

            for domain_id, domain_node in self.pipeline.nodes.items():
                if domain_node.NODE_TYPE_ID not in self._visual_classes:
                    v_cls = _build_visual_class(type(domain_node))
                    self._visual_classes[domain_node.NODE_TYPE_ID] = v_cls
                    self.ngq_graph.register_node(v_cls)

                v_node = self.ngq_graph.create_node(
                    domain_node.NODE_TYPE_ID,
                    name=domain_node.name,
                    pos=[domain_node.pos[0], domain_node.pos[1]],
                    push_undo=False,
                )
                self._domain_to_visual[domain_id] = v_node
                self._visual_to_domain[v_node.id] = domain_id
                self.sync_node_ports_and_appearance(domain_id)

            for conn in list(self.pipeline.connections):
                src_v = self._domain_to_visual.get(conn.from_node)
                dst_v = self._domain_to_visual.get(conn.to_node)
                if src_v is None or dst_v is None:
                    continue
                src_port = src_v.outputs().get(conn.from_port)
                dst_port = dst_v.inputs().get(conn.to_port)
                if src_port is not None and dst_port is not None:
                    src_port.connect_to(dst_port, push_undo=False)
        finally:
            self._syncing = False

    def create_starter_pipeline(self, engine: EngineKind) -> PipelineGraph:
        """Reset the canvas to a starter four-node graph for `engine`."""
        graph = PipelineGraph(engine=engine)
        self.load_pipeline_graph(graph)

        sheet_t, tmpl_t, mapper_t, save_t = self.registry.starter_type_ids()
        sheet_node = self.create_node_on_canvas(sheet_t, pos=(-380.0, -140.0))
        tmpl_node = self.create_node_on_canvas(tmpl_t, pos=(-380.0, 120.0))
        mapper_node = self.create_node_on_canvas(mapper_t, pos=(40.0, 0.0))
        save_node = self.create_node_on_canvas(save_t, pos=(460.0, 0.0))

        self.connect_nodes(sheet_node.node_id, "row", mapper_node.node_id, "row")
        self.connect_nodes(tmpl_node.node_id, "psd", mapper_node.node_id, "psd")
        self.connect_nodes(mapper_node.node_id, "psd", save_node.node_id, "psd")
        self.connect_nodes(sheet_node.node_id, "row", save_node.node_id, "row")
        return self.pipeline

    def clear_error_highlights(self) -> None:
        """Clear red error borders from all nodes."""
        previous = list(self._error_nodes)
        self._error_nodes.clear()
        for domain_id in previous:
            self._apply_node_appearance(domain_id)

    def mark_node_error(self, domain_id: str, has_error: bool = True) -> None:
        """Highlight `domain_id` in red when it records runtime failures."""
        if has_error:
            self._error_nodes.add(domain_id)
        else:
            self._error_nodes.discard(domain_id)
        self._apply_node_appearance(domain_id)

    def selected_domain_id(self) -> str | None:
        """Return the currently selected domain `node_id`, if any."""
        selected = self.ngq_graph.selected_nodes()
        if not selected:
            return None
        return self._visual_to_domain.get(selected[0].id)

    def _handle_node_selected(self, visual_node: Any) -> None:
        if self._syncing:
            return
        domain_id = self._visual_to_domain.get(visual_node.id)
        if self._on_selection_changed is not None:
            self._on_selection_changed(domain_id)

    def _handle_selection_list_changed(
        self,
        selected: list[Any],
        deselected: list[Any],  # pylint: disable=unused-argument
    ) -> None:
        if self._syncing:
            return
        if not selected and self._on_selection_changed is not None:
            self._on_selection_changed(None)

    def _handle_node_double_clicked(self, visual_node: Any) -> None:
        if self._syncing:
            return
        domain_id = self._visual_to_domain.get(visual_node.id)
        if domain_id is not None and self._on_node_double_clicked is not None:
            self._on_node_double_clicked(domain_id)

    def _handle_port_connected(self, in_port: Any, out_port: Any) -> None:
        if self._syncing:
            return
        if in_port.type_() == "out":
            out_port, in_port = in_port, out_port

        from_id = self._visual_to_domain.get(out_port.node().id)
        to_id = self._visual_to_domain.get(in_port.node().id)
        if from_id is None or to_id is None:
            return

        try:
            self.pipeline.connect(from_id, out_port.name(), to_id, in_port.name())
            if self._on_graph_mutated is not None:
                self._on_graph_mutated()
        except PipelineValidationError as exc:
            logger.warning("Rejected invalid wire connection: {0}", exc)
            self._syncing = True
            try:
                out_port.disconnect_from(in_port, push_undo=False)
            finally:
                self._syncing = False
            if self._on_validation_warning is not None:
                self._on_validation_warning(str(exc))

    def _handle_port_disconnected(self, in_port: Any, out_port: Any) -> None:
        if self._syncing:
            return
        if in_port.type_() == "out":
            out_port, in_port = in_port, out_port

        from_id = self._visual_to_domain.get(out_port.node().id)
        to_id = self._visual_to_domain.get(in_port.node().id)
        if from_id is not None and to_id is not None:
            self.pipeline.disconnect(from_id, out_port.name(), to_id, in_port.name())
            if self._on_graph_mutated is not None:
                self._on_graph_mutated()

    def _handle_nodes_deleted(self, visual_ids: list[str]) -> None:
        if self._syncing:
            return
        for vid in visual_ids:
            domain_id = self._visual_to_domain.pop(vid, None)
            if domain_id is not None:
                self._domain_to_visual.pop(domain_id, None)
                self._error_nodes.discard(domain_id)
                self.pipeline.remove_node(domain_id)
        if self._on_graph_mutated is not None:
            self._on_graph_mutated()
