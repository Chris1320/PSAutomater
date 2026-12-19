from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from psautomater.exceptions import UnsupportedEngineError
from psautomater.models.engine import EngineKind
from psautomater.models.execution import ExecutionContext
from psautomater.models.payload import ImagePayload, RowPayload
from psautomater.services import info
from psautomater.services.node.input.row.base import BaseRowInputNode
from psautomater.services.node.input.row.spreadsheet_node import SpreadsheetNode
from psautomater.services.node.input.template.psd_template_node import PSDTemplateNode
from psautomater.services.node.preprocessor.brightness_normalize_node import (
    BrightnessNormalizeNode,
)
from psautomater.services.node.preprocessor.face_crop_node import FaceCropNode
from psautomater.services.node.preprocessor.format_row_node import FormatRowNode
from psautomater.services.node.preprocessor.load_image_node import LoadImageNode
from psautomater.services.node.preprocessor.remove_background_node import (
    RemoveBackgroundNode,
)
from psautomater.services.node.preprocessor.resize_image_node import ResizeImageNode
from tests.conftest import build_sample_psd, write_xlsx_workbook


class _EmptyRowInputNode(BaseRowInputNode):
    NODE_TYPE_ID: ClassVar[str] = "test.input.empty_rows"
    NODE_NAME: ClassVar[str] = "Empty Row Input"

    def get_columns(self) -> list[str]:
        return []

    def load_rows(self, context: ExecutionContext) -> list[RowPayload]:
        return []


def test_spreadsheet_node_loading_caching_and_errors(tmp_path: Path) -> None:
    """Verify `.xlsx` reading, sheet caching, column discovery, clamping, and error handling."""
    empty_input = _EmptyRowInputNode()
    ctx = ExecutionContext(engine=EngineKind.PSDTOOLS, is_preview=True)
    assert empty_input.process({}, ctx)["row"].values == {}

    unconfigured = SpreadsheetNode()
    with pytest.raises(ValueError):
        unconfigured.load_sheets()
    assert unconfigured.get_columns() == []

    missing_sheet_node = SpreadsheetNode(
        parameters={"file_path": str(tmp_path / "missing.xlsx")}
    )
    with pytest.raises(FileNotFoundError):
        missing_sheet_node.load_sheets()

    wb_path = write_xlsx_workbook(
        tmp_path / "employees.xlsx",
        {
            "Staff": [
                {"first": "  grace ", "last": "hopper", "photo": "grace.png"},
                {"first": " alan", "last": "turing ", "photo": "alan.png"},
            ],
            "Archive": [{"first": "old", "last": "entry", "photo": "old.png"}],
        },
    )
    sheet_node = SpreadsheetNode(
        parameters={
            "file_path": str(wb_path),
            "target_sheet": "",
            "preview_row": 99,
        }
    )
    assert sheet_node.get_columns() == ["first", "last", "photo"]
    preview_clamped = sheet_node.process({}, ctx)["row"]
    assert preview_clamped.row_index == 1
    assert preview_clamped.values["first"] == " alan"

    sheet_node.set_parameter("target_sheet", "NonExistent")
    with pytest.raises(ValueError):
        sheet_node.load_rows(ctx)

    sheet_node.set_parameter("target_sheet", "Archive")
    rows = sheet_node.load_rows(ctx)
    assert len(rows) == 1
    assert rows[0].values["first"] == "old"
    sheet_node.teardown()


def test_format_row_node_modes_and_computed_fields() -> None:
    """Verify `FormatRowNode` case modes, target column filtering, and sequential expressions."""
    ctx = ExecutionContext(engine=EngineKind.PSDTOOLS)
    with pytest.raises(ValueError):
        FormatRowNode().process({}, ctx)

    row = RowPayload(
        values={"first": "  grace ", "last": "hopper", "age": 36},
        row_index=0,
        columns=["first", "last", "age"],
    )
    fmt = FormatRowNode(
        parameters={
            "trim_whitespace": True,
            "case_mode": "title",
            "target_columns": "first, last",
            "computed_fields": {
                "full_name": "{first} {last.upper()}",
                "badge": "{full_name} #{age}",
            },
        }
    )
    assert fmt.provided_columns() == ["full_name", "badge"]
    out = fmt.process({"row": row}, ctx)["row"]
    assert out.values["first"] == "Grace"
    assert out.values["last"] == "HOPPER".title()
    assert out.values["age"] == 36
    assert out.values["full_name"] == "Grace HOPPER"
    assert out.values["badge"] == "Grace HOPPER #36"
    assert out.columns == ["first", "last", "age", "full_name", "badge"]

    for mode, expected in (("upper", "ADA"), ("lower", "ada"), ("none", "aDa")):
        fmt_mode = FormatRowNode(
            parameters={"trim_whitespace": True, "case_mode": mode}
        )
        res = fmt_mode.process({"row": RowPayload(values={"name": " aDa "})}, ctx)[
            "row"
        ]
        assert res.values["name"] == expected


