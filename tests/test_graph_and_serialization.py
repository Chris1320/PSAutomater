from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock

import pytest
from PIL import Image

from psautomater.exceptions import (
    NodeVersionMismatchError,
    PipelineValidationError,
    UnsupportedEngineError,
)
from psautomater.models.engine import EngineKind
from psautomater.models.error import NodeErrorPolicy
from psautomater.models.execution import ExecutionContext
from psautomater.models.node import NodePortSpec, NodePortType
from psautomater.models.node.category import NodeCategory
from psautomater.models.node.parameter import NodeParameterSpec, NodeParamKind
from psautomater.models.payload import ImagePayload, PSDSessionPayload
from psautomater.services.node.base import BaseNode
from psautomater.services.node.input import PSDTemplateNode, SpreadsheetNode
from psautomater.services.node.output import SaveFileNode
from psautomater.services.node.preprocessor.base import BasePreProcessor
from psautomater.services.node.preprocessor.format_row_node import FormatRowNode
from psautomater.services.node.preprocessor.load_image_node import LoadImageNode
from psautomater.services.node.preprocessor.photoshop_remove_background_node import (
    PhotoshopRemoveBackgroundNode,
)
from psautomater.services.node.preprocessor.resize_image_node import ResizeImageNode
from psautomater.services.node.processor import LayerMapperNode, make_image_port_name
from psautomater.services.node.registry import NodeRegistry, create_default_registry
from psautomater.services.pipeline.pipeline_graph import PipelineGraph


class _DummyCustomPreProcessor(BasePreProcessor):
    NODE_TYPE_ID: ClassVar[str] = "custom.preprocessors.dummy"
    NODE_NAME: ClassVar[str] = "Dummy Preprocessor"
    NODE_VERSION: ClassVar[tuple[int, int, int]] = (1, 2, 0)

    def input_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="row", port_type=NodePortType.ROW)]

    def output_ports(self) -> list[NodePortSpec]:
        return [NodePortSpec(name="row", port_type=NodePortType.ROW)]

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        return inputs


class _InvalidCustomProcessor(BaseNode):
    NODE_TYPE_ID: ClassVar[str] = "custom.processors.forbidden"
    NODE_NAME: ClassVar[str] = "Forbidden Processor"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.PROCESSOR

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        return inputs


class _WrongCategoryPreProcessor(BasePreProcessor):
    NODE_TYPE_ID: ClassVar[str] = "custom.preprocessors.bad_category"
    NODE_NAME: ClassVar[str] = "Bad Category"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.OUTPUT

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        return inputs


class _EngineLockedPreProcessor(BasePreProcessor):
    NODE_TYPE_ID: ClassVar[str] = "custom.preprocessors.com_only"
    NODE_NAME: ClassVar[str] = "Engine Locked"
    ENGINE_KIND: ClassVar[EngineKind | None] = EngineKind.COM

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        return inputs


class _COMOnlyNode(BaseNode):
    NODE_TYPE_ID: ClassVar[str] = "test.com_only"
    NODE_NAME: ClassVar[str] = "COM Only Node"
    NODE_CATEGORY: ClassVar[NodeCategory] = NodeCategory.PROCESSOR
    ENGINE_KIND: ClassVar[EngineKind | None] = EngineKind.COM

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.teardown_calls = 0

    def teardown(self) -> None:
        self.teardown_calls += 1

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        return inputs


