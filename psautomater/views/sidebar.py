from __future__ import annotations

from collections.abc import Sequence

from PySide6 import QtCore, QtWidgets

from psautomater.models.node.category import NODE_CATEGORY_LABELS, NodeCategory
from psautomater.models.ui import NodeInspectorState, NodePaletteItem
from psautomater.services.resources import ImageManager


class NodeSidebarWidget(QtWidgets.QWidget):
    """Left sidebar combining the 4-stage node palette and selected-node inspector."""

    node_add_requested = QtCore.Signal(str)
    node_metadata_edited = QtCore.Signal(str, str, bool)
    configure_requested = QtCore.Signal(str)
    errors_requested = QtCore.Signal(str)
    delete_requested = QtCore.Signal(str)
    preview_row_changed = QtCore.Signal(int)

    def __init__(
        self,
        resources: ImageManager,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._resources = resources
        self._palette_items: list[NodePaletteItem] = []
        self._selected_node_id: str | None = None
        self._updating_inspector: bool = False

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        palette_group = QtWidgets.QGroupBox("Node Palette")
        palette_layout = QtWidgets.QVBoxLayout(palette_group)

        self._search_edit = QtWidgets.QLineEdit()
        self._search_edit.setPlaceholderText("Filter nodes...")
        self._search_edit.textChanged.connect(self._populate_tree)
        palette_layout.addWidget(self._search_edit)

        self._tree = QtWidgets.QTreeWidget()
        self._tree.setHeaderHidden(True)
        self._tree.itemDoubleClicked.connect(self._on_tree_double_clicked)
        palette_layout.addWidget(self._tree, stretch=1)

        self._add_btn = QtWidgets.QPushButton("Add Selected Node")
        self._add_btn.clicked.connect(self._on_add_clicked)
        palette_layout.addWidget(self._add_btn)
        layout.addWidget(palette_group, stretch=3)

        inspector_group = QtWidgets.QGroupBox("Selected Node")
        insp_layout = QtWidgets.QVBoxLayout(inspector_group)
        form = QtWidgets.QFormLayout()

        self._name_edit = QtWidgets.QLineEdit()
        self._name_edit.editingFinished.connect(self._on_inspector_edited)
        form.addRow("Name:", self._name_edit)

        self._version_lbl = QtWidgets.QLabel("-")
        self._version_lbl.setStyleSheet("color: #90A4AE;")
        form.addRow("Version:", self._version_lbl)

        self._enabled_chk = QtWidgets.QCheckBox("Enabled")
        self._enabled_chk.toggled.connect(self._on_inspector_edited)
        form.addRow("State:", self._enabled_chk)

        self._preview_row_spin = QtWidgets.QSpinBox()
        self._preview_row_spin.setMinimum(0)
        self._preview_row_spin.setMaximum(1_000_000)
        self._preview_row_spin.setToolTip(
            "Zero-based spreadsheet row index evaluated in the Live Preview dock."
        )
        self._preview_row_spin.valueChanged.connect(self.preview_row_changed.emit)
        form.addRow("Preview Row:", self._preview_row_spin)
        insp_layout.addLayout(form)

        self._configure_btn = QtWidgets.QPushButton("Configure Parameters...")
        if "configure" in self._resources:
            self._configure_btn.setIcon(self._resources.icon("configure"))
        self._configure_btn.clicked.connect(self._on_configure_clicked)
        insp_layout.addWidget(self._configure_btn)

        self._errors_btn = QtWidgets.QPushButton("View Node Failures (0)")
        if "error" in self._resources:
            self._errors_btn.setIcon(self._resources.icon("error"))
        self._errors_btn.clicked.connect(self._on_errors_clicked)
        insp_layout.addWidget(self._errors_btn)

        self._delete_btn = QtWidgets.QPushButton("Delete Node")
        if "delete" in self._resources:
            self._delete_btn.setIcon(self._resources.icon("delete"))
        self._delete_btn.clicked.connect(self._on_delete_clicked)
        insp_layout.addWidget(self._delete_btn)

        layout.addWidget(inspector_group, stretch=2)

        self.set_selected_node(None)

    def set_palette_items(self, items: Sequence[NodePaletteItem]) -> None:
        """Replace the available node palette entries and refresh the tree."""
        self._palette_items = list(items)
        self._populate_tree()

    def set_preview_row_value(self, row_index: int) -> None:
        """Synchronize the preview row spinbox without re-emitting signals."""
        self._preview_row_spin.blockSignals(True)
        self._preview_row_spin.setValue(max(0, int(row_index)))
        self._preview_row_spin.blockSignals(False)

    def preview_row_value(self) -> int:
        """Return the active 0-based preview row index."""
        return int(self._preview_row_spin.value())

    def _populate_tree(self) -> None:
        query = self._search_edit.text().strip().lower()
        self._tree.clear()

        for category in (
            NodeCategory.INPUT,
            NodeCategory.PREPROCESSOR,
            NodeCategory.PROCESSOR,
            NodeCategory.OUTPUT,
        ):
            items = [
                item
                for item in self._palette_items
                if item.category == category
                and (
                    not query
                    or query in item.name.lower()
                    or query in item.description.lower()
                )
            ]
            if not items:
                continue

            cat_item = QtWidgets.QTreeWidgetItem([NODE_CATEGORY_LABELS[category]])
            cat_item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
            for item in items:
                node_item = QtWidgets.QTreeWidgetItem([item.name])
                node_item.setData(0, QtCore.Qt.ItemDataRole.UserRole, item.type_id)
                node_item.setToolTip(
                    0, f"{item.description}\nVersion: v{item.version_str}"
                )
                if item.icon_name in self._resources:
                    node_item.setIcon(0, self._resources.icon(item.icon_name))
                cat_item.addChild(node_item)

            self._tree.addTopLevelItem(cat_item)
            cat_item.setExpanded(True)

    def set_selected_node(self, state: NodeInspectorState | None) -> None:
        """Populate the quick inspector for `state` or disable controls when `None`."""
        self._selected_node_id = state.node_id if state is not None else None
        self._updating_inspector = True
        try:
            has_node = state is not None
            self._name_edit.setEnabled(has_node)
            self._enabled_chk.setEnabled(has_node)
            self._configure_btn.setEnabled(has_node)

            if state is None:
                self._name_edit.setText("")
                self._version_lbl.setText("-")
                self._enabled_chk.setChecked(False)
                self._errors_btn.setText("View Node Failures (0)")
                self._errors_btn.setEnabled(False)
                self._errors_btn.setStyleSheet("")
                self._delete_btn.setEnabled(False)
                self._delete_btn.setStyleSheet("")
                self._delete_btn.setToolTip("")
                return

            self._delete_btn.setEnabled(state.can_delete)
            self._delete_btn.setStyleSheet(
                "QPushButton:enabled { color: #EF9A9A; }" if state.can_delete else ""
            )
            self._delete_btn.setToolTip(
                "" if state.can_delete else "Starter nodes cannot be deleted."
            )

            self._name_edit.setText(state.name)
            cat_label = NODE_CATEGORY_LABELS.get(state.category, state.category.value)
            self._version_lbl.setText(f"v{state.version_str} | {cat_label}")
            self._enabled_chk.setChecked(state.enabled)

            self._errors_btn.setText(f"View Node Failures ({state.failure_count})")
            self._errors_btn.setEnabled(state.failure_count > 0)
            if state.failure_count > 0:
                self._errors_btn.setStyleSheet(
                    "background-color: #5C1A1A; color: #FFCDD2; font-weight: bold;"
                )
            else:
                self._errors_btn.setStyleSheet("")
        finally:
            self._updating_inspector = False

    def _on_tree_double_clicked(
        self, item: QtWidgets.QTreeWidgetItem, _column: int
    ) -> None:
        type_id = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
        if type_id:
            self.node_add_requested.emit(str(type_id))

    def _on_add_clicked(self) -> None:
        current = self._tree.currentItem()
        if current is None:
            return
        type_id = current.data(0, QtCore.Qt.ItemDataRole.UserRole)
        if type_id:
            self.node_add_requested.emit(str(type_id))

    def _on_inspector_edited(self) -> None:
        if self._updating_inspector or self._selected_node_id is None:
            return
        self.node_metadata_edited.emit(
            self._selected_node_id,
            self._name_edit.text().strip(),
            self._enabled_chk.isChecked(),
        )

    def _on_configure_clicked(self) -> None:
        if self._selected_node_id is not None:
            self.configure_requested.emit(self._selected_node_id)

    def _on_errors_clicked(self) -> None:
        if self._selected_node_id is not None:
            self.errors_requested.emit(self._selected_node_id)

    def _on_delete_clicked(self) -> None:
        if self._selected_node_id is not None:
            self.delete_requested.emit(self._selected_node_id)
