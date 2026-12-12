"""Contracts between flow plugins and the shared compiler."""

from dataclasses import dataclass, field
from typing import Callable, TYPE_CHECKING

from vibeflow.core.constants import TARGET_FEATURE_NODE_FLOW_SCOPE

if TYPE_CHECKING:
    from vibeflow.core.descriptors.models import NodeDescriptor, SourceLocator
    from vibeflow.core.flow import EdgeSpec, NodeCallSpec, NodesetTypeSpec
    from vibeflow.core.findings import HealthFinding
    from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor


DEFAULT_FLOW_KIND = "process"


@dataclass(frozen=True)
class FlowGraphContext:
    """One effective graph. Only calls of the bound kind are in nodes."""

    nodes: tuple["NodeCallSpec", ...]
    edges: tuple["EdgeSpec", ...]
    schedule_edges: tuple["EdgeSpec", ...]


@dataclass(frozen=True)
class FlowTopology:
    entries: frozenset[str] = frozenset()
    exits: frozenset[str] = frozenset()

    def select(self, active):
        return FlowTopology(self.entries & active, self.exits & active)


@dataclass(frozen=True)
class FlowExecutionContext:
    path: tuple[str, ...]
    lock_key: str | None
    owner: str
    entry_mode: str = "sync"
    linked_topology: FlowTopology | None = None


@dataclass(frozen=True)
class FlowExecution:
    """Portable execution requests from a flow compiler implementation."""

    required_features: tuple[str, ...] = ()
    runtime: "SourceLocator | None" = None
    findings: tuple["HealthFinding", ...] = ()

    def __post_init__(self):
        if self.runtime is not None:
            _validate_runtime_source(self.runtime)
            if TARGET_FEATURE_NODE_FLOW_SCOPE not in self.required_features:
                object.__setattr__(self, "required_features", (*self.required_features, TARGET_FEATURE_NODE_FLOW_SCOPE))


def _validate_runtime_source(source: "SourceLocator") -> None:
    from vibeflow.core.descriptors.models import SourceLocator

    if not isinstance(source, SourceLocator) or not source.export:
        raise ValueError("flow runtime must name an exported source implementation")


@dataclass(frozen=True)
class BoundFlowExecution(FlowExecution):
    """An execution request combined with the registered composite runtime."""

    composite_runtime: "SourceLocator | None" = None

    def sources(self):
        return tuple(source for source in (self.runtime, self.composite_runtime) if source is not None)


@dataclass(frozen=True)
class LinkedRelation:
    edge_type: "EdgeTypeDescriptor"
    target: tuple[str, ...]


@dataclass(frozen=True)
class CompositeBinding:
    options: dict = field(default_factory=dict)
    long_lived_endpoint: bool = False
    relations: tuple[LinkedRelation, ...] = ()


class FlowNodeValidationError(ValueError):
    """An invalid node declaration with a plugin-owned diagnostic and field."""

    def __init__(self, message: str, *, code: str, field: str):
        super().__init__(message)
        self.code = code
        self.field = field


@dataclass(frozen=True)
class FlowCompiler:
    """Optional phase-specific behavior owned by a FlowKind plugin."""

    validate_node: Callable[["NodeDescriptor | NodeCallSpec"], None] | None = None
    analyze_graph: Callable[[FlowGraphContext], FlowTopology] | None = None
    plan_execution: Callable[[FlowExecutionContext], FlowExecution] | None = None
    bind_composite: Callable[["NodeCallSpec", "NodesetTypeSpec", "NodeDescriptor"], CompositeBinding] | None = None
    composite_runtime: "SourceLocator | None" = None

    def __post_init__(self):
        for callback in (self.validate_node, self.analyze_graph, self.plan_execution, self.bind_composite):
            if callback is not None and not callable(callback):
                raise ValueError("flow compiler implementations must be callable")
        if (self.bind_composite is None) != (self.composite_runtime is None):
            raise ValueError("composite compiler and runtime must be declared together")
        if self.composite_runtime is not None:
            _validate_runtime_source(self.composite_runtime)


@dataclass(frozen=True)
class FlowKindDescriptor:
    id: str
    compiler: FlowCompiler = field(default_factory=FlowCompiler, repr=False)

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip() or self.id != self.id.strip():
            raise ValueError("flow_kind.id must be a non-empty identifier without surrounding whitespace")
        if not isinstance(self.compiler, FlowCompiler):
            raise ValueError("flow_kind compiler binding must be a FlowCompiler")

    def to_dict(self):
        return {"kind": "flow_kind", "id": self.id}


def flow_kind_id(kind: FlowKindDescriptor | None) -> str | None:
    return kind.id if kind is not None else None
