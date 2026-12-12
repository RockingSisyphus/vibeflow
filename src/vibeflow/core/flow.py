from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, TYPE_CHECKING

from vibeflow.core.conditions import Condition
from vibeflow.core.edge_facts import EdgeCapabilities
from vibeflow.core.flow_kinds import FlowKindDescriptor, LinkedRelation
from vibeflow.core.contracts import DataProvider, DataRequirement, PipelineInputSpec, PipelineOutputSpec
from vibeflow.core.planned import PlannedBehavior, blocking_planned_behavior
from vibeflow.core.workflows.entries import EntrySpec

if TYPE_CHECKING:
    from vibeflow.core.config.scope import ConfigScope
    from vibeflow.core.descriptors.edge_types import EdgeBinding, EdgeTypeDescriptor
    from vibeflow.core.descriptors.node_types import ResolvedNodeTypeDescriptor

STATUS_PLANNED = "planned"
STATUS_IMPLEMENTED = "implemented"
STATUSES = frozenset({STATUS_PLANNED, STATUS_IMPLEMENTED})
SIMILAR_TO_RELATIONSHIPS = frozenset({"variant", "copy"})
JOIN_POLICY_SAFE_ANY = "safe_any"
JOIN_POLICY_ANY_ACTIVE = "any_active"
JOIN_POLICY_ALL = "all"
JOIN_POLICIES = frozenset({JOIN_POLICY_SAFE_ANY, JOIN_POLICY_ANY_ACTIVE, JOIN_POLICY_ALL})
ENTRY_MODE_SYNC = "sync"
ENTRY_MODE_ASYNC = "async"
ENTRY_MODES = frozenset({ENTRY_MODE_SYNC, ENTRY_MODE_ASYNC})


@dataclass(frozen=True)
class ExecutionLockSpec:
    """User-visible declaration for one Target execution-domain lock."""

    key: str

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or not self.key.strip():
            raise ValueError("execution lock key must be a non-empty string")
        normalized = self.key.strip()
        if normalized.startswith("vibeflow."):
            raise ValueError(
                "execution lock key uses reserved prefix 'vibeflow.'"
            )
        object.__setattr__(self, "key", normalized)

    def to_dict(self) -> dict[str, str]:
        return {"key": self.key}


@dataclass(frozen=True)
class NodeMetadata:
    display_name: str = ""
    description: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "display_name": self.display_name,
            "description": self.description,
        }

@dataclass(frozen=True)
class NodeStyle:
    fill: str = ""
    stroke: str = ""
    text: str = ""
    shape: str = ""
    icon: str = ""

    def to_dict(self) -> dict[str, str]:
        return {key: value for key, value in (("fill", self.fill), ("stroke", self.stroke), ("text", self.text), ("shape", self.shape), ("icon", self.icon)) if value}

@dataclass(frozen=True)
class NodeSimilarity:
    node: str = ""
    relationship: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, str]:
        if not self.node:
            return {}
        return {
            "node": self.node,
            "relationship": self.relationship,
            "reason": self.reason,
        }

@dataclass(frozen=True)
class CallLink:
    kind: str
    ref: str

    @property
    def block_key(self) -> str:
        return self.ref if self.kind == "nodeset" else f"@node/{self.ref}"

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "ref": self.ref}


@dataclass(frozen=True)
class NodeCallSpec:
    id: str
    definition_id: str
    requires: tuple[DataRequirement, ...] = ()
    provides: tuple[DataProvider, ...] = ()
    params: dict[str, Any] = field(default_factory=dict)
    metadata: NodeMetadata = field(default_factory=NodeMetadata)
    style: NodeStyle = field(default_factory=NodeStyle)
    similar_to: NodeSimilarity = field(default_factory=NodeSimilarity)
    join_policy: str = JOIN_POLICY_SAFE_ANY
    node_config_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    allow_config_override: bool = False
    status: str = STATUS_IMPLEMENTED
    node_type: str = ""
    resolved_type: ResolvedNodeTypeDescriptor | None = None
    planned_behavior: PlannedBehavior = field(default_factory=blocking_planned_behavior)
    workflow_operations: tuple = ()
    execution_lock: ExecutionLockSpec | None = None
    rulesets: tuple | None = None
    link: CallLink | None = None
    composite_options: dict[str, Any] = field(default_factory=dict)
    linked_relations: tuple[LinkedRelation, ...] = ()
    long_lived_endpoint: bool = False


    def __post_init__(self) -> None:
        from vibeflow.core.rules.selection.models import selection_refs
        from vibeflow.core.config.concurrency import dispatch_limit
        from vibeflow.core.workflows.operations import normalize_operations
        try:
            workflow_operations = normalize_operations(self.workflow_operations)
        except ValueError as exc:
            raise GraphConfigError(f"Node {self.id!r}: {exc}", "CONFIG.WORKFLOW_OPERATIONS.INVALID") from exc
        object.__setattr__(self, "workflow_operations", workflow_operations)
        dispatch_limit(self.params)
        object.__setattr__(self, "rulesets", selection_refs(self.rulesets, optional=True))
        if self.execution_lock is not None and not isinstance(
            self.execution_lock, ExecutionLockSpec
        ):
            raise ValueError(
                "node execution_lock must be an ExecutionLockSpec or None"
            )

    @property
    def flow_kind(self) -> FlowKindDescriptor | None:
        return self.resolved_type.behavior if self.resolved_type is not None else None


