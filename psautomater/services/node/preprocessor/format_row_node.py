from __future__ import annotations

from typing import Any, ClassVar, override

from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import RowPayload
from psautomater.services.node.preprocessor.base import BasePreProcessor
from psautomater.services.template_expr import render_template


class FormatRowNode(BasePreProcessor):
    """Cleans, normalizes, and derives `{column}` values on incoming `RowPayload` wires."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.preprocessor.format_row"
    NODE_NAME: ClassVar[str] = "Format Row Values"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    DESCRIPTION: ClassVar[str] = (
        "Trim whitespace, change text casing, and compute derived spreadsheet columns."
    )

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="trim_whitespace",
                label="Trim Leading & Trailing Whitespace",
                kind=NodeParamKind.BOOL,
                default=True,
            ),
            NodeParameterSpec(
                name="case_mode",
                label="Text Case Normalization",
                kind=NodeParamKind.CHOICE,
                default="none",
                choices=("none", "upper", "lower", "title"),
            ),
            NodeParameterSpec(
                name="target_columns",
                label="Target Columns (comma-separated, blank = all)",
                kind=NodeParamKind.STRING,
                default="",
            ),
            NodeParameterSpec(
                name="computed_fields",
                label="Computed / Overridden Columns",
                kind=NodeParamKind.JSON_DICT,
                default={},
                description="JSON mapping of column name to {column} template expression.",
            ),
        ]

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="row", port_type=NodePortType.ROW, label="Row")]

    @override
    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="row", port_type=NodePortType.ROW, label="Row")]

    @override
    def provided_columns(self) -> list[str]:
        computed = self.get_parameter("computed_fields", {})
        if isinstance(computed, dict):
            return [str(k) for k in computed.keys()]
        return []

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        row_payload: RowPayload | None = inputs.get("row")
        if row_payload is None:
            raise ValueError("Format Row Values requires an incoming Row wire.")

        trim = bool(self.get_parameter("trim_whitespace", True))
        case_mode = str(self.get_parameter("case_mode", "none"))
        raw_targets = str(self.get_parameter("target_columns", "")).strip()
        target_set = {col.strip() for col in raw_targets.split(",") if col.strip()}

        updated = dict(row_payload.values)
        for key, val in list(updated.items()):
            if target_set and key not in target_set:
                continue
            if isinstance(val, str):
                text = val.strip() if trim else val
                if case_mode == "upper":
                    text = text.upper()
                elif case_mode == "lower":
                    text = text.lower()
                elif case_mode == "title":
                    text = text.title()
                updated[key] = text

        computed = self.get_parameter("computed_fields", {})
        if isinstance(computed, dict):
            for new_col, expr in computed.items():
                updated[str(new_col)] = render_template(expr, updated)

        columns = list(dict.fromkeys(list(row_payload.columns) + list(updated.keys())))
        self.report(
            context,
            f"Formatted row #{row_payload.row_index + 1} ({len(updated)} fields).",
        )
        return {
            "row": RowPayload(
                values=updated,
                row_index=row_payload.row_index,
                base_dir=row_payload.base_dir,
                columns=columns,
            )
        }
