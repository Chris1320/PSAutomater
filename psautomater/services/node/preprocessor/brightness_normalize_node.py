from __future__ import annotations

import math
from typing import Any, ClassVar

import cv2
import numpy as np
from PIL import Image

from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload
from psautomater.services.node.preprocessor.base import BasePreProcessor


class BrightnessNormalizeNode(BasePreProcessor):
    """Normalizes portrait brightness via percentile contrast stretch and gamma LUT."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.preprocessor.brightness_normalize"
    NODE_NAME: ClassVar[str] = "Brightness & Contrast Normalize"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    DESCRIPTION: ClassVar[str] = (
        "Standardize dynamic range and midtone gamma brightness with shadow denoising."
    )

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="target_percentage",
                label="Target Brightness (%)",
                kind=NodeParamKind.INT,
                default=55,
                min_value=1,
                max_value=99,
            ),
            NodeParameterSpec(
                name="soft_stretch",
                label="Enable Soft Contrast Stretch",
                kind=NodeParamKind.BOOL,
                default=True,
            ),
            NodeParameterSpec(
                name="black_point",
                label="Black Point (0-255)",
                kind=NodeParamKind.FLOAT,
                default=25.0,
                min_value=0.0,
                max_value=127.0,
            ),
            NodeParameterSpec(
                name="white_point",
                label="White Point (0-255)",
                kind=NodeParamKind.FLOAT,
                default=230.0,
                min_value=128.0,
                max_value=255.0,
            ),
        ]

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    @staticmethod
    def normalize_bgr(
        bgr_image: np.ndarray,
        target_percentage: int,
        apply_soft_stretch: bool,
        black_point: float,
        white_point: float,
    ) -> np.ndarray:
        """Apply PSIDAutoPrepare soft contrast stretch, gamma LUT, and shadow denoising."""
        working = bgr_image.copy()
        if apply_soft_stretch:
            gray = cv2.cvtColor(working, cv2.COLOR_BGR2GRAY)
            p1, p99 = np.percentile(gray, (1, 99))
            dynamic_range = float(p99 - p1)
            if dynamic_range > 0.0:
                alpha = (white_point - black_point) / dynamic_range
                beta = black_point - (float(p1) * alpha)
                working = cv2.convertScaleAbs(working, alpha=alpha, beta=beta)

        gray = cv2.cvtColor(working, cv2.COLOR_BGR2GRAY)
        current_mean = float(cv2.mean(gray)[0])
        if current_mean <= 1.0 or current_mean >= 254.0:
            return working

        clamped_pct = max(1, min(99, int(target_percentage)))
        target_mean = (clamped_pct / 100.0) * 255.0
        gamma = math.log(target_mean / 255.0) / math.log(current_mean / 255.0)
        lut = np.array(
            [((i / 255.0) ** gamma) * 255.0 for i in range(256)],
            dtype=np.uint8,
        )
        normalized = cv2.LUT(working, lut)
        if gamma < 0.8:
            normalized = cv2.bilateralFilter(
                normalized, d=5, sigmaColor=25, sigmaSpace=25
            )
        return normalized

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        payload: ImagePayload | None = inputs.get("image")
        if payload is None:
            raise ValueError(
                "Brightness & Contrast Normalize requires an incoming Image wire."
            )

        rgba = np.array(payload.image.convert("RGBA"))
        alpha_chan = rgba[:, :, 3:4]
        bgr = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR)

        target_pct = int(self.get_parameter("target_percentage", 55))
        soft_stretch = bool(self.get_parameter("soft_stretch", True))
        black_pt = float(self.get_parameter("black_point", 25.0))
        white_pt = float(self.get_parameter("white_point", 230.0))

        normalized_bgr = self.normalize_bgr(
            bgr, target_pct, soft_stretch, black_pt, white_pt
        )
        normalized_rgb = cv2.cvtColor(normalized_bgr, cv2.COLOR_BGR2RGB)
        merged_rgba = np.concatenate([normalized_rgb, alpha_chan], axis=2)

        self.report(
            context,
            f"Normalized '{payload.source_name}' to {target_pct}% target brightness.",
        )
        return {
            "image": ImagePayload(
                image=Image.fromarray(merged_rgba, mode="RGBA"),
                source_name=payload.source_name,
                metadata=dict(payload.metadata),
                row=payload.row,
            )
        }