def test_psd_template_node_caching_preview_and_teardown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `PSDTemplateNode` preview isolation, batch session reuse, and path errors."""
    ctx = ExecutionContext(engine=EngineKind.PSDTOOLS)
    with pytest.raises(ValueError):
        PSDTemplateNode().process({}, ctx)

    with pytest.raises(FileNotFoundError):
        PSDTemplateNode(parameters={"template_path": str(tmp_path / "x.psd")}).process(
            {}, ctx
        )

    psd1 = build_sample_psd(tmp_path / "a.psd")
    psd2 = build_sample_psd(tmp_path / "b.psd")

    opened: list[tuple[_FakeSession, Path, bool]] = []

    class _FakeSession:
        def __init__(self, path: Path) -> None:
            self.template_path = path
            self.reset_calls = 0
            self.closed = False

        def reset(self) -> None:
            self.reset_calls += 1

        def close(self) -> None:
            self.closed = True

    def fake_open_psd_session(
        engine: EngineKind, file_path: str | Path, *, is_preview: bool = False
    ) -> tuple[_FakeSession, EngineKind]:
        resolved = Path(file_path)
        sess = _FakeSession(resolved)
        opened.append((sess, resolved, is_preview))
        return sess, engine

    monkeypatch.setattr(
        "psautomater.services.node.input.template.psd_template_node.open_psd_session",
        fake_open_psd_session,
    )

    node = PSDTemplateNode(parameters={"template_path": str(psd1)})
    node.process({}, ExecutionContext(engine=EngineKind.PSDTOOLS, is_preview=True))
    assert opened[-1][0].reset_calls == 0
    assert opened[-1][1:] == (psd1.resolve(), True)

    batch_ctx = ExecutionContext(engine=EngineKind.PSDTOOLS, is_preview=False)
    out1 = node.process({}, batch_ctx)["psd"]
    out2 = node.process({}, batch_ctx)["psd"]
    first_sess = opened[-1][0]
    assert out1.session is out2.session
    assert first_sess.reset_calls == 1

    node.set_parameter("template_path", str(psd2))
    out3 = node.process({}, batch_ctx)["psd"]
    second_sess = opened[-1][0]
    assert first_sess.closed is True
    assert out3.session is not out1.session

    node.teardown()
    assert second_sess.closed is True


def test_load_image_and_resize_modes(tmp_path: Path) -> None:
    """Verify `LoadImageNode` path resolution/errors and `ResizeImageNode` modes."""
    ctx = ExecutionContext(engine=EngineKind.PSDTOOLS)
    with pytest.raises(ValueError):
        LoadImageNode().process({}, ctx)

    row = RowPayload(
        values={"photo": "portrait.png", "empty": ""}, row_index=0, base_dir=tmp_path
    )
    with pytest.raises(ValueError):
        LoadImageNode(parameters={"path_template": ""}).process({"row": row}, ctx)
    with pytest.raises(ValueError):
        LoadImageNode(parameters={"path_template": "{empty}"}).process(
            {"row": row}, ctx
        )
    with pytest.raises(FileNotFoundError):
        LoadImageNode(parameters={"path_template": "missing.png"}).process(
            {"row": row}, ctx
        )

    img_path = tmp_path / "portrait.png"
    Image.new("RGB", (200, 100), (40, 80, 160)).save(img_path)
    loaded = LoadImageNode(parameters={"path_template": "{photo}"}).process(
        {"row": row}, ctx
    )["image"]
    assert loaded.image.mode == "RGBA"
    assert loaded.image.size == (200, 100)
    assert loaded.row is row
    assert loaded.metadata["source_path"] == str(img_path.resolve())

    with pytest.raises(ValueError):
        ResizeImageNode().process({}, ctx)

    for mode in ("fit", "fill", "stretch"):
        resizer = ResizeImageNode(
            parameters={"width": 120, "height": 120, "mode": mode}
        )
        resized = resizer.process({"image": loaded}, ctx)["image"]
        assert resized.image.size == (120, 120)
        assert resized.row is row


def test_face_crop_fallback_detected_face_and_downscaling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `FaceCropNode` fallback center crop, missing-face logging, and scaling."""
    ctx_batch = ExecutionContext(
        engine=EngineKind.PSDTOOLS, is_preview=False, pipeline_dir=tmp_path
    )
    with pytest.raises(ValueError):
        FaceCropNode().process({}, ctx_batch)

    blank_img = Image.new("RGBA", (400, 300), (120, 130, 140, 255))
    payload = ImagePayload(image=blank_img, source_name="subject_a.png")

    crop_node = FaceCropNode(
        parameters={
            "target_size": 256,
            "padding_ratio": 0.5,
            "log_missing_faces": True,
            "missing_faces_log_path": "missing_faces.txt",
        }
    )

    # Preview mode must NOT write missing_faces.txt
    preview_out = crop_node.process(
        {"image": payload},
        ExecutionContext(
            engine=EngineKind.PSDTOOLS, is_preview=True, pipeline_dir=tmp_path
        ),
    )["image"]
    assert preview_out.image.size == (256, 256)
    assert preview_out.metadata["face_detected"] is False
    assert not (tmp_path / "missing_faces.txt").exists()

    # Batch mode writes missing_faces.txt
    fallback_out = crop_node.process({"image": payload}, ctx_batch)["image"]
    assert fallback_out.image.size == (256, 256)
    assert fallback_out.metadata["face_detected"] is False
    assert (tmp_path / "missing_faces.txt").read_text(
        encoding="utf-8"
    ).strip() == "subject_a.png"

    # Large image auto-downscale + largest face selection
    large_img = Image.new("RGBA", (3000, 4000), (200, 100, 50, 255))
    large_payload = ImagePayload(image=large_img, source_name="large_subject.png")
    crop_large = FaceCropNode(
        parameters={"target_size": 512, "max_inference_size": 1000}
    )
    fake_detector = MagicMock()
    fake_detector.detect.return_value = (
        1,
        np.array(
            [
                [10.0, 10.0, 20.0, 20.0, 0.90],
                [200.0, 200.0, 100.0, 100.0, 0.95],
            ],
            dtype=np.float32,
        ),
    )
    monkeypatch.setattr(crop_large, "_get_detector", lambda _thresh: fake_detector)
    out_large = crop_large.process({"image": large_payload}, ctx_batch)["image"]
    fake_detector.setInputSize.assert_called_once_with((750, 1000))
    assert out_large.image.size == (512, 512)
    assert out_large.metadata["face_detected"] is True
    crop_large.teardown()

    # Missing model raises FileNotFoundError
    monkeypatch.setattr(info, "YUNET_MODEL_PATH", tmp_path / "nonexistent.onnx")
    with pytest.raises(FileNotFoundError):
        FaceCropNode().process({"image": payload}, ctx_batch)


