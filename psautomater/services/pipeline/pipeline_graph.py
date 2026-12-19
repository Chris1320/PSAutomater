from __future__ import annotations

import json
import os
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from loguru import logger

from psautomater.exceptions import (
    NodeVersionMismatchError,
    PipelineValidationError,
    UnsupportedEngineError,
)
from psautomater.models.engine import EngineKind
from psautomater.models.error import NodeErrorPolicy
from psautomater.models.node.connection import PipelineConnection
from psautomater.services import info
from psautomater.services.backends import is_engine_available
from psautomater.services.node.base import BaseNode
from psautomater.services.node.registry import NodeRegistry
from psautomater.services.util import format_version_tuple, parse_version_str


class PipelineGraph:
    """Engine-locked directed acyclic graph of PSAutomater nodes."""

    SCHEMA_VERSION: tuple[int, int, int] = (1, 0, 0)

    def __init__(
        self,
        engine: EngineKind = EngineKind.PSDTOOLS,
        error_policy: NodeErrorPolicy = NodeErrorPolicy.SKIP_ROW,
    ) -> None:
        self.engine: EngineKind = engine
        self.error_policy: NodeErrorPolicy = error_policy
        self.nodes: dict[str, BaseNode] = {}
        self.connections: list[PipelineConnection] = []
        self._next_id_counter: int = 1

    def _allocate_node_id(self) -> str:
        while f"node_{self._next_id_counter}" in self.nodes:
            self._next_id_counter += 1
        allocated = f"node_{self._next_id_counter}"
        self._next_id_counter += 1
        return allocated

    def add_node(self, node: BaseNode) -> BaseNode:
        """Add `node` to the graph after verifying engine compatibility."""
        if node.ENGINE_KIND is not None and node.ENGINE_KIND != self.engine:
            raise PipelineValidationError(
                f"Node '{node.NODE_NAME}' requires engine '{node.ENGINE_KIND.value}', cannot add to '{self.engine.value}' pipeline."
            )
        if not node.node_id:
            node.node_id = self._allocate_node_id()
        elif node.node_id in self.nodes:
            raise PipelineValidationError(f"Duplicate node id '{node.node_id}'.")

        self.nodes[node.node_id] = node
        return node

    def remove_node(self, node_id: str) -> None:
        """Remove `node_id` and any attached connections."""
        node = self.nodes.pop(node_id, None)
        if node is not None:
            node.teardown()
        self.connections = [
            conn
            for conn in self.connections
            if node_id not in (conn.from_node, conn.to_node)
        ]

    def incompatible_nodes_for_engine(self, engine: EngineKind) -> list[BaseNode]:
        """Return nodes in this graph whose locked `ENGINE_KIND` conflicts with `engine`."""
        return [
            node
            for node in self.nodes.values()
            if node.ENGINE_KIND is not None and node.ENGINE_KIND != engine
        ]

    def set_engine(self, engine: EngineKind, *, check_host_engine: bool = True) -> None:
        """Switch the active pipeline engine after verifying host and node compatibility."""
        if engine == self.engine:
            return
        if check_host_engine and not is_engine_available(engine):
            raise UnsupportedEngineError(
                f"Engine '{engine.value}' is not supported on '{os.name}'."
            )
        incompatible = self.incompatible_nodes_for_engine(engine)
        if incompatible:
            names = ", ".join(node.name for node in incompatible)
            raise PipelineValidationError(
                f"Cannot switch to '{engine.value}' because these nodes require another engine: {names}."
            )
        self.teardown()
        self.engine = engine

    def connect(
        self, from_node: str, from_port: str, to_node: str, to_port: str
    ) -> PipelineConnection:
        """Connect `from_node.from_port` to `to_node.to_port` with type and cycle checks."""
        if from_node == to_node:
            raise PipelineValidationError("Cannot connect a node to itself.")
        if from_node not in self.nodes:
            raise PipelineValidationError(f"Unknown source node '{from_node}'.")
        if to_node not in self.nodes:
            raise PipelineValidationError(f"Unknown destination node '{to_node}'.")

        src_node = self.nodes[from_node]
        dst_node = self.nodes[to_node]

        src_ports = {spec.name: spec for spec in src_node.output_ports()}
        dst_ports = {spec.name: spec for spec in dst_node.input_ports()}

        if from_port not in src_ports:
            raise PipelineValidationError(
                f"Output port '{from_port}' does not exist on '{src_node.name}'."
            )
        if to_port not in dst_ports:
            raise PipelineValidationError(
                f"Input port '{to_port}' does not exist on '{dst_node.name}'."
            )

        src_type = src_ports[from_port].port_type
        dst_type = dst_ports[to_port].port_type
        if src_type != dst_type:
            raise PipelineValidationError(
                f"Incompatible port types: '{src_type.value}' cannot connect to '{dst_type.value}'."
            )

        candidate = PipelineConnection(from_node, from_port, to_node, to_port)
        previous_connections = list(self.connections)
        self.connections = [
            conn
            for conn in self.connections
            if not (conn.to_node == to_node and conn.to_port == to_port)
        ]
        self.connections.append(candidate)

        try:
            _ = self.topological_order()
        except PipelineValidationError:
            self.connections = previous_connections
            raise

        return candidate

    def disconnect(
        self, from_node: str, from_port: str, to_node: str, to_port: str
    ) -> None:
        """Remove a specific connection if present."""
        target = PipelineConnection(from_node, from_port, to_node, to_port)
        self.connections = [conn for conn in self.connections if conn != target]

    def incoming_connections(self, node_id: str) -> list[PipelineConnection]:
        """Return all connections terminating at `node_id`."""
        return [conn for conn in self.connections if conn.to_node == node_id]

    def prune_invalid_connections(self) -> None:
        """Drop connections whose dynamic ports were removed after reconfiguration."""
        valid: list[PipelineConnection] = []
        for conn in self.connections:
            src = self.nodes.get(conn.from_node)
            dst = self.nodes.get(conn.to_node)
            if src is None or dst is None:
                continue
            src_names = {p.name for p in src.output_ports()}
            dst_names = {p.name for p in dst.input_ports()}
            if conn.from_port in src_names and conn.to_port in dst_names:
                valid.append(conn)
        self.connections = valid

    def topological_order(self) -> list[str]:
        """Return deterministic topological execution order of node IDs."""
        in_degree: dict[str, int] = {nid: 0 for nid in self.nodes}
        adjacency: dict[str, list[str]] = {nid: [] for nid in self.nodes}

        for conn in self.connections:
            if (
                conn.from_node in self.nodes and conn.to_node in self.nodes
            ) and conn.to_node not in adjacency[conn.from_node]:
                adjacency[conn.from_node].append(conn.to_node)
                in_degree[conn.to_node] += 1

        ready = deque(sorted(nid for nid, deg in in_degree.items() if deg == 0))
        ordered: list[str] = []

        while ready:
            current = ready.popleft()
            ordered.append(current)
            for neighbor in sorted(adjacency[current]):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    ready.append(neighbor)

        if len(ordered) != len(self.nodes):
            raise PipelineValidationError("Cycle detected in pipeline graph.")

        return ordered

    def upstream_subgraph(self, target_node_id: str) -> list[str]:
        """Return topologically ordered ancestor node IDs ending with `target_node_id`."""
        if target_node_id not in self.nodes:
            raise PipelineValidationError(f"Unknown node '{target_node_id}'.")

        needed: set[str] = {target_node_id}
        stack = [target_node_id]
        while stack:
            current = stack.pop()
            for conn in self.incoming_connections(current):
                if conn.from_node not in needed:
                    needed.add(conn.from_node)
                    stack.append(conn.from_node)

        return [nid for nid in self.topological_order() if nid in needed]

    @staticmethod
    def _serialize_param_value(value: Any, is_path: bool, base_dir: Path | None) -> Any:
        if not is_path or not value or base_dir is None:
            return value
        raw_path = Path(str(value))
        if not raw_path.is_absolute():
            return str(value)
        try:
            rel = raw_path.resolve().relative_to(base_dir.resolve())
            return rel.as_posix()
        except ValueError:
            return str(raw_path)

    @staticmethod
    def _deserialize_param_value(
        value: Any, is_path: bool, base_dir: Path | None
    ) -> Any:
        if not is_path or not value or base_dir is None:
            return value
        raw_path = Path(str(value))
        if raw_path.is_absolute():
            return str(raw_path)
        return str((base_dir / raw_path).resolve())

    def to_dict(self, base_dir: Path | None = None) -> dict[str, Any]:
        """Serialize the pipeline graph to a JSON-compatible dictionary."""
        serialized_nodes: list[dict[str, Any]] = []
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            path_params = {spec.name for spec in node.parameter_specs() if spec.is_path}
            params_out = {
                key: self._serialize_param_value(val, key in path_params, base_dir)
                for key, val in node.parameters.items()
            }
            serialized_nodes.append(
                {
                    "id": node.node_id,
                    "type_id": node.NODE_TYPE_ID,
                    "node_version": node.version_str(),
                    "name": node.name,
                    "enabled": node.enabled,
                    "pos": [node.pos[0], node.pos[1]],
                    "parameters": params_out,
                }
            )

        serialized_conns = [
            {
                "from_node": conn.from_node,
                "from_port": conn.from_port,
                "to_node": conn.to_node,
                "to_port": conn.to_port,
            }
            for conn in self.connections
        ]

        return {
            "schema_version": format_version_tuple(self.SCHEMA_VERSION),
            "app_version": info.VERSION_STR,
            "engine": self.engine.value,
            "error_policy": self.error_policy.value,
            "nodes": serialized_nodes,
            "connections": serialized_conns,
        }

    def save(self, file_path: str | Path) -> Path:
        """Write this pipeline graph to a `.psapipeline` JSON file."""
        target = Path(file_path)
        if target.suffix.lower() != ".psapipeline":
            target = target.with_suffix(".psapipeline")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_dict(base_dir=target.parent)
        _ = target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        logger.info("Saved pipeline graph to '{0}'.", target)
        return target

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        registry: NodeRegistry,
        base_dir: Path | None = None,
        check_host_engine: bool = True,
    ) -> PipelineGraph:
        """Reconstruct and validate a `PipelineGraph` from parsed JSON data."""
        schema_ver = parse_version_str(str(data.get("schema_version", "1.0.0")))
        if schema_ver[0] != cls.SCHEMA_VERSION[0]:
            raise PipelineValidationError(
                f"Incompatible pipeline schema version '{data.get('schema_version')}'."
            )

        raw_engine = str(data.get("engine", EngineKind.PSDTOOLS.value))
        try:
            engine = EngineKind(raw_engine)
        except ValueError as exc:
            raise PipelineValidationError(
                f"Unknown pipeline engine '{raw_engine}'."
            ) from exc

        if check_host_engine and not is_engine_available(engine):
            raise UnsupportedEngineError(
                f"Pipeline requires the '{engine.value}' engine, which is not supported on '{os.name}'."
            )

        raw_policy = str(data.get("error_policy", NodeErrorPolicy.SKIP_ROW.value))
        valid_policies = {policy.value for policy in NodeErrorPolicy}
        error_policy = (
            NodeErrorPolicy(raw_policy)
            if raw_policy in valid_policies
            else NodeErrorPolicy.SKIP_ROW
        )

        graph = cls(engine=engine, error_policy=error_policy)

        for node_entry in data.get("nodes", []):
            type_id = str(node_entry["type_id"])
            node_cls = registry.get(type_id)
            saved_ver_str = str(node_entry.get("node_version", "1.0.0"))
            saved_ver = parse_version_str(saved_ver_str)

            if saved_ver[0] != node_cls.NODE_VERSION[0]:
                raise NodeVersionMismatchError(
                    f"Node '{type_id}' saved with version {saved_ver_str} is incompatible with installed major version {node_cls.version_str()}."
                )
            if saved_ver != node_cls.NODE_VERSION:
                logger.warning(
                    "Loading node '{0}' saved at v{1} with installed v{2}.",
                    type_id,
                    saved_ver_str,
                    node_cls.version_str(),
                )

            temp_instance = node_cls()
            path_params = {
                spec.name for spec in temp_instance.parameter_specs() if spec.is_path
            }
            raw_params = node_entry.get("parameters", {})
            resolved_params = {
                key: cls._deserialize_param_value(val, key in path_params, base_dir)
                for key, val in raw_params.items()
            }

            raw_pos = node_entry.get("pos", [0.0, 0.0])
            pos = (float(raw_pos[0]), float(raw_pos[1]))
            node = node_cls(
                node_id=str(node_entry["id"]),
                name=str(node_entry.get("name", node_cls.NODE_NAME)),
                enabled=bool(node_entry.get("enabled", True)),
                pos=pos,
                parameters=resolved_params,
            )
            graph.add_node(node)

        for conn_entry in data.get("connections", []):
            graph.connect(
                str(conn_entry["from_node"]),
                str(conn_entry["from_port"]),
                str(conn_entry["to_node"]),
                str(conn_entry["to_port"]),
            )

        return graph

    @classmethod
    def load(
        cls,
        file_path: str | Path,
        registry: NodeRegistry,
        check_host_engine: bool = True,
    ) -> PipelineGraph:
        """Load and validate a `.psapipeline` file from disk."""
        source = Path(file_path)
        raw_data = json.loads(source.read_text(encoding="utf-8"))
        logger.info("Loaded pipeline graph from '{0}'.", source)
        return cls.from_dict(
            raw_data,
            registry=registry,
            base_dir=source.parent,
            check_host_engine=check_host_engine,
        )

    def teardown(self) -> None:
        """Release resources across all nodes in the graph."""
        for node in self.nodes.values():
            node.teardown()
