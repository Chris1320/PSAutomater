from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, override

from psautomater.models.engine import EngineKind, OutputFileFormat
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import PSDSessionPayload, RowPayload
from psautomater.services.node.base import BaseNode
from psautomater.services.template_expr import render_template
from psautomater.services.util import resolve_row_payload


class SaveFileNode(BaseNode):
    """Exports processed PSD documents to PSD or raster image formats."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.output.save_file"
    NODE_NAME: ClassVar[str] = "Save File"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.OUTPUT
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    ENGINE_KIND: ClassVar[EngineKind | None] = None
    ICON_NAME: ClassVar[str] = "output"
    DESCRIPTION: ClassVar[str] = (
        "Export the processed PSD document to PSD, PNG, JPG, BMP, WebP, or TIFF."
    )

    @override
    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="output_dir",
                label="Output Directory",
                kind=NodeParamKind.DIR_PATH,
                default="",
                is_path=True,
            ),
            NodeParameterSpec(
                name="filename_template",
                label="Filename Template (without or with extension)",
                kind=NodeParamKind.STRING,
                default="output_{row_number}",
                description="Supports {column_name} and {row_number} placeholders.",
            ),
            NodeParameterSpec(
                name="file_format",
                label="Output Format",
                kind=NodeParamKind.CHOICE,
                default=OutputFileFormat.PSD.value,
                choices=tuple(fmt.value for fmt in OutputFileFormat),
            ),
            NodeParameterSpec(
                name="dpi",
                label="Print DPI (Raster Exports)",
                kind=NodeParamKind.INT,
                default=300,
                min_value=72,
                max_value=1200,
            ),
            NodeParameterSpec(
                name="quality",
                label="JPEG / WebP Quality (1-100)",
                kind=NodeParamKind.INT,
                default=95,
                min_value=1,
                max_value=100,
            ),
        ]

    @override
    def input_ports(self) -> list[NodePortSpec]:
        return [
            NodePortSpec(name="psd", port_type=NodePortType.PSD_SESSION, label="PSD"),
            NodePortSpec(
                name="row", port_type=NodePortType.ROW, label="Row", optional=True
            ),
        ]

    @override
    def output_ports(self) -> list[NodePortSpec]:
        return []

    @staticmethod
    def _parse_output_format(raw_ext: str) -> OutputFileFormat | None:
        normalized = raw_ext.strip().lower().lstrip(".")
        aliases = {"jpeg": OutputFileFormat.JPG, "tif": OutputFileFormat.TIFF}
        if normalized in aliases:
            return aliases[normalized]

        try:
            return OutputFileFormat(normalized)

        except ValueError:
            return None

    def _resolve_target(
        self, row_payload: RowPayload | None, context: ExecutionContext
    ) -> tuple[Path, OutputFileFormat]:
        raw_dir = str(self.get_parameter("output_dir", "")).strip()
        if not raw_dir:
            if context.is_preview:
                out_dir = context.pipeline_dir or Path.cwd() / "output"

            else:
                raise ValueError("Output directory is not configured on Save File.")

        else:
            out_dir = Path(raw_dir)
            if not out_dir.is_absolute() and context.pipeline_dir is not None:
                out_dir = context.pipeline_dir / out_dir

        row_values = (
            row_payload.template_values()
            if row_payload is not None
            else {"row_index": context.row_index, "row_number": context.row_index + 1}
        )

        name_tpl = str(
            self.get_parameter("filename_template", "output_{row_number}")
        ).strip()
        if not name_tpl:
            raise ValueError("Output filename template is empty.")

        rendered_name = render_template(name_tpl, row_values).strip()
        if not rendered_name:
            raise ValueError("Rendered output filename is empty.")

        raw_fmt = str(self.get_parameter("file_format", OutputFileFormat.PSD.value))
        param_fmt = self._parse_output_format(raw_fmt) or OutputFileFormat.PSD

        target = out_dir / rendered_name
        suffix_fmt = self._parse_output_format(target.suffix)
        if suffix_fmt is not None:
            return target, suffix_fmt

        return target.with_suffix(f".{param_fmt.value}"), param_fmt

    @override
    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        psd_payload: PSDSessionPayload | None = inputs.get("psd")
        if psd_payload is None:
            raise ValueError(f"{self.name} requires an incoming PSD wire.")

        row_payload = resolve_row_payload(inputs)
        target, file_format = self._resolve_target(row_payload, context)

        if context.is_preview:
            self.report(context, f"[Preview] Target output path: {target}")
            return {}

        dpi = int(self.get_parameter("dpi", 300))
        quality = int(self.get_parameter("quality", 95))
        saved_path = psd_payload.session.save_as(
            target, extension=file_format, dpi=dpi, quality=quality
        )
        self.report(context, f"Saved output to '{saved_path}'.")
        return {}
