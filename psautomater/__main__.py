# nuitka-project: --mode=standalone
# nuitka-project: --python-flag=-m
# nuitka-project: --output-dir=./build-nuitka
# nuitka-project: --include-data-dir={MAIN_DIRECTORY}/../data=data
# nuitka-project: --noinclude-data-files=data/logs/*.txt
# nuitka-project: --enable-plugin=pyside6
# nuitka-project: --include-package=fastexcel
# nuitka-project: --include-package=aggdraw
# nuitka-project: --nofollow-import-to=aggdraw.tests
# nuitka-project: --include-package-data=NodeGraphQt
# nuitka-project: --include-distribution-metadata=fastexcel
# nuitka-project: --include-distribution-metadata=PyMatting
# nuitka-project: --include-distribution-metadata=rembg
# nuitka-project: --include-distribution-metadata=onnxruntime
# nuitka-project-if: {OS} == "Windows":
#   nuitka-project: --windows-console-mode=attach
#   nuitka-project: --include-package=comtypes
#   nuitka-project: --nofollow-import-to=comtypes.test

import sys

from loguru import logger
from PySide6.QtWidgets import QApplication

from psautomater.controllers import MainController
from psautomater.models.engine import EngineKind
from psautomater.services import info, resources
from psautomater.services.backends import is_engine_available
from psautomater.services.node.registry import create_default_registry
from psautomater.views import MainInterface


def main() -> int:
    """The main entry point of the program.

    Returns:
        The error code of the program.
    """

    _ = logger.add(
        info.LOGFILE_PATH,
        format=info.LOGFILE_FORMAT,
        backtrace=True,
        level=(
            info.LOGGING_DEBUG_MODE
            if "--debug" in sys.argv
            else info.LOGGING_RELEASE_MODE
        ),
    )
    logger.info("The program has started.")
    logger.debug("args: ({0})", ", ".join(sys.argv))

    app = QApplication(sys.argv)
    logger.debug("Minimum Window Size: {0}", info.WINDOW_SIZE["min"])
    logger.debug("Default Window Size: {0}", info.WINDOW_SIZE["default"])
    screen = app.primaryScreen()
    logger.debug(
        "User Screen Size: {0}x{1} ({2}x{3})",
        screen.availableGeometry().width(),
        screen.availableGeometry().height(),
        screen.size().width(),
        screen.size().height(),
    )

    resource_manager = resources.ImageManager()
    registry = create_default_registry()
    available_engines = [engine for engine in EngineKind if is_engine_available(engine)]

    widget = MainInterface(
        resources=resource_manager, available_engines=available_engines
    )
    controller = MainController(view=widget, registry=registry, parent=widget)
    controller.initialize()

    widget.setMinimumSize(info.WINDOW_SIZE["min"][0], info.WINDOW_SIZE["min"][1])
    widget.resize(info.WINDOW_SIZE["default"][0], info.WINDOW_SIZE["default"][1])
    widget.show()

    logger.info("Running main event loop.")
    ret_code = app.exec()
    logger.info("The application exited with error code {0}.", ret_code)
    return ret_code


if __name__ == "__main__":
    sys.exit(main())
