from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from psautomater.exceptions import UnsupportedEngineError
from psautomater.models.engine import ImageFitMode, OutputFileFormat
from psautomater.services.backends.engines.photoshop_com import PhotoshopCOMSession
from tests.conftest import build_sample_psd


class _FakeTextItem:
    def __init__(self, contents: str = "Initial", width: float = 180.0) -> None:
        self.contents = contents
        self.width = width


class _FakeLayer:
    """Mock layer representing Photoshop ArtLayer or LayerSet."""

    def __init__(
        self,
        name: str,
        kind: int = 1,
        typename: str = "ArtLayer",
        bounds: tuple[float, float, float, float] = (10.0, 20.0, 110.0, 120.0),
        children: list[_FakeLayer] | None = None,
    ) -> None:
        self.name = name
        self.kind = kind
        self.typename = typename
        self.bounds = bounds
        self.visible = True
        self.opacity = 100.0
        self.textItem = _FakeTextItem()
        self._children = children or []
        self.artLayers = [c for c in self._children if c.typename == "ArtLayer"]
        self.layerSets = [c for c in self._children if c.typename == "LayerSet"]

    def resize(  # pylint: disable=invalid-name
        self, horizontal: float, vertical: float, _anchor: Any = None
    ) -> None:
        """Simulate Photoshop COM layer.resize(horizontal_pct, vertical_pct, anchor)."""
        left, top, right, bottom = self.bounds
        width = right - left
        height = bottom - top
        new_width = width * (horizontal / 100.0)
        new_height = height * (vertical / 100.0)
        cx = (left + right) / 2.0
        cy = (top + bottom) / 2.0
        self.bounds = (
            cx - new_width / 2.0,
            cy - new_height / 2.0,
            cx + new_width / 2.0,
            cy + new_height / 2.0,
        )

    def translate(self, delta_x: float, delta_y: float) -> None:
        """Simulate Photoshop COM layer.translate(delta_x, delta_y)."""
        left, top, right, bottom = self.bounds
        self.bounds = (
            left + float(delta_x),
            top + float(delta_y),
            right + float(delta_x),
            bottom + float(delta_y),
        )

    @property
    def layers(self) -> Any:
        """Simulate Photoshop COM throwing 'Name layers not found' on non-LayerSet objects."""
        if self.typename != "LayerSet":
            raise RuntimeError("Name layers not found")
        return self._children


class _FakeDoc:
    """Mock document matching Photoshop COM document properties."""

    def __init__(self, layers: list[_FakeLayer] | None = None) -> None:
        self.layers = layers or []
        self.artLayers = [lyr for lyr in self.layers if lyr.typename == "ArtLayer"]
        self.layerSets = [lyr for lyr in self.layers if lyr.typename == "LayerSet"]
        self.activeLayer: Any = None
        self.resolution = 300.0
        self.closed = False
        self.saved_calls: list[tuple[str, Any, bool]] = []

    def saveAs(  # pylint: disable=invalid-name
        self, file_path: str, options: Any, asCopy: bool = False
    ) -> None:
        """Write synthetic output files matching Photoshop COM saveAs formats."""
        self.saved_calls.append((file_path, options, asCopy))
        out = Path(file_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        ext = out.suffix.lower()
        fmt_map = {
            ".png": ("RGBA", "PNG"),
            ".jpg": ("RGB", "JPEG"),
            ".jpeg": ("RGB", "JPEG"),
            ".bmp": ("RGB", "BMP"),
            ".tif": ("RGBA", "TIFF"),
            ".tiff": ("RGBA", "TIFF"),
        }
        if ext in fmt_map:
            mode, fmt = fmt_map[ext]
            Image.new(mode, (64, 64), (120, 80, 200)).save(out, format=fmt)
        else:
            out.write_bytes(b"FAKE_PSD")

    def close(self, _save_options: Any) -> None:
        """Mark fake document as closed."""
        self.closed = True


class _FakeActionDescriptor:
    def __init__(self) -> None:
        self.paths: dict[int, str] = {}

    def putPath(  # pylint: disable=invalid-name
        self, key_id: int, file_path: str
    ) -> None:
        """Store path descriptor argument."""
        self.paths[key_id] = file_path


class _FakeApplication:
    def __init__(self, template_layers: list[_FakeLayer]) -> None:
        self._template_layers = template_layers
        self.displayDialogs: Any = None
        self.activeDocument: Any = None
        self.preferences = types.SimpleNamespace(rulerUnits=2)
        self.executed_actions: list[str] = []
        self._type_ids: dict[str, int] = {}

    def load(self, _path: str) -> _FakeDoc:
        """Return a fresh fake document containing template layers."""
        return _FakeDoc(layers=list(self._template_layers))

    def stringIDToTypeID(self, name: str) -> int:  # pylint: disable=invalid-name
        """Map string action name to deterministic integer ID."""
        self._type_ids.setdefault(name, len(self._type_ids) + 100)
        return self._type_ids[name]

    def charIDToTypeID(self, name: str) -> int:  # pylint: disable=invalid-name
        """Map 4-char ID to deterministic integer ID."""
        self._type_ids.setdefault(name, len(self._type_ids) + 1)
        return self._type_ids[name]

    def executeAction(  # pylint: disable=invalid-name
        self, action_id: int, _desc: Any, _dialog_mode: Any = None
    ) -> None:
        """Record action execution and simulate SmartObject bounds resize."""
        for name, tid in self._type_ids.items():
            if tid == action_id:
                self.executed_actions.append(name)
                if name == "placedLayerReplaceContents" and self.activeDocument:
                    act_layer = self.activeDocument.activeLayer
                    if act_layer:
                        act_layer.bounds = (0.0, 0.0, 400.0, 400.0)


def _install_fake_photoshop_module(
    monkeypatch: pytest.MonkeyPatch, fake_app: _FakeApplication
) -> None:
    ps_pkg = types.ModuleType("photoshop")
    ps_api = types.ModuleType("photoshop.api")
    ps_api.Application = lambda: fake_app  # type: ignore[attr-defined]
    ps_api.ActionDescriptor = _FakeActionDescriptor  # type: ignore[attr-defined]
    ps_api.DialogModes = types.SimpleNamespace(DisplayNoDialogs=3)  # type: ignore[attr-defined]
    ps_api.LayerKind = types.SimpleNamespace(SmartObjectLayer=17)  # type: ignore[attr-defined]
    ps_api.Units = types.SimpleNamespace(Pixels=1, Inches=2)  # type: ignore[attr-defined]
    ps_api.AnchorPosition = types.SimpleNamespace(MiddleCenter=5)  # type: ignore[attr-defined]
    ps_api.SaveOptions = types.SimpleNamespace(DoNotSaveChanges=2)  # type: ignore[attr-defined]
    ps_api.PNGSaveOptions = types.SimpleNamespace  # type: ignore[attr-defined]
    ps_api.BMPSaveOptions = types.SimpleNamespace  # type: ignore[attr-defined]
    ps_api.TIFFSaveOptions = types.SimpleNamespace  # type: ignore[attr-defined]
    ps_api.JPEGSaveOptions = lambda quality=10: types.SimpleNamespace(  # type: ignore[attr-defined]
        quality=quality
    )
    ps_api.PhotoshopSaveOptions = lambda: types.SimpleNamespace(  # type: ignore[attr-defined]
        layers=False
    )
    ps_pkg.api = ps_api  # type: ignore[attr-defined]

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "photoshop", ps_pkg)
    monkeypatch.setitem(sys.modules, "photoshop.api", ps_api)


