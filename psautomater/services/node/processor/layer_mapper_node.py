from __future__ import annotations

import re
from pathlib import Path
from typing import Any, ClassVar, override

from psautomater.models.engine import EngineKind, ImageFitMode
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload, PSDSessionPayload
from psautomater.services.node.base import BaseNode
from psautomater.services.template_expr import render_template
from psautomater.services.util import (
    parse_fit_mode,
    resolve_row_file_path,
    resolve_row_payload,
)

_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
)


def make_image_port_name(layer_name: str) -> str:
    """Create a deterministic dynamic port key for an image-wired PSD layer."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", layer_name).strip("_") or "layer"
    return f"img_{cleaned}"


class LayerMapperNode(BaseNode):
    """Multi-layer `{column}` and dynamic `ImagePayload` wire mapper."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.processor.layer_mapper"
    NODE_NAME: ClassVar[str] = "Layer Mapper"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.PROCESSOR
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    ENGINE_KIND: ClassVar[EngineKind | None] = None
    ICON_NAME: ClassVar[str] = "processor_node"
    DESCRIPTION: ClassVar[str] = (
        "Bind multiple text and image PSD layers using {column} templates and Image wires."
    )

    @override
    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="layer_templates",
                label="Layer Templates",
                kind=NodeParamKind.JSON_DICT,
                default={},
                description="Mapping of PSD layer name to {column} template string.",
            ),
            NodeParameterSpec(
                name="wired_image_layers",
                label="Wired Image Layers",
                kind=NodeParamKind.JSON_DICT,
                default={},
                description="Mapping of dynamic input port name to PSD image layer name.",
            ),
            NodeParameterSpec(
                name="preserve_bounds",
                label="Preserve Original Layer Bounds",
                kind=NodeParamKind.BOOL,
                default=True,
            ),
            NodeParameterSpec(
                name="image_fit_mode",
                label="Default Image Fit Mode",
                kind=NodeParamKind.CHOICE,
                default=ImageFitMode.FIT.value,
                choices=tuple(mode.value for mode in ImageFitMode),
                description="Default fitting mode for image replacements: fit, stretch, or none.",
            ),
            NodeParameterSpec(
                name="layer_fit_modes",
                label="Layer Fit Modes",
                kind=NodeParamKind.JSON_DICT,
                default={},
                description="Per-layer fit mode overrides.",
            ),
        ]

    @override
    def input_ports(self) -> list[NodePortSpec]:
        ports = [
            NodePortSpec(name="psd", port_type=NodePortType.PSD_SESSION, label="PSD"),
            NodePortSpec(
                name="row", port_type=NodePortType.ROW, label="Row", optional=True
            ),
        ]
        wired_layers = self.get_parameter("wired_image_layers", {})
        if isinstance(wired_layers, dict):
            for port_key, layer_name in wired_layers.items():
                ports.append(
                    NodePortSpec(
                        name=str(port_key),
                        port_type=NodePortType.IMAGE,
                        label=f"Image: {layer_name}",
                        optional=True,
                    )
                )
        return ports

    @override
    def output_ports(self) -> list[NodePortSpec]:
        return [
            NodePortSpec(name="psd", port_type=NodePortType.PSD_SESSION, label="PSD")
        ]

    @override
    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        psd_payload: PSDSessionPayload | None = inputs.get("psd")
        if psd_payload is None:
            raise ValueError(f"{self.name} requires an incoming PSD wire.")

        session = psd_payload.session
        row_payload = resolve_row_payload(inputs)
        row_values = row_payload.template_values() if row_payload is not None else {}
        preserve_bounds = bool(self.get_parameter("preserve_bounds", True))
        default_fit = str(self.get_parameter("image_fit_mode", ImageFitMode.FIT.value))
        raw_layer_fits = self.get_parameter("layer_fit_modes", {})
        layer_fits: dict[str, Any] = (
            dict(raw_layer_fits) if isinstance(raw_layer_fits, dict) else {}
        )

        layers_by_name = {layer.name: layer for layer in session.get_layers()}
        wired_handled_layers: set[str] = set()
        applied_count = 0

        wired_layers = self.get_parameter("wired_image_layers", {})
        if isinstance(wired_layers, dict):
            for port_key, layer_name_raw in wired_layers.items():
                layer_name = str(layer_name_raw)
                img_payload: ImagePayload | None = inputs.get(str(port_key))
                if img_payload is not None:
                    fit_mode = parse_fit_mode(
                        str(layer_fits.get(layer_name, default_fit))
                    )
                    session.replace_image(
                        layer_name,
                        img_payload.image,
                        preserve_bounds=preserve_bounds,
                        fit_mode=fit_mode,
                    )
                    wired_handled_layers.add(layer_name)
                    applied_count += 1

        templates = self.get_parameter("layer_templates", {})
        if isinstance(templates, dict):
            for layer_name_raw, expr in templates.items():
                layer_name = str(layer_name_raw)
                if layer_name in wired_handled_layers or not expr:
                    continue

                rendered_val = render_template(expr, row_values)
                layer_meta = layers_by_name.get(layer_name)
                if layer_meta is None:
                    raise KeyError(
                        f"Mapped layer '{layer_name}' was not found in '{psd_payload.template_path.name}'."
                    )

                is_image_layer = (
                    layer_meta.kind
                    in (
                        "pixel",
                        "smartobject",
                    )
                    or Path(rendered_val).suffix.lower() in _IMAGE_EXTENSIONS
                )

                if is_image_layer:
                    if not rendered_val.strip():
                        continue
                    img_path = resolve_row_file_path(
                        rendered_val.strip(), row_payload, context
                    )
                    fit_mode = parse_fit_mode(
                        str(layer_fits.get(layer_name, default_fit))
                    )
                    session.replace_image(
                        layer_name,
                        img_path,
                        preserve_bounds=preserve_bounds,
                        fit_mode=fit_mode,
                    )
                    applied_count += 1
                elif layer_meta.kind == "type":
                    session.replace_text(layer_name, rendered_val)
                    applied_count += 1

        self.report(
            context,
            f"Applied {applied_count} layer update(s) on '{psd_payload.template_path.name}'.",
        )
        return {"psd": psd_payload}
