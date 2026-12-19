# AGENTS.md

## Overview

PSAutomater is a node-based bulk Photoshop automation tool built with Python 3.14, PySide6, and NodeGraphQt. Pipelines flow through four stages—Inputs, Pre-processors, Processors, and Output—backed by either the cross-platform `PSDTools` engine or the Windows `COM` engine.

## Environment and setup

- **Python and uv.** Requires Python `>=3.14`:
  ```bash
  uv sync --group dev
  ```
  `pyproject.toml` excludes `types-pyside6` under `[tool.uv]`.
- **Platform boundaries.** `photoshop-python-api` installs only on Windows (`sys_platform == 'win32'`). Linux CI runs linting, tests, OpenCV/YuNet pre-processors, and `PSDTools` pipelines.
- **Bundled assets.** PNG icons in `data/resources/icons/` are tracked with Git LFS (`*.png filter=lfs` in `.gitattributes`). SVG icons sit beside them in `data/resources/icons/`; YuNet weights live at `data/resources/models/face_detection_yunet_2026may.onnx`.
- **Line endings.** `.editorconfig` requires UTF-8 with `lf` line endings and a final newline.

## Verification commands

Run in this exact order (matching `.github/workflows/lint.yml` and `.github/workflows/tests.yml`):

1. **Imports check:**
   ```bash
   uv run isort --check-only --diff --profile black ./psautomater ./tests
   ```
   Auto-format: `uv run isort --profile black ./psautomater ./tests`
2. **Code formatting check:**
   ```bash
   uv run black --check --verbose ./psautomater ./tests
   ```
   Auto-format: `uv run black ./psautomater ./tests`
3. **Linting (minimum score 9.0, checks both `psautomater` and `tests`):**
   ```bash
   uv run pylint --fail-under=9 ./psautomater ./tests
   ```
4. **Tests:**
   - Full suite (runs with `--cov --cov-branch --cov-report=term --cov-report=xml` via `pyproject.toml`):
     ```bash
     uv run pytest
     ```
   - Single file or focused test:
     ```bash
     uv run pytest tests/test_info.py -k test_project_metadata_matches_pyproject
     ```
   - Fast/read-only run without `.coverage`, `coverage.xml`, or `.pytest_cache` writes:
     ```bash
     uv run pytest -o addopts="" tests/test_info.py
     ```

## Testing conventions

- `tests/conftest.py` sets `QT_QPA_PLATFORM=offscreen` before importing PySide6 and provides `qapp`, `write_xlsx_workbook`, and `build_sample_psd`.
- Mock `rembg` (`sys.modules["rembg"]`) and `photoshop`/`photoshop.api` in unit tests so tests never download weights, trigger numba startup, or launch Adobe Photoshop.
- Patch modal Qt dialogs (`QFileDialog`, `QMessageBox`, `QInputDialog`, or dialog `.exec()`) when testing interactive controller/view paths, and close windows / shut down `BatchController` so no `QThread` outlives a test.

## Local execution and packaging

- **Run GUI locally:**
  ```bash
  uv run python -m psautomater
  uv run python -m psautomater --debug
  ```
- **Standalone Windows build (Nuitka):**
  ```bash
  uv run nuitka --mode=standalone --python-flag="-m" --windows-console-mode=attach --output-dir=./build-nuitka --include-data-dir="./data=data" --noinclude-data-files="data/logs/*.txt" --enable-plugin=pyside6 --include-package=fastexcel --include-package=aggdraw --nofollow-import-to=aggdraw.tests --include-package=comtypes --nofollow-import-to=comtypes.test --include-package-data=NodeGraphQt --include-distribution-metadata=fastexcel --include-distribution-metadata=PyMatting --include-distribution-metadata=ImageIO --include-distribution-metadata=rembg --include-distribution-metadata=onnxruntime --assume-yes-for-downloads psautomater
  ```

## Architecture and conventions

