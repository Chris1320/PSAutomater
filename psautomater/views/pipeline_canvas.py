from __future__ import annotations

from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from psautomater.models.node import NODE_PORT_COLORS
from psautomater.models.node.category import NodeCategory
from psautomater.models.ui import NodeTypeDescriptor, NodeVisualState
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


def _build_visual_class(descriptor: NodeTypeDescriptor) -> type[NGQBaseNode]:
    parts = descriptor.type_id.split(".")
    identifier = ".".join(parts[:-1])
    short_name = parts[-1]

    def _init(self: Any) -> None:
        NGQBaseNode.__init__(self)
        self.set_port_deletion_allowed(True)
        for in_spec in descriptor.input_ports:
            self.add_input(
                in_spec.name,
                color=NODE_PORT_COLORS[in_spec.port_type],
                multi_input=False,
                display_name=True,
            )
        for out_spec in descriptor.output_ports:
            self.add_output(
                out_spec.name,
                color=NODE_PORT_COLORS[out_spec.port_type],
                multi_output=True,
                display_name=True,
            )
        fill = CATEGORY_FILL_COLORS.get(descriptor.category, (45, 50, 58))
        self.set_color(*fill)

    attrs = {
        "__identifier__": identifier,
        "NODE_NAME": descriptor.name,
        "__init__": _init,
    }
    return type(short_name, (NGQBaseNode,), attrs)