class _CoercionTestNode(BaseNode):
    NODE_TYPE_ID: ClassVar[str] = "test.coercion"
    NODE_NAME: ClassVar[str] = "Coercion Node"

    def parameter_specs(self) -> list[NodeParameterSpec]:
        return [
            NodeParameterSpec("i", "Int", NodeParamKind.INT, 1),
            NodeParameterSpec("f", "Float", NodeParamKind.FLOAT, 1.5),
            NodeParameterSpec("b", "Bool", NodeParamKind.BOOL, False),
            NodeParameterSpec("s", "Str", NodeParamKind.STRING, "abc"),
            NodeParameterSpec("d", "Dict", NodeParamKind.JSON_DICT, {"a": "1"}),
        ]

    def input_ports(self) -> list[NodePortSpec]:
        return [
            NodePortSpec("img", NodePortType.IMAGE),
            NodePortSpec("psd", NodePortType.PSD_SESSION),
        ]

    def output_ports(self) -> list[NodePortSpec]:
        return [
            NodePortSpec("img_out", NodePortType.IMAGE),
            NodePortSpec("psd_out", NodePortType.PSD_SESSION),
            NodePortSpec("row_out", NodePortType.ROW),
        ]

    def process(
        self, inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        return inputs


def test_base_node_coercion_passthrough_report_and_preview() -> None:
    """Verify `BaseNode` parameter coercion, dict isolation, passthrough, report, and preview."""
    node = _CoercionTestNode(
        node_id="n1",
        parameters={
            "i": "42",
            "f": "2.5",
            "b": 1,
            "s": 99,
            "d": {"x": "y"},
            "extra": None,
        },
    )
    assert node.version_str() == "1.0.0"
    assert node.get_parameter("i") == 42
    assert node.get_parameter("f") == 2.5
    assert node.get_parameter("b") is True
    assert node.get_parameter("s") == "99"
    assert node.get_parameter("d") == {"x": "y"}
    assert node.get_parameter("extra") is None
    assert node.get_parameter("missing", "fallback") == "fallback"

    other = _CoercionTestNode()
    other.parameters["d"]["mutated"] = "yes"
    assert "mutated" not in _CoercionTestNode().parameters["d"]

    reported: list[tuple[str, str]] = []
    ctx = ExecutionContext(
        engine=EngineKind.PSDTOOLS,
        report_callback=lambda nid, msg: reported.append((nid, msg)),
    )
    node.report(ctx, "hello")
    assert reported == [("n1", "hello")]

    img = Image.new("RGBA", (8, 8), (10, 20, 30, 255))
    img_payload = ImagePayload(image=img)
    fake_session = MagicMock()
    fake_session.render_preview.return_value = img
    psd_payload = PSDSessionPayload(
        engine=EngineKind.PSDTOOLS,
        session=fake_session,
        template_path=Path("t.psd"),
    )
    passed = node.passthrough({"img": img_payload, "psd": psd_payload})
    assert passed == {"img_out": img_payload, "psd_out": psd_payload}

    img_preview = node.render_preview({"img_out": img_payload}, {}, ctx)
    assert img_preview is not None and img_preview.size == (8, 8)
    psd_preview = node.render_preview({"psd_out": psd_payload}, {}, ctx)
    assert psd_preview is img
    assert node.render_preview({}, {}, ctx) is None


def test_registry_enforces_rules_and_provides_builtin_catalog() -> None:
    """Verify `NodeRegistry` built-in registration, custom preprocessor guards, and filtering."""
    registry = create_default_registry()
    assert len(registry.all_classes()) == 14
    assert PhotoshopRemoveBackgroundNode in registry.nodes_for_engine(
        EngineKind.COM, NodeCategory.PREPROCESSOR
    )
    assert PhotoshopRemoveBackgroundNode in registry.nodes_for_engine(
        EngineKind.PSDTOOLS, NodeCategory.PREPROCESSOR
    )
    assert registry.starter_type_ids() == (
        SpreadsheetNode.NODE_TYPE_ID,
        PSDTemplateNode.NODE_TYPE_ID,
        LayerMapperNode.NODE_TYPE_ID,
        SaveFileNode.NODE_TYPE_ID,
    )

    registry.register_preprocessor(_DummyCustomPreProcessor)
    assert registry.get("custom.preprocessors.dummy") is _DummyCustomPreProcessor

    with pytest.raises(KeyError):
        registry.get("does.not.exist")

    with pytest.raises(ValueError):
        registry.register_preprocessor(_DummyCustomPreProcessor)

    with pytest.raises(TypeError):
        registry.register_preprocessor("not_a_class")  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        registry.register_preprocessor(_InvalidCustomProcessor)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        registry.register_preprocessor(_WrongCategoryPreProcessor)

    with pytest.raises(ValueError):
        registry.register_preprocessor(_EngineLockedPreProcessor)

    class _NoIdNode(BaseNode):
        def process(
            self, inputs: dict[str, Any], context: ExecutionContext
        ) -> dict[str, Any]:
            return inputs

    empty_registry = NodeRegistry()
    with pytest.raises(ValueError):
        empty_registry.register_builtin(_NoIdNode)

    assert _COMOnlyNode not in registry.nodes_for_engine(EngineKind.PSDTOOLS)
    registry.register_builtin(_COMOnlyNode)
    assert _COMOnlyNode in registry.nodes_for_engine(
        EngineKind.COM, NodeCategory.PROCESSOR
    )
    assert _COMOnlyNode not in registry.nodes_for_engine(EngineKind.PSDTOOLS)


def test_graph_validation_connections_cycles_and_engine_switching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify DAG invariants on engine lock, port types, cycle rollback, and `set_engine`."""
    graph = PipelineGraph(engine=EngineKind.PSDTOOLS)

    with pytest.raises(PipelineValidationError):
        graph.add_node(_COMOnlyNode())

    sheet = graph.add_node(SpreadsheetNode())
    fmt1 = graph.add_node(FormatRowNode())
    fmt2 = graph.add_node(FormatRowNode())
    resizer = graph.add_node(ResizeImageNode())

    with pytest.raises(PipelineValidationError):
        graph.add_node(SpreadsheetNode(node_id=sheet.node_id))

    with pytest.raises(PipelineValidationError):
        graph.connect(sheet.node_id, "row", sheet.node_id, "row")

    with pytest.raises(PipelineValidationError):
        graph.connect("missing", "row", fmt1.node_id, "row")

    with pytest.raises(PipelineValidationError):
        graph.connect(sheet.node_id, "no_port", fmt1.node_id, "row")

    with pytest.raises(PipelineValidationError):
        graph.connect(sheet.node_id, "row", resizer.node_id, "image")

    graph.connect(sheet.node_id, "row", fmt1.node_id, "row")
    graph.connect(fmt1.node_id, "row", fmt2.node_id, "row")
    # Single inbound per port replaces existing connection
    graph.connect(sheet.node_id, "row", fmt2.node_id, "row")
    assert len(graph.incoming_connections(fmt2.node_id)) == 1
    assert graph.incoming_connections(fmt2.node_id)[0].from_node == sheet.node_id

    graph.connect(fmt1.node_id, "row", fmt2.node_id, "row")
    with pytest.raises(PipelineValidationError):
        graph.connect(fmt2.node_id, "row", fmt1.node_id, "row")

    order = graph.topological_order()
    assert (
        order.index(sheet.node_id)
        < order.index(fmt1.node_id)
        < order.index(fmt2.node_id)
    )
    assert graph.upstream_subgraph(fmt1.node_id) == [sheet.node_id, fmt1.node_id]
    with pytest.raises(PipelineValidationError):
        graph.upstream_subgraph("unknown")

    graph.disconnect(fmt1.node_id, "row", fmt2.node_id, "row")
    assert graph.incoming_connections(fmt2.node_id) == []

    graph.set_engine(EngineKind.PSDTOOLS)  # no-op
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(UnsupportedEngineError):
        graph.set_engine(EngineKind.COM, check_host_engine=True)

    graph.set_engine(EngineKind.COM, check_host_engine=False)
    assert graph.engine == EngineKind.COM

    com_node = graph.add_node(_COMOnlyNode())
    assert graph.incompatible_nodes_for_engine(EngineKind.PSDTOOLS) == [com_node]
    with pytest.raises(PipelineValidationError):
        graph.set_engine(EngineKind.PSDTOOLS)

    graph.remove_node(com_node.node_id)
    assert com_node.teardown_calls == 1
    graph.set_engine(EngineKind.PSDTOOLS)
    assert graph.engine == EngineKind.PSDTOOLS


def test_pipeline_save_load_relative_paths_and_validation_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `.psapipeline` exports relative paths, validates versions, and checks host OS."""
    registry = create_default_registry()
    registry.register_preprocessor(_DummyCustomPreProcessor)

    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    xlsx_path = assets_dir / "data.xlsx"
    xlsx_path.write_bytes(b"placeholder")
    psd_path = assets_dir / "card.psd"
    psd_path.write_bytes(b"placeholder")
    out_dir = tmp_path / "exports"

    graph = PipelineGraph(
        engine=EngineKind.PSDTOOLS, error_policy=NodeErrorPolicy.ABORT
    )
    sheet = graph.add_node(
        SpreadsheetNode(
            pos=(-200.0, -50.0),
            parameters={"file_path": str(xlsx_path), "target_sheet": "Main"},
        )
    )
    dummy = graph.add_node(_DummyCustomPreProcessor(pos=(0.0, -50.0)))
    tmpl = graph.add_node(
        PSDTemplateNode(
            pos=(-200.0, 100.0), parameters={"template_path": str(psd_path)}
        )
    )
    mapper = graph.add_node(
        LayerMapperNode(
            pos=(200.0, 20.0),
            parameters={"layer_templates": {"FullName": "{name}"}},
        )
    )
    saver = graph.add_node(
        SaveFileNode(pos=(420.0, 20.0), parameters={"output_dir": str(out_dir)})
    )

    graph.connect(sheet.node_id, "row", dummy.node_id, "row")
    graph.connect(dummy.node_id, "row", mapper.node_id, "row")
    graph.connect(tmpl.node_id, "psd", mapper.node_id, "psd")
    graph.connect(mapper.node_id, "psd", saver.node_id, "psd")

    pipeline_file = graph.save(tmp_path / "badge_job")
    assert pipeline_file.suffix == ".psapipeline"

    raw = json.loads(pipeline_file.read_text(encoding="utf-8"))
    saved_by_id = {entry["id"]: entry for entry in raw["nodes"]}
    assert saved_by_id[sheet.node_id]["parameters"]["file_path"] == "assets/data.xlsx"
    assert saved_by_id[dummy.node_id]["node_version"] == "1.2.0"

    loaded = PipelineGraph.load(pipeline_file, registry=registry)
    assert loaded.engine == EngineKind.PSDTOOLS
    assert loaded.error_policy == NodeErrorPolicy.ABORT
    assert (
        Path(loaded.nodes[sheet.node_id].get_parameter("file_path"))
        == xlsx_path.resolve()
    )

    # Minor/patch version mismatch warns but loads
    minor_raw = json.loads(json.dumps(raw))
    minor_raw["nodes"][0]["node_version"] = "1.9.3"
    minor_loaded = PipelineGraph.from_dict(
        minor_raw, registry=registry, base_dir=tmp_path
    )
    assert minor_loaded.engine == EngineKind.PSDTOOLS

    # Major node version mismatch raises NodeVersionMismatchError
    bad_node_ver = json.loads(json.dumps(raw))
    bad_node_ver["nodes"][0]["node_version"] = "2.0.0"
    with pytest.raises(NodeVersionMismatchError):
        PipelineGraph.from_dict(bad_node_ver, registry=registry, base_dir=tmp_path)

    # Schema major version mismatch and unknown engine raise PipelineValidationError
    bad_schema = json.loads(json.dumps(raw))
    bad_schema["schema_version"] = "2.0.0"
    with pytest.raises(PipelineValidationError):
        PipelineGraph.from_dict(bad_schema, registry=registry)

    bad_engine = json.loads(json.dumps(raw))
    bad_engine["engine"] = "UnknownEngine"
    with pytest.raises(PipelineValidationError):
        PipelineGraph.from_dict(bad_engine, registry=registry)

    # Unknown error_policy falls back cleanly to SKIP_ROW
    bad_policy = json.loads(json.dumps(raw))
    bad_policy["error_policy"] = "ignore_everything"
    policy_loaded = PipelineGraph.from_dict(
        bad_policy, registry=registry, base_dir=tmp_path
    )
    assert policy_loaded.error_policy == NodeErrorPolicy.SKIP_ROW

    # COM host guard on non-Windows
    monkeypatch.setattr(sys, "platform", "linux")
    com_payload = {
        "schema_version": "1.0.0",
        "app_version": "1.0.0",
        "engine": "COM",
        "error_policy": "skip_row",
        "nodes": [],
        "connections": [],
    }
    com_file = tmp_path / "windows_only.psapipeline"
    com_file.write_text(json.dumps(com_payload), encoding="utf-8")
    with pytest.raises(UnsupportedEngineError):
        PipelineGraph.load(com_file, registry=registry, check_host_engine=True)
    unchecked = PipelineGraph.load(com_file, registry=registry, check_host_engine=False)
    assert unchecked.engine == EngineKind.COM


def test_remove_node_and_prune_invalid_dynamic_connections() -> None:
    """Verify dynamic port removal prunes stale connections safely."""
    graph = PipelineGraph(engine=EngineKind.PSDTOOLS)
    sheet = graph.add_node(SpreadsheetNode())
    loader = graph.add_node(LoadImageNode())
    tmpl = graph.add_node(PSDTemplateNode())
    avatar_port = make_image_port_name("Avatar")
    mapper = graph.add_node(
        LayerMapperNode(parameters={"wired_image_layers": {avatar_port: "Avatar"}})
    )
    graph.connect(sheet.node_id, "row", loader.node_id, "row")
    graph.connect(tmpl.node_id, "psd", mapper.node_id, "psd")
    graph.connect(loader.node_id, "image", mapper.node_id, avatar_port)
    assert len(graph.connections) == 3

    mapper.set_parameter("wired_image_layers", {})
    graph.prune_invalid_connections()
    assert len(graph.connections) == 2

    graph.remove_node(loader.node_id)
    assert loader.node_id not in graph.nodes
    assert len(graph.connections) == 1
