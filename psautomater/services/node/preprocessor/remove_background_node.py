from __future__ import annotations

import sys
from typing import Any, ClassVar

from loguru import logger
from PIL import Image

from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload
from psautomater.services.node.preprocessor.base import BasePreProcessor

REMBG_MODELS: tuple[str, ...] = (
    "u2net_human_seg",
    "silueta",
    "u2netp",
    "u2net",
    "birefnet-portrait",
)


class RemoveBackgroundNode(BasePreProcessor):
    """Removes image backgrounds via `rembg` with session caching and Windows DirectML."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.preprocessor.remove_background"
    NODE_NAME: ClassVar[str] = "Remove Background"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    DESCRIPTION: ClassVar[str] = (
        "Cut out foreground subjects with cached ONNX sessions and iGPU DirectML support."
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._session: Any = None
        self._session_model: str | None = None

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="model_name",
                label="Segmentation Model",
                kind=NodeParamKind.CHOICE,
                default="u2net_human_seg",
                choices=REMBG_MODELS,
                description="u2net_human_seg and silueta are tuned for fast portrait cutouts on iGPUs.",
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
    def _preferred_providers() -> list[str]:
        try:
            import onnxruntime as ort  # pylint: disable=import-outside-toplevel

            available = set(ort.get_available_providers())
        except Exception:  # pylint: disable=broad-exception-caught
            return ["CPUExecutionProvider"]

        providers: list[str] = []
        if sys.platform == "win32" and "DmlExecutionProvider" in available:
            providers.append("DmlExecutionProvider")
        if "CPUExecutionProvider" in available or not providers:
            providers.append("CPUExecutionProvider")
        return providers

    def _get_session(self, model_name: str) -> Any:
        if self._session is None or self._session_model != model_name:
            from rembg import new_session  # pylint: disable=import-outside-toplevel

            providers = self._preferred_providers()
            logger.info(
                "Initializing rembg session '{0}' with providers {1}.",
                model_name,
                providers,
            )
            self._session = new_session(model_name, providers=providers)
            self._session_model = model_name
        return self._session

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        payload: ImagePayload | None = inputs.get("image")
        if payload is None:
            raise ValueError("Remove Background requires an incoming Image wire.")

        from rembg import remove  # pylint: disable=import-outside-toplevel

        model_name = str(self.get_parameter("model_name", "u2net_human_seg"))
        smooth_mask = bool(self.get_parameter("post_process_mask", False))
        session = self._get_session(model_name)

        result_img = remove(
            payload.image.convert("RGBA"),
            session=session,
            post_process_mask=smooth_mask,
        )
        if not isinstance(result_img, Image.Image):
            raise TypeError("rembg returned an unexpected non-PIL result.")

        self.report(
            context,
            f"Removed background on '{payload.source_name}' using '{model_name}'.",
        )
        return {
            "image": ImagePayload(
                image=result_img.convert("RGBA"),
                source_name=payload.source_name,
                metadata=dict(payload.metadata),
                row=payload.row,
            )
        }

    def teardown(self) -> None:
        self._session = None
        self._session_model = None
