from __future__ import annotations

import os
import sys
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, ClassVar

from loguru import logger
from PIL import Image, ImageChops

from psautomater.exceptions import UnsupportedEngineError
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload
from psautomater.services.node.preprocessor.base import BasePreProcessor

REMBG_MODELS: tuple[str, ...] = (
    "u2net_human_seg",
    "u2netp",
    "silueta",
    "birefnet-general-lite",
    "birefnet-general-fp16",
    "bria-rmbg",
    "isnet-general-use",
    "u2net",
    "birefnet-portrait",
)
REMOVE_BG_BACKENDS: tuple[str, ...] = ("rembg", "photoshop_com")
EXECUTION_PROVIDERS: tuple[str, ...] = ("auto", "gpu", "cpu")

_SESSION_CACHE_LOCK = threading.Lock()
_SESSION_CACHE: dict[tuple[str, tuple[str, ...], int], Any] = {}


class RemoveBackgroundNode(BasePreProcessor):
    """Removes image backgrounds via cached `rembg` ONNX or Photoshop COM on Windows."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.preprocessor.remove_background"
    NODE_NAME: ClassVar[str] = "Remove Background"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 1, 0)
    DESCRIPTION: ClassVar[str] = (
        "Cut out foreground subjects with cached rembg ONNX sessions or Photoshop COM."
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._session: Any = None
        self._session_model: str | None = None
        self._session_key: tuple[str, tuple[str, ...], int] | None = None

    @classmethod
    def clear_session_cache(cls) -> None:
        """Discard all globally cached `rembg` ONNX sessions."""
        with _SESSION_CACHE_LOCK:
            _SESSION_CACHE.clear()

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="backend",
                label="Removal Backend",
                kind=NodeParamKind.CHOICE,
                default="rembg",
                choices=REMOVE_BG_BACKENDS,
                description=(
                    "Use local rembg ONNX models or Photoshop's native Remove Background "
                    "via COM (Windows; previews fall back to rembg)."
                ),
            ),
            NodeParameterSpec(
                name="model_name",
                label="Segmentation Model (rembg)",
                kind=NodeParamKind.CHOICE,
                default="u2net_human_seg",
                choices=REMBG_MODELS,
                description=(
                    "u2netp and silueta are fastest on CPU; birefnet-general-lite/fp16 "
                    "and bria-rmbg offer sharper edges."
                ),
            ),
            NodeParameterSpec(
                name="execution_provider",
                label="ONNX Execution Provider",
                kind=NodeParamKind.CHOICE,
                default="auto",
                choices=EXECUTION_PROVIDERS,
                description=(
                    "auto prefers GPU (CUDA/DirectML/CoreML) when installed and falls "
                    "back to CPU."
                ),
            ),
            NodeParameterSpec(
                name="cache_session",
                label="Keep Model Loaded in Memory",
                kind=NodeParamKind.BOOL,
                default=True,
                description=(
                    "Reuse the loaded ONNX session across previews, Process One, "
                    "and batch runs."
                ),
            ),
            NodeParameterSpec(
                name="max_inference_size",
                label="Max Inference Dimension (px, 0 = Full)",
                kind=NodeParamKind.INT,
                default=1024,
                min_value=0,
                max_value=8192,
                description=(
                    "Downscale large images to compute the alpha mask faster, then "
                    "apply it to the full-resolution image."
                ),
            ),
            NodeParameterSpec(
                name="cpu_threads",
                label="CPU Inference Threads (0 = Auto)",
                kind=NodeParamKind.INT,
                default=0,
                min_value=0,
                max_value=64,
                description=(
                    "Limit ONNX Runtime intra-op CPU threads (0 lets ONNX Runtime "
                    "choose automatically)."
                ),
            ),
            NodeParameterSpec(
                name="post_process_mask",
                label="Smooth Mask Edges",
                kind=NodeParamKind.BOOL,
                default=False,
            ),
        ]

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    @staticmethod
    def _preferred_providers(mode: str = "auto") -> list[str]:
        normalized = str(mode or "auto").strip().lower()
        if normalized == "cpu":
            return ["CPUExecutionProvider"]

        try:
            import onnxruntime as ort  # pylint: disable=import-outside-toplevel

            available = set(ort.get_available_providers())
        except Exception:  # pylint: disable=broad-exception-caught
            return ["CPUExecutionProvider"]

        providers: list[str] = []
        if "CUDAExecutionProvider" in available:
            providers.append("CUDAExecutionProvider")
        if sys.platform == "win32" and "DmlExecutionProvider" in available:
            providers.append("DmlExecutionProvider")
        if sys.platform == "darwin" and "CoreMLExecutionProvider" in available:
            providers.append("CoreMLExecutionProvider")
        if normalized == "gpu" and not providers:
            logger.warning(
                "GPU execution requested for Remove Background, but no GPU ONNX "
                "provider is available; falling back to CPU."
            )
        if "CPUExecutionProvider" in available or not providers:
            providers.append("CPUExecutionProvider")
        return providers

    @staticmethod
    def _build_session_options(threads: int) -> Any | None:
        if threads <= 0:
            return None
        try:
            import onnxruntime as ort  # pylint: disable=import-outside-toplevel

            sess_opts = ort.SessionOptions()
            sess_opts.intra_op_num_threads = threads
            return sess_opts
        except Exception:  # pylint: disable=broad-exception-caught
            return None

    def _get_session(
        self,
        model_name: str,
        provider_mode: str = "auto",
        cpu_threads: int = 0,
        cache_session: bool = True,
    ) -> Any:
        providers = self._preferred_providers(provider_mode)
        threads = max(0, int(cpu_threads))
        cache_key = (model_name, tuple(providers), threads)

        if cache_session:
            with _SESSION_CACHE_LOCK:
                cached = _SESSION_CACHE.get(cache_key)
            if cached is not None:
                self._session = cached
                self._session_model = model_name
                self._session_key = cache_key
                return cached
        elif self._session is not None and self._session_key == cache_key:
            return self._session

        from rembg import new_session  # pylint: disable=import-outside-toplevel

        kwargs: dict[str, Any] = {"providers": providers}
        sess_opts = self._build_session_options(threads)
        if sess_opts is not None:
            kwargs["sess_opts"] = sess_opts

        logger.info(
            "Initializing rembg session '{0}' with providers {1} (threads={2}).",
            model_name,
            providers,
            threads or "auto",
        )
        session = new_session(model_name, **kwargs)

        if cache_session:
            with _SESSION_CACHE_LOCK:
                session = _SESSION_CACHE.setdefault(cache_key, session)

        self._session = session
        self._session_model = model_name
        self._session_key = cache_key
        return session

    def _remove_with_rembg(
        self,
        rgba_img: Image.Image,
        model_name: str,
        provider_mode: str,
        cpu_threads: int,
        cache_session: bool,
        max_inference_size: int,
        smooth_mask: bool,
    ) -> Image.Image:
        from rembg import remove  # pylint: disable=import-outside-toplevel

        session = self._get_session(
            model_name,
            provider_mode=provider_mode,
            cpu_threads=cpu_threads,
            cache_session=cache_session,
        )
        width, height = rgba_img.size
        if 0 < max_inference_size < max(width, height):
            scale = float(max_inference_size) / float(max(width, height))
            inf_w = max(1, int(round(width * scale)))
            inf_h = max(1, int(round(height * scale)))
            small_img = rgba_img.resize((inf_w, inf_h), Image.Resampling.LANCZOS)
            mask_img = remove(
                small_img,
                session=session,
                only_mask=True,
                post_process_mask=smooth_mask,
            )
            if not isinstance(mask_img, Image.Image):
                raise TypeError("rembg returned an unexpected non-PIL result.")
            upscaled_mask = mask_img.convert("L").resize(
                (width, height), Image.Resampling.BILINEAR
            )
            combined_alpha = ImageChops.multiply(
                rgba_img.getchannel("A"), upscaled_mask
            )
            out = rgba_img.copy()
            out.putalpha(combined_alpha)
            return out

        result_img = remove(
            rgba_img,
            session=session,
            post_process_mask=smooth_mask,
        )
        if not isinstance(result_img, Image.Image):
            raise TypeError("rembg returned an unexpected non-PIL result.")
        return result_img.convert("RGBA")

    @staticmethod
    def _remove_with_photoshop_com(rgba_img: Image.Image) -> Image.Image:
        if sys.platform != "win32":
            raise UnsupportedEngineError(
                "Photoshop COM background removal is only available on Windows."
            )

        import photoshop.api as ps_api  # pylint: disable=import-outside-toplevel

        token = uuid.uuid4().hex
        temp_dir = Path(tempfile.gettempdir())
        temp_in = temp_dir / f"psautomater_rmbg_in_{token}.png"
        temp_out = temp_dir / f"psautomater_rmbg_out_{token}.png"

        try:
            rgba_img.save(str(temp_in), format="PNG")
            app = ps_api.Application()
            try:
                app.displayDialogs = ps_api.DialogModes.DisplayNoDialogs
            except Exception:  # pylint: disable=broad-exception-caught
                pass

            try:
                prev_doc = getattr(app, "activeDocument", None)
            except Exception:  # pylint: disable=broad-exception-caught
                prev_doc = None

            doc = app.load(str(temp_in))
            try:
                try:
                    active_layer = getattr(doc, "activeLayer", None)
                    if active_layer is not None and getattr(
                        active_layer, "isBackgroundLayer", False
                    ):
                        active_layer.isBackgroundLayer = False
                except Exception:  # pylint: disable=broad-exception-caught
                    pass

                app.executeAction(
                    app.stringIDToTypeID("removeBackground"),
                    ps_api.ActionDescriptor(),
                    ps_api.DialogModes.DisplayNoDialogs,
                )
                doc.saveAs(str(temp_out), ps_api.PNGSaveOptions(), asCopy=True)
            finally:
                try:
                    doc.close(ps_api.SaveOptions.DoNotSaveChanges)
                except Exception:  # pylint: disable=broad-exception-caught
                    pass
                if prev_doc is not None:
                    try:
                        app.activeDocument = prev_doc
                    except Exception:  # pylint: disable=broad-exception-caught
                        pass

            with (
                temp_out.open("rb") as file_handle,
                Image.open(file_handle) as saved_img,
            ):
                return saved_img.convert("RGBA")
        finally:
            for path in (temp_in, temp_out):
                if path.exists():
                    try:
                        os.remove(path)
                    except OSError:
                        pass

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        payload: ImagePayload | None = inputs.get("image")
        if payload is None:
            raise ValueError("Remove Background requires an incoming Image wire.")

        rgba_img = payload.image.convert("RGBA")
        backend = str(self.get_parameter("backend", "rembg"))
        model_name = str(self.get_parameter("model_name", "u2net_human_seg"))

        if backend == "photoshop_com" and not context.is_preview:
            result_img = self._remove_with_photoshop_com(rgba_img)
            self.report(
                context,
                f"Removed background on '{payload.source_name}' using Photoshop COM.",
            )
        else:
            if backend == "photoshop_com" and context.is_preview:
                self.report(
                    context,
                    "[Preview] Photoshop COM backend is skipped in preview; using rembg.",
                )
            result_img = self._remove_with_rembg(
                rgba_img=rgba_img,
                model_name=model_name,
                provider_mode=str(self.get_parameter("execution_provider", "auto")),
                cpu_threads=int(self.get_parameter("cpu_threads", 0)),
                cache_session=bool(self.get_parameter("cache_session", True)),
                max_inference_size=int(self.get_parameter("max_inference_size", 1024)),
                smooth_mask=bool(self.get_parameter("post_process_mask", False)),
            )
            self.report(
                context,
                f"Removed background on '{payload.source_name}' using '{model_name}'.",
            )

        return {
            "image": ImagePayload(
                image=result_img,
                source_name=payload.source_name,
                metadata=dict(payload.metadata),
                row=payload.row,
            )
        }

    def teardown(self) -> None:
        self._session = None
        self._session_model = None
        self._session_key = None
