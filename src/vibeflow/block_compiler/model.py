"""Frozen, deterministic, language-neutral Block Compiler IR."""

from __future__ import annotations

import json
import math
from functools import cached_property
from dataclasses import dataclass, field
from typing import Any, Mapping, TypeAlias


from vibeflow.core.call_links import LinkInputContract
from vibeflow.core.conditions import Condition
from vibeflow.core.flow import STATUS_IMPLEMENTED
from vibeflow.core.edge_facts import EdgeCapabilities, EdgeFact

WORKFLOW_ABI_VERSION = "vibeflow.workflow.v22"
_CARDINALITIES = frozenset({"exactly_one", "optional_one", "all"})
_BLOCK_KINDS = frozenset({"workflow", "nodeset"})
_ENTRY_MODES = frozenset({"sync", "async"})
_COMPLETIONS = frozenset({"immediate", "suspend"})
_EXECUTORS = frozenset({"current", "event_loop", "thread"})
_EXECUTION_LOCK_SCOPES = frozenset({"root", "block", "node"})

JsonScalar: TypeAlias = None | bool | int | float | str


class PortablePlanError(ValueError):
    """Raised when a graph value cannot be represented by the portable IR."""


@dataclass(frozen=True)
class PortableArray:
    values: tuple["PortableValue", ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.values, tuple) or not all(_is_portable_value(value) for value in self.values):
            raise PortablePlanError("portable JSON array values must be frozen portable values")

    def to_value(self) -> list[object]:
        return [_portable_value(value) for value in self.values]


@dataclass(frozen=True)
class PortableObject:
    fields: tuple[tuple[str, "PortableValue"], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.fields, tuple):
            raise PortablePlanError("portable JSON object fields must be a tuple")
        keys: list[str] = []
        for item in self.fields:
            if not isinstance(item, tuple) or len(item) != 2:
                raise PortablePlanError("portable JSON object fields must be (key, value) tuples")
            key, value = item
            if not isinstance(key, str) or not _is_portable_value(value):
                raise PortablePlanError("portable JSON object fields must use string keys and frozen portable values")
            keys.append(key)
        if keys != sorted(keys) or len(keys) != len(set(keys)):
            raise PortablePlanError("portable JSON object keys must be unique and sorted")

    def to_value(self) -> dict[str, object]:
        return {key: _portable_value(value) for key, value in self.fields}


PortableValue: TypeAlias = JsonScalar | PortableArray | PortableObject


def freeze_json_object(value: Mapping[str, Any], *, path: str = "value") -> PortableObject:
    frozen = _freeze_json(value, path=path, active=set())
    if not isinstance(frozen, PortableObject):
        raise PortablePlanError(f"{path} must be a JSON object")
    return frozen


@dataclass(frozen=True)
class SourceRef:
    kind: str
    ref: str
    export: str = ""

    def __post_init__(self) -> None:
        if not self.kind.strip():
            raise PortablePlanError("source reference kind must be non-empty")
        if not self.ref.strip():
            raise PortablePlanError("source reference ref must be non-empty")

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "ref": self.ref, "export": self.export}


@dataclass(frozen=True)
class ExecutionLockPlan:
    key: str
    scope: str

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or not self.key.strip():
            raise PortablePlanError("execution lock key must be non-empty")
        normalized = self.key.strip()
        if normalized.startswith("vibeflow."):
            raise PortablePlanError(
                "execution lock key uses reserved prefix 'vibeflow.'"
            )
        if self.scope not in _EXECUTION_LOCK_SCOPES:
            raise PortablePlanError(
                "execution lock scope must be one of "
                f"{sorted(_EXECUTION_LOCK_SCOPES)}"
            )
        object.__setattr__(self, "key", normalized)

    def to_dict(self) -> dict[str, str]:
        return {"key": self.key, "scope": self.scope}


@dataclass(frozen=True)
class DataProviderPlan:
    key: str
    type: str
    display_name: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"key": self.key, "type": self.type, "display_name": self.display_name}


@dataclass(frozen=True)
class DataRequirementPlan:
    type: str
    cardinality: str
    display_name: str = ""

    def __post_init__(self) -> None:
        if self.cardinality not in _CARDINALITIES:
            raise PortablePlanError(f"cardinality must be one of {sorted(_CARDINALITIES)}")

    def to_dict(self) -> dict[str, str]:
        return {"type": self.type, "cardinality": self.cardinality, "display_name": self.display_name}


