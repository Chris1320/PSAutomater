from __future__ import annotations

import copy

from PySide6 import QtCore, QtWidgets

from psautomater.models.ui import NodeConfigSnapshot, NodeConfigUpdate


class BaseNodeConfigDialog(QtWidgets.QDialog):
    """Base dialog emitting immutable `NodeConfigUpdate` changes and supporting rollback."""

    config_applied = QtCore.Signal(object)

    def __init__(
        self,
        snapshot: NodeConfigSnapshot,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._snapshot = snapshot
        self._applied_once: bool = False

    def create_standard_buttons(self) -> QtWidgets.QDialogButtonBox:
        """Build and wire the `Ok | Apply | Cancel` dialog button box."""
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Apply
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        apply_btn = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Apply)
        if apply_btn is not None:
            _ = apply_btn.clicked.connect(self.apply_changes)
        _ = buttons.accepted.connect(self._on_accept)
        _ = buttons.rejected.connect(self._on_reject)
        return buttons

    def build_update(self) -> NodeConfigUpdate:
        """Collect current dialog widget values into a `NodeConfigUpdate`."""
        raise NotImplementedError

    def apply_changes(self) -> None:
        """Emit a `NodeConfigUpdate` built from current form inputs."""
        update = self.build_update()
        self._applied_once = True
        self.config_applied.emit(update)

    def _on_accept(self) -> None:
        self.apply_changes()
        self.accept()

    def _on_reject(self) -> None:
        if self._applied_once:
            self.config_applied.emit(
                NodeConfigUpdate(
                    name=self._snapshot.name,
                    enabled=self._snapshot.enabled,
                    parameters=copy.deepcopy(self._snapshot.parameters),
                )
            )
        self.reject()
