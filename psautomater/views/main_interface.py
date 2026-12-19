from __future__ import annotations

from collections.abc import Sequence

from PySide6 import QtCore, QtGui, QtWidgets

from psautomater.models.engine import EngineKind
from psautomater.models.error import NODE_ERROR_POLICY_LABELS, NodeErrorPolicy
from psautomater.services import info
from psautomater.services.resources import ImageManager
from psautomater.views.log_dock import LogDockWidget
from psautomater.views.pipeline_canvas import PipelineCanvasView
from psautomater.views.preview_dock import PreviewDockWidget
from psautomater.views.sidebar import NodeSidebarWidget
from psautomater.views.telemetry_footer_bar import TelemetryFooterBar


class MainInterface(QtWidgets.QMainWindow):
    """Pure main window shell assembling docks, canvas, toolbar, and telemetry."""

    new_pipeline_requested = QtCore.Signal()
    open_pipeline_requested = QtCore.Signal()
    save_pipeline_requested = QtCore.Signal()
    save_pipeline_as_requested = QtCore.Signal()
    engine_change_requested = QtCore.Signal(str)
    error_policy_changed = QtCore.Signal(str)
    process_one_requested = QtCore.Signal()
    run_or_stop_requested = QtCore.Signal()
    window_closing = QtCore.Signal()

    def __init__(
        self,
        resources: ImageManager,
        available_engines: Sequence[EngineKind],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.resources: ImageManager = resources
        self.setWindowTitle(info.TITLE)
        self.setWindowIcon(self.resources.icon("icon"))

        self.canvas: PipelineCanvasView = PipelineCanvasView(
            resources=self.resources, parent=self
        )
        self.sidebar: NodeSidebarWidget = NodeSidebarWidget(
            resources=self.resources, parent=self
        )
        self.preview_dock: PreviewDockWidget = PreviewDockWidget(
            resources=self.resources, parent=self
        )
        self.log_dock: LogDockWidget = LogDockWidget(parent=self)
        self.footer: TelemetryFooterBar = TelemetryFooterBar(parent=self)

        self._engine_combo: QtWidgets.QComboBox = QtWidgets.QComboBox()
        self._policy_combo: QtWidgets.QComboBox = QtWidgets.QComboBox()
        self._process_one_btn: QtWidgets.QPushButton = QtWidgets.QPushButton(
            "Process One"
        )
        self._run_btn: QtWidgets.QPushButton = QtWidgets.QPushButton("Start Generation")

        self._setup_central_and_docks()
        self._setup_menus_and_toolbar(available_engines)

    def _setup_central_and_docks(self) -> None:
        central = QtWidgets.QWidget(self)
        central_layout = QtWidgets.QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        central_layout.addWidget(self.canvas.widget, stretch=1)
        central_layout.addWidget(self.footer)
        self.setCentralWidget(central)

        left_dock = QtWidgets.QDockWidget("Palette & Inspector", self)
        left_dock.setObjectName("PaletteDockWidget")
        left_dock.setWidget(self.sidebar)
        left_dock.setMinimumWidth(290)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, left_dock)

        self.preview_dock.setMinimumWidth(340)
        self.log_dock.setMinimumWidth(340)
        self.addDockWidget(
            QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self.preview_dock
        )
        self.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self.log_dock)
        self.splitDockWidget(
            self.preview_dock, self.log_dock, QtCore.Qt.Orientation.Vertical
        )

    def _setup_menus_and_toolbar(self, available_engines: Sequence[EngineKind]) -> None:
        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("&File")
        view_menu = menu_bar.addMenu("&View")

        new_act = QtGui.QAction("New Pipeline", self)
        new_act.setShortcut(QtGui.QKeySequence.StandardKey.New)
        new_act.setIcon(self.resources.icon("new_pipeline"))
        _ = new_act.triggered.connect(self.new_pipeline_requested.emit)

        open_act = QtGui.QAction("Open Pipeline...", self)
        open_act.setShortcut(QtGui.QKeySequence.StandardKey.Open)
        open_act.setIcon(self.resources.icon("open_pipeline"))
        _ = open_act.triggered.connect(self.open_pipeline_requested.emit)

        save_act = QtGui.QAction("Save Pipeline", self)
        save_act.setShortcut(QtGui.QKeySequence.StandardKey.Save)
        save_act.setIcon(self.resources.icon("save_pipeline"))
        _ = save_act.triggered.connect(self.save_pipeline_requested.emit)

        save_as_act = QtGui.QAction("Save Pipeline As...", self)
        save_as_act.setShortcut(QtGui.QKeySequence.StandardKey.SaveAs)
        _ = save_as_act.triggered.connect(self.save_pipeline_as_requested.emit)

        file_menu.addAction(new_act)
        file_menu.addAction(open_act)
        _ = file_menu.addSeparator()
        file_menu.addAction(save_act)
        file_menu.addAction(save_as_act)

        for dock in self.findChildren(QtWidgets.QDockWidget):
            view_menu.addAction(dock.toggleViewAction())

        toolbar = QtWidgets.QToolBar("Pipeline Toolbar", self)
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, toolbar)

        toolbar.addAction(new_act)
        toolbar.addAction(open_act)
        toolbar.addAction(save_act)
        _ = toolbar.addSeparator()

        engine_lbl = QtWidgets.QLabel("  Engine: ")
        _ = toolbar.addWidget(engine_lbl)
        for engine in available_engines:
            self._engine_combo.addItem(engine.value, engine.value)
        _ = self._engine_combo.currentIndexChanged.connect(self._emit_engine_selection)
        _ = toolbar.addWidget(self._engine_combo)
        _ = toolbar.addSeparator()

        policy_lbl = QtWidgets.QLabel("  Error Policy: ")
        _ = toolbar.addWidget(policy_lbl)
        for policy in NodeErrorPolicy:
            self._policy_combo.addItem(NODE_ERROR_POLICY_LABELS[policy], policy.value)
        _ = self._policy_combo.currentIndexChanged.connect(self._emit_policy_selection)
        _ = toolbar.addWidget(self._policy_combo)

        spacer = QtWidgets.QWidget(self)
        spacer.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        _ = toolbar.addWidget(spacer)

        self._process_one_btn.setIcon(self.resources.icon("process_one"))
        self._process_one_btn.setMinimumWidth(130)
        self._process_one_btn.setToolTip(
            "Run the active engine on the current Preview Row and write its output file."
        )
        _ = self._process_one_btn.clicked.connect(self.process_one_requested.emit)
        _ = toolbar.addWidget(self._process_one_btn)

        self._run_btn.setIcon(self.resources.icon("start"))
        self._run_btn.setMinimumWidth(160)
        _ = self._run_btn.clicked.connect(self.run_or_stop_requested.emit)
        _ = toolbar.addWidget(self._run_btn)

    def _emit_engine_selection(self) -> None:
        raw = str(self._engine_combo.currentData() or EngineKind.PSDTOOLS.value)
        self.engine_change_requested.emit(raw)

    def _emit_policy_selection(self) -> None:
        raw = str(self._policy_combo.currentData() or NodeErrorPolicy.SKIP_ROW.value)
        self.error_policy_changed.emit(raw)

    def set_active_engine(self, engine: EngineKind) -> None:
        """Select `engine` in the toolbar dropdown without re-emitting change signals."""
        _ = self._engine_combo.blockSignals(True)
        idx = self._engine_combo.findData(engine.value)
        self._engine_combo.setCurrentIndex(max(0, idx))
        _ = self._engine_combo.blockSignals(False)

    def set_error_policy(self, policy: NodeErrorPolicy) -> None:
        """Select `policy` in the toolbar dropdown without re-emitting change signals."""
        _ = self._policy_combo.blockSignals(True)
        idx = self._policy_combo.findData(policy.value)
        self._policy_combo.setCurrentIndex(max(0, idx))
        _ = self._policy_combo.blockSignals(False)

    def set_pipeline_title(self, filename: str | None) -> None:
        """Update the window title suffix with the active pipeline filename."""
        suffix = f" - {filename}" if filename else " - Untitled"
        self.setWindowTitle(f"{info.TITLE}{suffix}")

    def set_running_state(self, running: bool) -> None:
        """Lock editing controls during active batch runs and toggle the Run/Stop button."""
        self.sidebar.setEnabled(not running)
        self._engine_combo.setEnabled(not running)
        self._policy_combo.setEnabled(not running)
        self._process_one_btn.setEnabled(not running)
        self._run_btn.setEnabled(True)
        if running:
            self._run_btn.setText("Stop Generation")
            self._run_btn.setIcon(self.resources.icon("stop"))
        else:
            self._run_btn.setText("Start Generation")
            self._run_btn.setIcon(self.resources.icon("start"))

    def set_stop_pending(self) -> None:
        """Disable the Stop button while waiting for the active step to finish."""
        self._run_btn.setEnabled(False)

    def prompt_open_pipeline_path(self, initial_dir: str = "") -> str | None:
        """Prompt the user to choose a `.psapipeline` file to open."""
        chosen, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Open PSAutomater Pipeline",
            initial_dir,
            "PSAutomater Pipelines (*.psapipeline)",
        )
        return chosen or None

    def prompt_save_pipeline_path(
        self, default_path: str = "pipeline.psapipeline"
    ) -> str | None:
        """Prompt the user to choose a destination `.psapipeline` filepath."""
        chosen, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save PSAutomater Pipeline",
            default_path,
            "PSAutomater Pipelines (*.psapipeline)",
        )
        return chosen or None

    def show_warning(self, title: str, message: str) -> None:
        """Show a modal warning dialog parented to the main window."""
        _ = QtWidgets.QMessageBox.warning(self, title, message)

    def show_error(self, title: str, message: str) -> None:
        """Show a modal critical error dialog parented to the main window."""
        _ = QtWidgets.QMessageBox.critical(self, title, message)

    def closeEvent(  # pylint: disable=invalid-name
        self, event: QtGui.QCloseEvent
    ) -> None:
        """Notify listeners before closing the window."""
        self.window_closing.emit()
        super().closeEvent(event)
