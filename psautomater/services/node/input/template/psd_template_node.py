from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, override

from psautomater.models.engine import EngineKind
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import PSDSessionPayload
from psautomater.services.backends import PSDSession, open_psd_session
from psautomater.services.node.base import BaseNode


class PSDTemplateNode(BaseNode):
    """Loads a Photoshop (.psd) template document using the active pipeline engine."""

    NODE_TYPE_ID: ClassVar[str] = "psautomater.input.psd_template"
    NODE_NAME: ClassVar[str] = "PSD Template"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.INPUT
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 0, 0)
    ENGINE_KIND: ClassVar[EngineKind | None] = None
    ICON_NAME: ClassVar[str] = "psd"
    DESCRIPTION: ClassVar[str] = (
        "Load a Photoshop (.psd) template document using the active pipeline engine."
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._active_session: PSDSession | None = None
        self._active_path: Path | None = None
        self._active_engine: EngineKind | None = None

    @override
    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec(
                name="template_path",
                label="PSD Template File",
                kind=NodeParamKind.FILE_OPEN,
                default="",
                file_filter="Photoshop Files (*.psd)",
                is_path=True,
            ),
        ]

    @override
    def output_ports(self) -> list[NodePortSpec]:
        return [
            NodePortSpec(name="psd", port_type=NodePortType.PSD_SESSION, label="PSD")
        ]

    @override
    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        raw_path = str(self.get_parameter("template_path", "")).strip()
        if not raw_path:
            raise ValueError("PSD template file path is not configured.")

        resolved = Path(raw_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"PSD template file not found: {resolved}")

        if context.is_preview:
            preview_session, actual_engine = open_psd_session(
                context.engine, resolved, is_preview=True
            )
            self.report(context, f"Loaded preview template '{resolved.name}'.")
            return {
                "psd": PSDSessionPayload(
                    engine=actual_engine,
                    session=preview_session,
                    template_path=resolved,
                )
            }

        if (
            self._active_session is None
            or self._active_path != resolved
            or self._active_engine != context.engine
        ):
            if self._active_session is not None:
                self._active_session.close()
            session, actual_engine = open_psd_session(
                context.engine, resolved, is_preview=False
            )
            self._active_session = session
            self._active_path = resolved
            self._active_engine = actual_engine
            self.report(context, f"Opened PSD template '{resolved.name}'.")

        else:
            self._active_session.reset()

        return {
            "psd": PSDSessionPayload(
                engine=self._active_engine or context.engine,
                session=self._active_session,
                template_path=resolved,
            )
        }

    @override
    def teardown(self) -> None:
        if self._active_session is not None:
            self._active_session.close()
            self._active_session = None
            self._active_path = None
            self._active_engine = None