class PipelineCanvasView(QtCore.QObject):
    """Pure visual wrapper around `NodeGraphQt.NodeGraph` emitting canvas user actions."""

    node_selected = QtCore.Signal(object)
    node_double_clicked = QtCore.Signal(str)
    connection_requested = QtCore.Signal(str, str, str, str)
    disconnection_requested = QtCore.Signal(str, str, str, str)
    nodes_deleted = QtCore.Signal(list)
    delete_requested = QtCore.Signal(list)

    def __init__(
        self,
        resources: ImageManager,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._resources = resources
        self.ngq_graph = NodeGraph()
        self._visual_classes: dict[str, type[NGQBaseNode]] = {}
        self._domain_to_visual: dict[str, Any] = {}
        self._visual_to_domain: dict[str, str] = {}
        self._syncing: bool = False
        self._delete_shortcuts: list[QtGui.QShortcut] = []
        self._wire_signals()
        self._setup_delete_actions()

    def _wire_signals(self) -> None:
        self.ngq_graph.node_selected.connect(self._handle_node_selected)
        self.ngq_graph.node_selection_changed.connect(
            self._handle_selection_list_changed
        )
        self.ngq_graph.node_double_clicked.connect(self._handle_node_double_clicked)
        self.ngq_graph.port_connected.connect(self._handle_port_connected)
        self.ngq_graph.port_disconnected.connect(self._handle_port_disconnected)
        self.ngq_graph.nodes_deleted.connect(self._handle_nodes_deleted)

    def _setup_delete_actions(self) -> None:
        nodes_menu = self.ngq_graph.get_context_menu("nodes")
        if nodes_menu is not None:
            nodes_menu.add_command(
                "Delete Node",
                func=self._handle_context_delete_node,
                node_class=NGQBaseNode,
            )

        widget = self.ngq_graph.widget
        if widget is not None:
            for seq in (
                QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.Delete),
                QtGui.QKeySequence(QtCore.Qt.Key.Key_Backspace),
            ):
                shortcut = QtGui.QShortcut(seq, widget)
                shortcut.setContext(
                    QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut
                )
                shortcut.activated.connect(self._handle_shortcut_delete_selected)
                self._delete_shortcuts.append(shortcut)

    @property
    def widget(self) -> Any:
        """Return the Qt widget hosting the `NodeGraphQt` scene."""
        return self.ngq_graph.widget

    def register_node_type(self, descriptor: NodeTypeDescriptor) -> None:
        """Register a visual node class for `descriptor.type_id` if not already registered."""
        if descriptor.type_id in self._visual_classes:
            return
        v_cls = _build_visual_class(descriptor)
        self._visual_classes[descriptor.type_id] = v_cls
        self.ngq_graph.register_node(v_cls)

    def clear(self) -> None:
        """Clear all visual nodes and wires from the canvas."""
        self._syncing = True
        try:
            self.ngq_graph.clear_session()
            self._domain_to_visual.clear()
            self._visual_to_domain.clear()
        finally:
            self._syncing = False

    def add_node(self, state: NodeVisualState) -> None:
        """Create a visual node on the canvas matching `state`."""
        self._syncing = True
        try:
            v_node = self.ngq_graph.create_node(
                state.type_id,
                name=state.name,
                pos=[state.pos[0], state.pos[1]],
                push_undo=False,
            )
            self._domain_to_visual[state.node_id] = v_node
            self._visual_to_domain[v_node.id] = state.node_id
        finally:
            self._syncing = False
        self.update_node(state)

    def _apply_node_appearance(self, v_node: Any, state: NodeVisualState) -> None:
        if state.icon_name in self._resources:
            v_node.set_icon(str(self._resources.path(state.icon_name)))

        v_node.set_disabled(not state.enabled)
        if state.has_error:
            v_node.set_color(*ERROR_FILL_COLOR)
            v_node.set_property("border_color", ERROR_BORDER_COLOR)
        else:
            fill = CATEGORY_FILL_COLORS.get(state.category, (45, 50, 58))
            v_node.set_color(*fill)
            v_node.set_property("border_color", DEFAULT_BORDER_COLOR)

    def update_node(self, state: NodeVisualState) -> None:
        """Synchronize name, dynamic input ports, disabled flag, and colors for a node."""
        v_node = self._domain_to_visual.get(state.node_id)
        if v_node is None:
            return

        self._syncing = True
        try:
            if v_node.name() != state.name:
                v_node.set_name(state.name)

            desired_names = [spec.name for spec in state.input_ports]
            existing_inputs = dict(v_node.inputs())

            for existing_name in list(existing_inputs.keys()):
                if existing_name not in desired_names:
                    for connected in list(
                        existing_inputs[existing_name].connected_ports()
                    ):
                        existing_inputs[existing_name].disconnect_from(connected)
                    v_node.delete_input(existing_name)

            current_inputs = dict(v_node.inputs())
            for spec in state.input_ports:
                if spec.name not in current_inputs:
                    v_node.add_input(
                        spec.name,
                        color=NODE_PORT_COLORS[spec.port_type],
                        multi_input=False,
                        display_name=True,
                    )

            self._apply_node_appearance(v_node, state)
        finally:
            self._syncing = False

    def add_connection(
        self, from_id: str, from_port: str, to_id: str, to_port: str
    ) -> None:
        """Create a visual wire between `from_id.from_port` and `to_id.to_port`."""
        src_v = self._domain_to_visual.get(from_id)
        dst_v = self._domain_to_visual.get(to_id)
        if src_v is None or dst_v is None:
            return
        src_port_obj = src_v.outputs().get(from_port)
        dst_port_obj = dst_v.inputs().get(to_port)
        if src_port_obj is None or dst_port_obj is None:
            return

        self._syncing = True
        try:
            for prev in list(dst_port_obj.connected_ports()):
                dst_port_obj.disconnect_from(prev)
            src_port_obj.connect_to(dst_port_obj, push_undo=False)
        finally:
            self._syncing = False

    def remove_connection(
        self, from_id: str, from_port: str, to_id: str, to_port: str
    ) -> None:
        """Remove the visual wire between `from_id.from_port` and `to_id.to_port`."""
        src_v = self._domain_to_visual.get(from_id)
        dst_v = self._domain_to_visual.get(to_id)
        if src_v is None or dst_v is None:
            return
        src_port_obj = src_v.outputs().get(from_port)
        dst_port_obj = dst_v.inputs().get(to_port)
        if src_port_obj is None or dst_port_obj is None:
            return

        self._syncing = True
        try:
            src_port_obj.disconnect_from(dst_port_obj, push_undo=False)
        finally:
            self._syncing = False

    def remove_node(self, node_id: str) -> bool:
        """Remove the visual node for `node_id` from the canvas."""
        v_node = self._domain_to_visual.pop(node_id, None)
        if v_node is None:
            return False

        self._visual_to_domain.pop(v_node.id, None)
        self._syncing = True
        try:
            self.ngq_graph.delete_node(v_node, push_undo=False)

        finally:
            self._syncing = False

        return True

    def node_positions(self) -> dict[str, tuple[float, float]]:
        """Return current canvas `(x, y)` coordinates keyed by domain node ID."""
        positions: dict[str, tuple[float, float]] = {}
        for domain_id, v_node in self._domain_to_visual.items():
            pos = v_node.pos()
            positions[domain_id] = (float(pos[0]), float(pos[1]))
        return positions

    def selected_node_id(self) -> str | None:
        """Return the domain ID of the currently selected canvas node, if any."""
        selected = self.ngq_graph.selected_nodes()
        if not selected:
            return None
        return self._visual_to_domain.get(selected[0].id)

    def selected_node_ids(self) -> list[str]:
        """Return domain IDs for all currently selected canvas nodes."""
        ids: list[str] = []
        for visual_node in self.ngq_graph.selected_nodes():
            domain_id = self._visual_to_domain.get(visual_node.id)
            if domain_id is not None:
                ids.append(domain_id)

        return ids

    def _handle_node_selected(self, visual_node: Any) -> None:
        if self._syncing:
            return
        domain_id = self._visual_to_domain.get(visual_node.id)
        self.node_selected.emit(domain_id)

    def _handle_selection_list_changed(
        self,
        selected: list[Any],
        deselected: list[Any],  # pylint: disable=unused-argument
    ) -> None:
        if self._syncing:
            return
        if not selected:
            self.node_selected.emit(None)

    def _handle_node_double_clicked(self, visual_node: Any) -> None:
        if self._syncing:
            return
        domain_id = self._visual_to_domain.get(visual_node.id)
        if domain_id is not None:
            self.node_double_clicked.emit(domain_id)

    def _handle_port_connected(self, in_port: Any, out_port: Any) -> None:
        if self._syncing:
            return
        if in_port.type_() == "out":
            out_port, in_port = in_port, out_port

        from_id = self._visual_to_domain.get(out_port.node().id)
        to_id = self._visual_to_domain.get(in_port.node().id)
        if from_id is None or to_id is None:
            return
        self.connection_requested.emit(
            from_id, str(out_port.name()), to_id, str(in_port.name())
        )

    def _handle_port_disconnected(self, in_port: Any, out_port: Any) -> None:
        if self._syncing:
            return
        if in_port.type_() == "out":
            out_port, in_port = in_port, out_port

        from_id = self._visual_to_domain.get(out_port.node().id)
        to_id = self._visual_to_domain.get(in_port.node().id)
        if from_id is None or to_id is None:
            return
        self.disconnection_requested.emit(
            from_id, str(out_port.name()), to_id, str(in_port.name())
        )

    def _handle_nodes_deleted(self, visual_ids: list[str]) -> None:
        if self._syncing:
            return
        removed_ids: list[str] = []
        for vid in visual_ids:
            domain_id = self._visual_to_domain.pop(vid, None)
            if domain_id is not None:
                self._domain_to_visual.pop(domain_id, None)
                removed_ids.append(domain_id)
        if removed_ids:
            self.nodes_deleted.emit(removed_ids)

    def _handle_context_delete_node(self, _graph: Any, visual_node: Any) -> None:
        if self._syncing:
            return

        domain_id = self._visual_to_domain.get(visual_node.id)
        if domain_id is not None:
            self.delete_requested.emit([domain_id])

    def _handle_shortcut_delete_selected(self) -> None:
        if self._syncing:
            return

        focused = QtWidgets.QApplication.focusWidget()
        if isinstance(
            focused,
            (QtWidgets.QLineEdit, QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit),
        ):
            return

        domain_ids = self.selected_node_ids()
        if domain_ids:
            self.delete_requested.emit(domain_ids)