def test_photoshop_com_session_platform_and_file_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `PhotoshopCOMSession` rejects non-Windows hosts and missing templates."""
    psd_path = build_sample_psd(tmp_path / "Guard.psd")
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(UnsupportedEngineError):
        PhotoshopCOMSession(psd_path)

    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(FileNotFoundError):
        PhotoshopCOMSession(tmp_path / "missing.psd")


def test_photoshop_com_session_text_smart_object_and_all_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `PhotoshopCOMSession` text, SmartObject, bounds, preview, reset, and all exports."""
    psd_path = build_sample_psd(tmp_path / "Template.psd", initial_text="Old")
    pixel_layer = _FakeLayer("Avatar", kind=1)
    smart_layer = _FakeLayer("BadgeFrame", kind=17)
    nested_text = _FakeLayer("FullName", kind=2)
    group_layer = _FakeLayer(
        "Group", kind=0, typename="LayerSet", children=[nested_text]
    )
    fake_app = _FakeApplication([pixel_layer, smart_layer, group_layer])
    _install_fake_photoshop_module(monkeypatch, fake_app)

    session = PhotoshopCOMSession(psd_path)
    assert session.template_path == psd_path.resolve()
    assert fake_app.displayDialogs == 3
    assert [lyr.name for lyr in session.get_layers()] == [
        "Background",
        "Avatar",
        "FullName",
    ]

    session.replace_text("FullName", "Ada\r\nLovelace")
    assert nested_text.textItem.contents == "Ada\rLovelace"
    assert nested_text.textItem.width == 180.0

    with pytest.raises(KeyError):
        session.replace_text("NonExistent", "Hi")

    replacement_img = Image.new("RGBA", (90, 90), (20, 160, 80, 255))
    fake_app.preferences.rulerUnits = 2
    session.replace_image(
        "Avatar",
        replacement_img,
        preserve_bounds=True,
        fit_mode=ImageFitMode.FIT,
    )
    assert fake_app.executed_actions == ["newPlacedLayer", "placedLayerReplaceContents"]
    assert pixel_layer.bounds == (10.0, 20.0, 110.0, 120.0)
    assert fake_app.preferences.rulerUnits == 2  # restored in finally

    fake_app.executed_actions.clear()
    img_file = tmp_path / "badge.png"
    replacement_img.save(img_file)
    session.replace_image(
        "BadgeFrame",
        img_file,
        preserve_bounds=True,
        fit_mode=ImageFitMode.STRETCH,
    )
    assert fake_app.executed_actions == ["placedLayerReplaceContents"]
    assert smart_layer.bounds == (10.0, 20.0, 110.0, 120.0)

    session.replace_image(
        "BadgeFrame", replacement_img, preserve_bounds=False, fit_mode=ImageFitMode.FIT
    )
    with pytest.raises(FileNotFoundError):
        session.replace_image("Avatar", tmp_path / "missing.png")

    session.set_visibility_and_opacity("Avatar", visible=False, opacity_percent=140.0)
    assert pixel_layer.visible is False
    assert pixel_layer.opacity == 100.0

    preview = session.render_preview()
    assert preview.mode == "RGBA" and preview.size == (64, 64)

    for fmt in OutputFileFormat:
        saved = session.save_as(
            tmp_path / f"out.{fmt.value}", extension=fmt, dpi=300, quality=92
        )
        assert saved.is_file()

    with pytest.raises(ValueError):
        session.save_as(tmp_path / "bad.xyz", extension="xyz")  # type: ignore[arg-type]

    with pytest.raises(NotImplementedError):
        session.clone()

    session.reset()
    session.close()
    session.close()  # idempotent