def test_brightness_normalize_branches() -> None:
    """Verify `BrightnessNormalizeNode` brightening, stretch toggle, and pure black/white guards."""
    ctx = ExecutionContext(engine=EngineKind.PSDTOOLS)
    with pytest.raises(ValueError):
        BrightnessNormalizeNode().process({}, ctx)

    gradient = np.tile(np.linspace(15, 70, 128, dtype=np.uint8), (128, 1))
    alpha = np.full((128, 128), 200, dtype=np.uint8)
    rgba = np.stack([gradient, gradient, gradient, alpha], axis=2)
    payload = ImagePayload(
        image=Image.fromarray(rgba, mode="RGBA"), source_name="dark.png"
    )
    node = BrightnessNormalizeNode(
        parameters={"target_percentage": 60, "soft_stretch": True}
    )
    out = node.process({"image": payload}, ctx)["image"]
    assert float(np.array(out.image)[:, :, 0].mean()) > float(
        np.array(payload.image)[:, :, 0].mean()
    )
    assert out.image.getpixel((0, 0))[3] == 200

    # soft_stretch=False path
    no_stretch = BrightnessNormalizeNode(
        parameters={"target_percentage": 65, "soft_stretch": False}
    ).process({"image": payload}, ctx)["image"]
    assert no_stretch.image.size == (128, 128)

    # Pure black / pure white early return
    black = ImagePayload(image=Image.new("RGBA", (16, 16), (0, 0, 0, 255)))
    white = ImagePayload(image=Image.new("RGBA", (16, 16), (255, 255, 255, 255)))
    assert np.array_equal(
        np.array(node.process({"image": black}, ctx)["image"].image),
        np.array(black.image),
    )
    assert np.array_equal(
        np.array(node.process({"image": white}, ctx)["image"].image),
        np.array(white.image),
    )