@dataclass(frozen=True)
class EdgeSpec(EdgeCapabilities):
    source: str
    target: str
    edge_type: str
    declared_config: Mapping[str, object] = field(default_factory=dict, hash=False, kw_only=True)
    resolved_type: EdgeTypeDescriptor | None = field(default=None, kw_only=True, repr=False)

    binding: EdgeBinding | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self):
        from vibeflow.core.descriptors.json_values import freeze_mapping

        object.__setattr__(self, "declared_config", freeze_mapping(self.declared_config, field_name="edge.config"))

    @property
    def config(self) -> Mapping[str, object]:
        return self.binding.config

    @property
    def condition(self) -> Condition | None:
        return self.binding.condition

    @property
    def condition_text(self) -> str:
        if self.binding.condition_text or self.condition is None:
            return self.binding.condition_text
        return self.condition.to_text()

    @property
    def produces(self):
        return self.binding.produces

    @property
    def pair(self) -> tuple[str, str]:
        return (self.source, self.target)

    def to_dict(self) -> dict[str, object]:
        from vibeflow.core.descriptors.json_values import thaw_json

        return {"from": self.source, "to": self.target, "condition_text": self.condition_text,
            "edge_type": self.edge_type, "produces": [item.to_dict() for item in self.produces],
            "effects": [role for role, contributes in (("schedule", self.schedule), ("transfer", self.transfer)) if contributes],
            "schedule": self.schedule, "transfer": self.transfer,
            **({"config": thaw_json(self.config)} if self.config or self.declared_config else {}),
            **({"declared_config": thaw_json(self.declared_config)} if self.declared_config != self.config else {}),
            **({"condition": self.condition.to_dict()} if self.condition is not None else {})}


@dataclass(frozen=True)
class NodesetTypeSpec:
    type_key: str
    display_name: str
    description: str
    requires: tuple[DataRequirement, ...]
    provides: tuple[DataProvider, ...]
    graph: "GraphConfig"
    global_config: ConfigScope | None = None
    status: str = STATUS_IMPLEMENTED
    planned_behavior: PlannedBehavior = field(default_factory=blocking_planned_behavior)
    root_id: str = ""
    root_path: str = ""
    source_path: str = ""
    expand: bool = True

    def __post_init__(self) -> None:
        from vibeflow.core.config.scope import normalize_config_scope
        object.__setattr__(self, "global_config", normalize_config_scope(self.global_config))
        if not isinstance(self.expand, bool):
            raise ValueError("nodeset expand must be a boolean")
        if self.graph.entries or self.graph.default_entry or self.graph.selected_entry:
            raise GraphConfigError("named entries belong to the workflow's root pipeline", "CONFIG.ENTRY.INVALID")

@dataclass(frozen=True)
class GraphConfig:
    nodes: tuple[NodeCallSpec, ...]
    edges: tuple[EdgeSpec, ...] = ()
    nodeset_types: dict[str, NodesetTypeSpec] = field(default_factory=dict)
    inputs: tuple[PipelineInputSpec, ...] = ()
    outputs: tuple[PipelineOutputSpec, ...] = ()
    max_steps: int = 1000
    entry_mode: str = ENTRY_MODE_SYNC
    project_root: str = ""
    root_id: str = ""
    root_path: str = ""
    source_path: str = ""
    execution_lock: ExecutionLockSpec | None = None
    rulesets: tuple | None = None
    entries: dict[str, EntrySpec] = field(default_factory=dict)
    default_entry: str = ""
    selected_entry: str = ""
    single_call: str = ""

    def __post_init__(self) -> None:
        from vibeflow.core.rules.selection.models import selection_refs
        object.__setattr__(self, "rulesets", selection_refs(self.rulesets, optional=True))
        if self.execution_lock is not None and not isinstance(
            self.execution_lock, ExecutionLockSpec
        ):
            raise ValueError(
                "graph execution_lock must be an ExecutionLockSpec or None"
            )

@dataclass
class GraphConfigError(ValueError):
    detail: str
    rule_id: str = "CONFIG.SCHEMA.PARSE"
    source_path: str = field(default="", kw_only=True)
    field: str = field(default="", kw_only=True)

    def __str__(self) -> str:
        return f"Graph config error: {self.detail}"


class GraphConfigErrors(GraphConfigError):
    """Independent declaration errors found while parsing one graph."""

    def __init__(self, errors):
        self.errors = tuple(errors)
        first = self.errors[0]
        super().__init__(first.detail, first.rule_id, source_path=first.source_path, field=first.field)

    @classmethod
    def raise_if_any(cls, errors):
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise cls(errors)