@dataclass(frozen=True)
class PipelineInputSpec:
    key: str
    type: str
    required: bool
    display_name: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.required, bool):
            raise PortablePlanError("pipeline input required must be explicitly true or false")

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "type": self.type,
            "required": self.required,
            "display_name": self.display_name,
        }


@dataclass(frozen=True)
class PipelineOutputSpec:
    type: str
    cardinality: str
    as_key: str
    display_name: str = ""

    def __post_init__(self) -> None:
        if self.cardinality not in _CARDINALITIES:
            raise PortablePlanError(f"cardinality must be one of {sorted(_CARDINALITIES)}")
        if not self.as_key:
            raise PortablePlanError("pipeline output alias must be non-empty")

    def to_dict(self) -> dict[str, str]:
        return {
            "type": self.type,
            "cardinality": self.cardinality,
            "as": self.as_key,
            "display_name": self.display_name,
        }


@dataclass(frozen=True)
class RoutePlan(EdgeCapabilities):
    source: str
    target: str
    runtime: SourceRef
    produces: tuple[EdgeFact, ...]
    condition: Condition | None = None
    config: PortableObject = field(default_factory=PortableObject)

    def __post_init__(self) -> None:
        if not isinstance(self.runtime, SourceRef) or not self.runtime.export:
            raise PortablePlanError("route requires an exported edge handler")

    @property
    def pair(self) -> tuple[str, str]:
        return (self.source, self.target)

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "target": self.target,
            "condition": self.condition.to_dict() if self.condition is not None else None,
            "runtime": self.runtime.to_dict(),
            "produces": [item.to_dict() for item in self.produces],
            "config": self.config.to_value(),
        }


@dataclass(frozen=True)
class NodeCallPlan:
    id: str
    definition_id: str
    implementation: SourceRef
    requires: tuple[DataRequirementPlan, ...]
    provides: tuple[DataProviderPlan, ...]
    params: PortableObject
    config_overrides: PortableObject
    flow_kind: str | None
    join_policy: str
    status: str
    planned_behavior: str
    is_nodeset: bool
    nodeset_type_id: str
    child_block: str
    exports: tuple[DataProviderPlan, ...]
    allow_config_override: bool = False
    display_name: str = ""
    description: str = ""
    completion: str = "immediate"
    executor: str = "current"
    effect_scope: str = "none"
    execution_lock: ExecutionLockPlan | None = None
    required_features: tuple[str, ...] = ()
    max_concurrency: int = 8
    flow_runtime: SourceRef | None = None
    link_kind: str = ""
    composite_runtime: SourceRef | None = None
    composite_options: PortableObject = PortableObject()
    workflow_operations: PortableObject = PortableObject()

    def __post_init__(self) -> None:
        if self.flow_kind is not None and (not isinstance(self.flow_kind, str) or not self.flow_kind):
            raise PortablePlanError("node flow_kind must be a FlowKind ID or null")
        if not isinstance(self.max_concurrency, int) or isinstance(self.max_concurrency, bool) or self.max_concurrency < 1:
            raise PortablePlanError("node max_concurrency must be a positive integer")
        if self.completion not in _COMPLETIONS:
            raise PortablePlanError(
                f"node completion must be one of {sorted(_COMPLETIONS)}"
            )
        if self.executor not in _EXECUTORS:
            raise PortablePlanError(
                f"node executor must be one of {sorted(_EXECUTORS)}"
            )
        if not isinstance(self.effect_scope, str) or not self.effect_scope:
            raise PortablePlanError("node effect_scope must be non-empty")
        if self.execution_lock is not None and not isinstance(
            self.execution_lock, ExecutionLockPlan
        ):
            raise PortablePlanError(
                "node execution_lock must be an ExecutionLockPlan or null"
            )
        if self.flow_runtime is not None and (not isinstance(self.flow_runtime, SourceRef) or not self.flow_runtime.export):
            raise PortablePlanError("node flow_runtime must name an exported source implementation")
        if self.link_kind not in {"", "node", "nodeset"}:
            raise PortablePlanError("node link_kind must name a Node or Nodeset link")
        if self.link_kind and (not self.is_nodeset or (self.status == STATUS_IMPLEMENTED and not self.child_block)):
            raise PortablePlanError("an implemented link must bind a child block")
        if self.composite_runtime is not None and (
            not self.link_kind or not self.child_block
            or not isinstance(self.composite_runtime, SourceRef) or not self.composite_runtime.export
        ):
            raise PortablePlanError("node composite_runtime must name an exported implementation for a linked child block")

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "definition_id": self.definition_id,
            "implementation": self.implementation.to_dict(),
            "requires": [item.to_dict() for item in self.requires],
            "provides": [item.to_dict() for item in self.provides],
            "params": self.params.to_value(),
            "config_overrides": self.config_overrides.to_value(),
            "flow_kind": self.flow_kind,
            "flow_runtime": self.flow_runtime.to_dict() if self.flow_runtime is not None else None,
            "join_policy": self.join_policy,
            "max_concurrency": self.max_concurrency,
            "status": self.status,
            "planned_behavior": self.planned_behavior,
            "is_nodeset": self.is_nodeset,
            "link_kind": self.link_kind,
            "composite_runtime": self.composite_runtime.to_dict() if self.composite_runtime is not None else None,
            "composite_options": self.composite_options.to_value(),
            "nodeset_type_id": self.nodeset_type_id,
            "child_block": self.child_block,
            "exports": [item.to_dict() for item in self.exports],
            "allow_config_override": self.allow_config_override,
            "display_name": self.display_name,
            "description": self.description,
            "completion": self.completion,
            "executor": self.executor,
            "effect_scope": self.effect_scope,
            "workflow_operations": self.workflow_operations.to_value(),

            "execution_lock": (
                self.execution_lock.to_dict()
                if self.execution_lock is not None
                else None
            ),
            "required_features": list(self.required_features),
        }