- **MVC layout:**
  - `psautomater/models/`: Pure dataclasses, enums (`EngineKind`, `ImageFitMode`, `OutputFileFormat`, `NodeErrorPolicy`), and frozen UI DTOs (`models/ui.py`).
  - `psautomater/services/`: Domain logic—`backends/` (`PSDToolsSession`, `PhotoshopCOMSession`, `PSDToolsInspector`), `node/` (`BaseNode`, `NodeRegistry`, 13 built-in nodes), `pipeline/pipeline_graph.py`, `runtime.py` (`PipelineExecutor`, `PreviewEvaluator`), `template_expr.py`, `data_reader/spreadsheet.py`, `resources.py`, `info.py`, `util.py`.
  - `psautomater/controllers/`: `QObject` coordinators (`MainController`, `GraphController`, `PreviewController`, `BatchController`) and `PipelineWorker(QThread)`.
  - `psautomater/views/`: Pure Qt shells and dialogs emitting signals and exchanging frozen `NodeConfigSnapshot` / `NodeConfigUpdate` DTOs. Active wiring uses `views/pipeline_canvas.py` + `controllers/graph_controller.py` and `views/dialogs/sheet_selection_dialog.py`; `views/graph_bridge.py` and `views/sheet_selection.py` are legacy adapters.
  - `psautomater/exceptions/`: `PipelineValidationError`, `NodeVersionMismatchError`, `UnsupportedEngineError`, `TemplateRenderError`.
- **Entry point.** `psautomater/__main__.py` configures loguru to `data/logs/log_YYYY-MM-DD.txt`, instantiates `MainInterface` (`psautomater.views`) and `MainController` (`psautomater.controllers`), calls `controller.initialize()`, and starts `QApplication.exec()`.
- **Dual version definitions.** Keep `pyproject.toml` `[project].version` and `psautomater/services/info.py` `VERSION` identical on every version bump (`tests/test_info.py` enforces parity).
- **Per-node versioning.** Every `BaseNode` subclass defines `NODE_VERSION = (x, y, z)` and serializes `"node_version"` in `.psapipeline` JSON files. Major mismatches raise `NodeVersionMismatchError`; minor/patch mismatches log a warning.
- **Engine dispatch and pluggability.** Built-in nodes set `ENGINE_KIND = None`; `PSDTemplateNode` opens the backend via `open_psd_session(context.engine, ..., is_preview=...)` (previews always force `PSDToolsSession`). Custom nodes must subclass `psautomater.services.node.preprocessor.BasePreProcessor` (`NODE_CATEGORY = NodeCategory.PREPROCESSOR`, `ENGINE_KIND = None`) and register via `NodeRegistry.register_preprocessor`.
- **NodeGraphQt Python 3.14 shim.** Import `install_nodegraphqt_compat` from `psautomater.views._qt_compat` before importing `NodeGraphQt` to shim removed `distutils.version.LooseVersion` and pin `QT_PREFERRED_BINDING=PySide6`.
- **Editable TypeLayers in PSDTools.** `PSDToolsSession.replace_text` mutates `Txt ` and `EngineData` in place and writes rendered bitmap channels onto the existing `TypeLayer` record while keeping `tagged_blocks` intact for Photoshop CC. Text renders via Qt `QPainter` when a `QGuiApplication` exists and falls back to Pillow otherwise.
- **Windows COM save_as file locking.** `PhotoshopCOMSession.save_as` reopens exported raster files via `target.open("rb")` and closes the handle before Pillow overwrites `target` (required on Windows for TIFF).
- **Resource loading.** `psautomater.services.resources.ImageManager` lazy-loads `.png` and `.svg` icons from `data/resources/icons/` keyed by filename stem; `.png` takes precedence over `.svg` on stem collisions.
- **Git commits and releases.** Use Conventional Commits (`feat:`, `fix:`, `refactor:`, `build:`, `ci:`). Pushing a `pyproject.toml` version bump to `main` triggers `.github/workflows/build.yml` to build and publish a Windows release ZIP.