def test_remove_background_caches_session_and_handles_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `RemoveBackgroundNode` session cache, providers, threads, and downscaling."""
    RemoveBackgroundNode.clear_session_cache()
    try:
        ctx = ExecutionContext(engine=EngineKind.PSDTOOLS)
        with pytest.raises(ValueError):
            RemoveBackgroundNode().process({}, ctx)

        created_sessions: list[tuple[str, list[str], int | None]] = []
        remove_calls: list[tuple[tuple[int, int], bool, bool]] = []

        def fake_new_session(
            model_name: str,
            providers: list[str] | None = None,
            sess_opts: Any = None,
        ) -> dict[str, object]:
            threads = (
                getattr(sess_opts, "intra_op_num_threads", None)
                if sess_opts is not None
                else None
            )
            sess = {
                "model": model_name,
                "providers": providers or [],
                "threads": threads,
            }
            created_sessions.append((model_name, list(providers or []), threads))
            return sess

        def fake_remove(
            img: Image.Image,
            session: dict[str, object] | None = None,
            only_mask: bool = False,
            post_process_mask: bool = False,
        ) -> Any:
            assert session is not None
            remove_calls.append((img.size, only_mask, post_process_mask))
            if session["model"] == "bad_return":
                return "not-an-image"
            if only_mask:
                return Image.new("L", img.size, 100)
            out = img.copy()
            if post_process_mask:
                out.putalpha(128)
            return out

        fake_rembg = types.ModuleType("rembg")
        fake_rembg.new_session = fake_new_session  # type: ignore[attr-defined]
        fake_rembg.remove = fake_remove  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "rembg", fake_rembg)

        class _FakeSessionOptions:
            def __init__(self) -> None:
                self.intra_op_num_threads = 0

        fake_ort = types.ModuleType("onnxruntime")
        fake_ort.SessionOptions = _FakeSessionOptions  # type: ignore[attr-defined]
        fake_ort.get_available_providers = lambda: [  # type: ignore[attr-defined]
            "CUDAExecutionProvider",
            "DmlExecutionProvider",
            "CoreMLExecutionProvider",
            "CPUExecutionProvider",
        ]
        monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

        monkeypatch.setattr(sys, "platform", "win32")
        assert RemoveBackgroundNode._preferred_providers() == [  # pylint: disable=protected-access
            "CUDAExecutionProvider",
            "DmlExecutionProvider",
            "CPUExecutionProvider",
        ]
        assert RemoveBackgroundNode._preferred_providers(
            "cpu"
        ) == [  # pylint: disable=protected-access
            "CPUExecutionProvider"
        ]

        monkeypatch.setattr(sys, "platform", "darwin")
        assert RemoveBackgroundNode._preferred_providers(
            "auto"
        ) == [  # pylint: disable=protected-access
            "CUDAExecutionProvider",
            "CoreMLExecutionProvider",
            "CPUExecutionProvider",
        ]

        fake_ort.get_available_providers = lambda: ["CPUExecutionProvider"]  # type: ignore[attr-defined]
        assert RemoveBackgroundNode._preferred_providers(
            "gpu"
        ) == [  # pylint: disable=protected-access
            "CPUExecutionProvider"
        ]

        fake_ort.get_available_providers = MagicMock(side_effect=RuntimeError("no ort"))  # type: ignore[attr-defined]
        assert RemoveBackgroundNode._preferred_providers() == [  # pylint: disable=protected-access
            "CPUExecutionProvider"
        ]

        # Global cache_session=True shares one loaded session across separate node instances
        node1 = RemoveBackgroundNode(
            parameters={
                "model_name": "u2net_human_seg",
                "execution_provider": "cpu",
                "cache_session": True,
                "max_inference_size": 0,
                "cpu_threads": 4,
                "post_process_mask": True,
            }
        )
        node2 = RemoveBackgroundNode(
            parameters={
                "model_name": "u2net_human_seg",
                "execution_provider": "cpu",
                "cache_session": True,
                "max_inference_size": 0,
                "cpu_threads": 4,
                "post_process_mask": True,
            }
        )
        sample = ImagePayload(
            image=Image.new("RGBA", (64, 64), (200, 100, 50, 255)),
            source_name="person.png",
        )

        out1 = node1.process({"image": sample}, ctx)["image"]
        out2 = node2.process({"image": sample}, ctx)["image"]
        assert len(created_sessions) == 1
        assert created_sessions[0][2] == 4
        assert out1.image.getpixel((0, 0))[3] == 128
        assert out2.image.size == (64, 64)

        # Teardown of instance preserves global session cache
        node1.teardown()
        assert node1._session is None  # pylint: disable=protected-access
        node1.process({"image": sample}, ctx)
        assert len(created_sessions) == 1

        # cache_session=False creates per-instance session
        uncached = RemoveBackgroundNode(
            parameters={
                "model_name": "silueta",
                "execution_provider": "cpu",
                "cache_session": False,
                "max_inference_size": 0,
            }
        )
        uncached.process({"image": sample}, ctx)
        uncached.process({"image": sample}, ctx)
        assert len(created_sessions) == 2

        # Downscaled inference computes mask at max_inference_size and restores full resolution
        wide = ImagePayload(
            image=Image.new("RGBA", (200, 100), (10, 20, 30, 200)),
            source_name="wide.png",
        )
        scaled_node = RemoveBackgroundNode(
            parameters={
                "model_name": "u2netp",
                "execution_provider": "cpu",
                "cache_session": True,
                "max_inference_size": 64,
                "post_process_mask": False,
            }
        )
        scaled_out = scaled_node.process({"image": wide}, ctx)["image"]
        assert remove_calls[-1] == ((64, 32), True, False)
        assert scaled_out.image.size == (200, 100)
        alpha_val = scaled_out.image.getpixel((0, 0))[3]
        assert 75 <= alpha_val <= 82

        # Non-PIL returns raise TypeError for both full-res and downscaled paths
        bad_node = RemoveBackgroundNode(
            parameters={
                "model_name": "bad_return",
                "cache_session": False,
                "max_inference_size": 0,
            }
        )
        with pytest.raises(TypeError):
            bad_node.process({"image": sample}, ctx)

        bad_scaled = RemoveBackgroundNode(
            parameters={
                "model_name": "bad_return",
                "cache_session": False,
                "max_inference_size": 32,
            }
        )
        with pytest.raises(TypeError):
            bad_scaled.process({"image": wide}, ctx)
    finally:
        RemoveBackgroundNode.clear_session_cache()


def test_remove_background_photoshop_com_backend_and_preview_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `photoshop_com` backend runs Photoshop COM natively and falls back in preview."""
    RemoveBackgroundNode.clear_session_cache()
    try:
        sample = ImagePayload(
            image=Image.new("RGBA", (40, 30), (100, 150, 200, 255)),
            source_name="portrait.png",
        )

        # Preview mode falls back to rembg without touching photoshop.api
        rembg_calls: list[str] = []
        fake_rembg = types.ModuleType("rembg")
        fake_rembg.new_session = (  # type: ignore[attr-defined]
            lambda model_name, providers=None, sess_opts=None: rembg_calls.append(
                model_name
            )
            or {"model": model_name}
        )
        fake_rembg.remove = (  # type: ignore[attr-defined]
            lambda img, **_kw: img.copy()
        )
        monkeypatch.setitem(sys.modules, "rembg", fake_rembg)

        node = RemoveBackgroundNode(
            parameters={"backend": "photoshop_com", "max_inference_size": 0}
        )
        reports: list[tuple[str, str]] = []
        preview_out = node.process(
            {"image": sample},
            ExecutionContext(
                engine=EngineKind.COM,
                is_preview=True,
                report_callback=lambda nid, msg: reports.append((nid, msg)),
            ),
        )["image"]
        assert preview_out.image.size == (40, 30)
        assert rembg_calls == ["u2net_human_seg"]
        assert any("skipped in preview" in msg for _, msg in reports)

        # Non-Windows rejects COM background removal cleanly
        monkeypatch.setattr(sys, "platform", "linux")
        with pytest.raises(UnsupportedEngineError):
            node.process(
                {"image": sample},
                ExecutionContext(engine=EngineKind.COM, is_preview=False),
            )

        # Windows COM execution loads temp PNG, removes background, exports PNG, and cleans up
        monkeypatch.setattr(sys, "platform", "win32")
        state: dict[str, Any] = {
            "actions": [],
            "temp_paths": [],
            "closed": False,
            "fail_action": False,
        }
        prev_doc = MagicMock(name="prev_doc")

        class _FakeDoc:
            def __init__(self, in_path: str) -> None:
                self.activeLayer = types.SimpleNamespace(isBackgroundLayer=True)
                state["temp_paths"].append(Path(in_path))

            def saveAs(self, out_path: str, _opts: Any, asCopy: bool = False) -> None:
                assert asCopy is True
                state["temp_paths"].append(Path(out_path))
                Image.new("RGBA", (40, 30), (10, 20, 30, 0)).save(
                    out_path, format="PNG"
                )

            def close(self, _save_opts: Any) -> None:
                state["closed"] = True

        class _FakeApp:
            def __init__(self) -> None:
                self.displayDialogs = None
                self.activeDocument = prev_doc

            def load(self, in_path: str) -> _FakeDoc:
                return _FakeDoc(in_path)

            def stringIDToTypeID(self, name: str) -> int:
                assert name == "removeBackground"
                return 42

            def executeAction(self, type_id: int, _desc: Any, _dialogs: Any) -> None:
                state["actions"].append(type_id)
                if state["fail_action"]:
                    raise RuntimeError("Photoshop action failed")

        fake_app_instance = _FakeApp()
        fake_ps_api = types.ModuleType("photoshop.api")
        fake_ps_api.Application = lambda: fake_app_instance  # type: ignore[attr-defined]
        fake_ps_api.ActionDescriptor = MagicMock  # type: ignore[attr-defined]
        fake_ps_api.PNGSaveOptions = MagicMock  # type: ignore[attr-defined]
        fake_ps_api.DialogModes = types.SimpleNamespace(DisplayNoDialogs=2)  # type: ignore[attr-defined]
        fake_ps_api.SaveOptions = types.SimpleNamespace(DoNotSaveChanges=2)  # type: ignore[attr-defined]
        fake_ps_pkg = types.ModuleType("photoshop")
        fake_ps_pkg.api = fake_ps_api  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "photoshop", fake_ps_pkg)
        monkeypatch.setitem(sys.modules, "photoshop.api", fake_ps_api)

        com_out = node.process(
            {"image": sample}, ExecutionContext(engine=EngineKind.COM, is_preview=False)
        )["image"]
        assert state["actions"] == [42]
        assert state["closed"] is True
        assert fake_app_instance.activeDocument is prev_doc
        assert com_out.image.size == (40, 30)
        assert com_out.image.getpixel((0, 0))[3] == 0
        assert all(not p.exists() for p in state["temp_paths"])

        # Errors still close doc and remove temp files
        state["closed"] = False
        state["temp_paths"].clear()
        state["fail_action"] = True
        with pytest.raises(RuntimeError, match="Photoshop action failed"):
            node.process(
                {"image": sample},
                ExecutionContext(engine=EngineKind.COM, is_preview=False),
            )
        assert state["closed"] is True
        assert all(not p.exists() for p in state["temp_paths"])
    finally:
        RemoveBackgroundNode.clear_session_cache()