@dataclass(frozen=True)
class BlockPlan:
    id: str
    kind: str
    path: tuple[str, ...]
    source: SourceRef
    inputs: tuple[PipelineInputSpec, ...]
    outputs: tuple[PipelineOutputSpec, ...]
    nodes: tuple[NodeCallPlan, ...]
    routes: tuple[RoutePlan, ...]
    order: tuple[str, ...]
    entries: tuple[str, ...]
    exits: tuple[str, ...]
    max_steps: int
    single_call: str = ""
    execution_lock: ExecutionLockPlan | None = None
    required_features: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in _BLOCK_KINDS:
            raise PortablePlanError(f"block kind must be one of {sorted(_BLOCK_KINDS)}")
        if self.execution_lock is not None and not isinstance(
            self.execution_lock, ExecutionLockPlan
        ):
            raise PortablePlanError(
                "block execution_lock must be an ExecutionLockPlan or null"
            )

    @cached_property
    def link_inputs(self) -> LinkInputContract:
        requirements = self.node(self.single_call).requires if self.single_call else ()
        return LinkInputContract.from_ports(self.inputs, requirements)

    @cached_property
    def readiness(self):
        from vibeflow.core.readiness import call_readiness, incoming_routes

        scheduled = incoming_routes(route for route in self.routes if route.schedule)
        return call_readiness({node.id: node for node in self.nodes}, scheduled, self.entries)

    def node(self, node_id: str) -> NodeCallPlan:
        for node in self.nodes:
            if node.id == node_id:
                return node
        raise KeyError(node_id)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "path": list(self.path),
            "source": self.source.to_dict(),
            "inputs": [item.to_dict() for item in self.inputs],
            "outputs": [item.to_dict() for item in self.outputs],
            "nodes": [item.to_dict() for item in self.nodes],
            "routes": [item.to_dict() for item in self.routes],
            "order": list(self.order),
            "entries": list(self.entries),
            "exits": list(self.exits),
            "max_steps": self.max_steps,
            "single_call": self.single_call,
            "execution_lock": (
                self.execution_lock.to_dict()
                if self.execution_lock is not None
                else None
            ),
            "required_features": list(self.required_features),
        }


@dataclass(frozen=True)
class WorkflowEntryPlan:
    name: str
    start: str
    nodes: tuple[str, ...]
    inputs: tuple[PipelineInputSpec, ...] | None = None
    outputs: tuple[PipelineOutputSpec, ...] | None = None

    def contract(self, root: BlockPlan) -> tuple[tuple[PipelineInputSpec, ...], tuple[PipelineOutputSpec, ...]]:
        return (
            root.inputs if self.inputs is None else self.inputs,
            root.outputs if self.outputs is None else self.outputs,
        )

    def to_dict(self):
        value = {"name": self.name, "start": self.start, "nodes": list(self.nodes)}
        if self.inputs is not None:
            value["inputs"] = [item.to_dict() for item in self.inputs]
        if self.outputs is not None:
            value["outputs"] = [item.to_dict() for item in self.outputs]
        return value


