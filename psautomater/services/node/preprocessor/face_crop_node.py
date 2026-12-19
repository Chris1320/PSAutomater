from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import cv2
import numpy as np
from PIL import Image

from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload
from psautomater.services import info
from psautomater.services.node.preprocessor.base import BasePreProcessor


class FaceCropNode(BasePreProcessor):
    """Crops portraits into 1:1 squares around detected faces using OpenCV YuNet."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.preprocessor.face_crop"
    NODE_NAME: ClassVar[str] = "Face Crop"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    DESCRIPTION: ClassVar[str] = (
        "Detect faces with YuNet and crop to a centered 1:1 square with fallback."
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._detector: Any = None
        self._detector_threshold: float | None = None

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="target_size",
                label="Target Square Size (px)",
                kind=NodeParamKind.INT,
                default=2048,
                min_value=64,
                max_value=8192,
            ),
            NodeParameterSpec(
                name="padding_ratio",
                label="Face Padding Ratio",
                kind=NodeParamKind.FLOAT,
                default=0.6,
                min_value=0.0,
                max_value=3.0,
                description="Fraction of detected face height added around all sides.",
            ),
            NodeParameterSpec(
                name="score_threshold",
                label="Detection Score Threshold",
                kind=NodeParamKind.FLOAT,
                default=0.6,
                min_value=0.1,
                max_value=0.99,
            ),
            NodeParameterSpec(
                name="max_inference_size",
                label="Max Inference Dimension (px)",
                kind=NodeParamKind.INT,
                default=1024,
                min_value=320,
                max_value=8192,
                description=(
                    "Downscale large images for YuNet face detection so "
                    "high-resolution photos detect reliably without score degradation."
                ),
            ),
            NodeParameterSpec(
                name="log_missing_faces",
                label="Log Missing Faces to File",
                kind=NodeParamKind.BOOL,
                default=False,
            ),
            NodeParameterSpec(
                name="missing_faces_log_path",
                label="Missing Faces Log Path",
                kind=NodeParamKind.STRING,
                default="no_face_detected.txt",
                is_path=True,
            ),
        ]

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="image", port_type=NodePortType.IMAGE, label="Image")]

    def _get_detector(self, threshold: float) -> Any:
        if self._detector is None or self._detector_threshold != threshold:
            model_path = info.YUNET_MODEL_PATH
            if not model_path.is_file():
                raise FileNotFoundError(
                    f"Bundled YuNet model missing at '{model_path}'."
                )
            self._detector = cv2.FaceDetectorYN.create(
                model=str(model_path),
                config="",
                input_size=(320, 320),
                score_threshold=float(threshold),
                nms_threshold=0.3,
                top_k=5000,
            )
            self._detector_threshold = threshold
        return self._detector

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        payload: ImagePayload | None = inputs.get("image")
        if payload is None:
            raise ValueError("Face Crop requires an incoming Image wire.")

        rgba_arr = np.array(payload.image.convert("RGBA"))
        bgr_arr = cv2.cvtColor(rgba_arr[:, :, :3], cv2.COLOR_RGB2BGR)
        height, width = bgr_arr.shape[:2]

        target_size = max(64, int(self.get_parameter("target_size", 2048)))
        padding_ratio = max(0.0, float(self.get_parameter("padding_ratio", 0.6)))
        threshold = float(self.get_parameter("score_threshold", 0.6))
        max_inference_size = int(self.get_parameter("max_inference_size", 1024))

        if 0 < max_inference_size < max(width, height):
            scale = float(max_inference_size) / float(max(width, height))
            det_w = max(1, int(round(width * scale)))
            det_h = max(1, int(round(height * scale)))
            det_bgr = cv2.resize(bgr_arr, (det_w, det_h), interpolation=cv2.INTER_AREA)
        else:
            scale = 1.0
            det_w, det_h = width, height
            det_bgr = bgr_arr

        detector = self._get_detector(threshold)
        detector.setInputSize((det_w, det_h))
        _, faces = detector.detect(det_bgr)

        if faces is not None and len(faces) > 0:
            primary_face = max(faces, key=lambda f: float(f[2] * f[3]))
            fx = max(0, min(width - 1, int(round(float(primary_face[0]) / scale))))
            fy = max(0, min(height - 1, int(round(float(primary_face[1]) / scale))))
            fw = max(1, min(width - fx, int(round(float(primary_face[2]) / scale))))
            fh = max(1, min(height - fy, int(round(float(primary_face[3]) / scale))))
            padding = int(fh * padding_ratio)
            crop_x1 = max(0, fx - padding)
            crop_y1 = max(0, fy - padding)
            crop_x2 = min(width, fx + fw + padding)
            crop_y2 = min(height, fy + fh + padding)

            crop_w = max(1, crop_x2 - crop_x1)
            crop_h = max(1, crop_y2 - crop_y1)
            square = min(crop_w, crop_h)
            crop_x1 += (crop_w - square) // 2
            crop_y1 += (crop_h - square) // 2
            cropped = rgba_arr[crop_y1 : crop_y1 + square, crop_x1 : crop_x1 + square]
            face_detected = True
            self.report(
                context,
                f"Detected face in '{payload.source_name}' and cropped to {target_size}x{target_size}.",
            )
        else:
            min_dim = min(width, height)
            cx1 = (width - min_dim) // 2
            cy1 = (height - min_dim) // 2
            cropped = rgba_arr[cy1 : cy1 + min_dim, cx1 : cx1 + min_dim]
            face_detected = False
            self.report(
                context,
                f"No face detected in '{payload.source_name}'; applied center-crop fallback.",
            )
            if (
                bool(self.get_parameter("log_missing_faces", False))
                and not context.is_preview
            ):
                raw_log = str(
                    self.get_parameter("missing_faces_log_path", "no_face_detected.txt")
                ).strip()
                if raw_log:
                    log_path = Path(raw_log)
                    if not log_path.is_absolute() and context.pipeline_dir is not None:
                        log_path = context.pipeline_dir / log_path
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    with log_path.open("a", encoding="utf-8") as handle:
                        handle.write(f"{payload.source_name}\n")

        context.flags["face_detected"] = face_detected
        resized = cv2.resize(
            cropped, (target_size, target_size), interpolation=cv2.INTER_LANCZOS4
        )
        out_meta = dict(payload.metadata)
        out_meta["face_detected"] = face_detected
        return {
            "image": ImagePayload(
                image=Image.fromarray(resized, mode="RGBA"),
                source_name=payload.source_name,
                metadata=out_meta,
                row=payload.row,
            )
        }

    def teardown(self) -> None:
        self._detector = None
        self._detector_threshold = None