@dataclass(frozen=True)
class WorkflowPlan:
    abi_version: str
    workflow_id: str
    source: SourceRef
    entry_block: str
    blocks: tuple[BlockPlan, ...]
    entry_mode: str = "sync"
    named_entries: tuple[WorkflowEntryPlan, ...] = ()
    default_entry: str = ""
    selected_entry: str = ""

    def __post_init__(self) -> None:
        if self.abi_version != WORKFLOW_ABI_VERSION:
            raise PortablePlanError(
                f"workflow ABI must be '{WORKFLOW_ABI_VERSION}', got "
                f"'{self.abi_version}'"
            )
        if self.entry_mode not in _ENTRY_MODES:
            raise PortablePlanError(
                f"workflow entry_mode must be one of {sorted(_ENTRY_MODES)}"
            )

    def validate_structure(self) -> None:
        """Check block and route references when receiving a portable plan."""
        block_ids = {block.id for block in self.blocks}
        if len(block_ids) != len(self.blocks) or self.entry_block not in block_ids:
            raise PortablePlanError("workflow must name distinct blocks and an existing entry block")
        for block in self.blocks:
            node_ids = {node.id for node in block.nodes}
            if len(node_ids) != len(block.nodes) or len(block.order) != len(node_ids) or set(block.order) != node_ids:
                raise PortablePlanError(f"block '{block.id}' order must name every node once")
            if any(route.source not in node_ids or route.target not in node_ids for route in block.routes):
                raise PortablePlanError(f"block '{block.id}' route names an unknown node")
            if any(node.child_block and node.child_block not in block_ids for node in block.nodes):
                raise PortablePlanError(f"block '{block.id}' names an unknown child block")

    @cached_property
    def root_block(self) -> BlockPlan:
        return self.block(self.entry_block)

    @property
    def inputs(self) -> tuple[PipelineInputSpec, ...]:
        return self.root_block.inputs

    @property
    def outputs(self) -> tuple[PipelineOutputSpec, ...]:
        return self.root_block.outputs

    @property
    def max_steps(self) -> int:
        return self.root_block.max_steps

    @property
    def execution_lock(self) -> ExecutionLockPlan | None:
        return self.root_block.execution_lock

    def block(self, block_id: str) -> BlockPlan:
        for block in self.blocks:
            if block.id == block_id:
                return block
        raise KeyError(block_id)

    def to_dict(self) -> dict[str, object]:
        return {
            "abi_version": self.abi_version,
            "workflow_id": self.workflow_id,
            "source": self.source.to_dict(),
            "entry_block": self.entry_block,
            "blocks": [item.to_dict() for item in self.blocks],
            "entry_mode": self.entry_mode,
            "named_entries": [item.to_dict() for item in self.named_entries],
            "default_entry": self.default_entry,
            "selected_entry": self.selected_entry,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _freeze_json(value: Any, *, path: str, active: set[int]) -> PortableValue:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PortablePlanError(f"{path} contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        object_id = id(value)
        if object_id in active:
            raise PortablePlanError(f"{path} contains a circular object")
        active.add(object_id)
        try:
            fields: list[tuple[str, PortableValue]] = []
            keys = tuple(value)
            if not all(isinstance(key, str) for key in keys):
                raise PortablePlanError(f"{path} contains a non-string object key")
            for key in sorted(keys):
                fields.append((key, _freeze_json(value[key], path=f"{path}.{key}", active=active)))
            return PortableObject(tuple(fields))
        finally:
            active.remove(object_id)
    if isinstance(value, (list, tuple)):
        object_id = id(value)
        if object_id in active:
            raise PortablePlanError(f"{path} contains a circular array")
        active.add(object_id)
        try:
            return PortableArray(
                tuple(_freeze_json(item, path=f"{path}[{index}]", active=active) for index, item in enumerate(value))
            )
        finally:
            active.remove(object_id)
    raise PortablePlanError(f"{path} contains non-portable value of type {type(value).__name__}")


def _is_portable_value(value: object) -> bool:
    if value is None or isinstance(value, (bool, int, str)):
        return True
    return isinstance(value, (float, PortableArray, PortableObject)) and (
        not isinstance(value, float) or math.isfinite(value)
    )


def _portable_value(value: PortableValue) -> object:
    if isinstance(value, PortableObject):
        return value.to_value()
    if isinstance(value, PortableArray):
        return value.to_value()
    return value
