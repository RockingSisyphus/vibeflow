"""Language-neutral request, validation, and implementation fact models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from vibeflow.core.flow_kinds import FlowKindDescriptor, flow_kind_id
from vibeflow.core.contracts import DataProvider, DataRequirement
from vibeflow.core.flow import GraphConfig

if TYPE_CHECKING:
    from vibeflow.core.compiler import CompiledGraph, ExecutionDomains
    from vibeflow.core.findings import HealthFinding


COMPLETIONS = frozenset({"immediate", "suspend"})
EXECUTORS = frozenset({"current", "event_loop", "thread"})


@dataclass(frozen=True)
class ImplementationFact:
    """Static, target-supplied facts about one node implementation."""

    definition_id: str
    flow_kind: FlowKindDescriptor | None = None
    effect_scope: str = ""
    requires: tuple[DataRequirement, ...] = ()
    provides: tuple[DataProvider, ...] = ()
    completion: str = "immediate"
    executor: str = "current"
    source_kind: str = ""
    source_ref: str = ""
    source_export: str = ""

    def __post_init__(self) -> None:
        text_fields = (
            self.definition_id,
            self.effect_scope,
            self.completion,
            self.executor,
            self.source_kind,
            self.source_ref,
            self.source_export,
        )
        if not all(isinstance(value, str) for value in text_fields):
            raise ValueError("implementation facts must contain only strings")
        if self.flow_kind is not None and not isinstance(self.flow_kind, FlowKindDescriptor):
            raise ValueError("implementation flow_kind must be a registered FlowKindDescriptor")
        requires = tuple(self.requires)
        provides = tuple(self.provides)
        if not all(isinstance(item, DataRequirement) for item in requires):
            raise ValueError(
                "implementation requires must contain DataRequirement values"
            )
        if not all(isinstance(item, DataProvider) for item in provides):
            raise ValueError(
                "implementation provides must contain DataProvider values"
            )
        object.__setattr__(self, "requires", requires)
        object.__setattr__(self, "provides", provides)
        if not self.definition_id.strip():
            raise ValueError("implementation definition_id must be non-empty")
        if self.completion not in COMPLETIONS:
            raise ValueError(
                f"implementation completion must be one of {sorted(COMPLETIONS)}"
            )
        if self.executor not in EXECUTORS:
            raise ValueError(
                f"implementation executor must be one of {sorted(EXECUTORS)}"
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "definition_id": self.definition_id,
            "flow_kind": flow_kind_id(self.flow_kind),
            "effect_scope": self.effect_scope,

            "requires": [item.to_dict() for item in self.requires],
            "provides": [item.to_dict() for item in self.provides],
            "completion": self.completion,
            "executor": self.executor,
            "source_kind": self.source_kind,
            "source_ref": self.source_ref,
            "source_export": self.source_export,
        }


@dataclass(frozen=True)
class ImplementationFacts:
    """Deterministic implementation table supplied by a Target frontend."""

    nodes: tuple[ImplementationFact, ...] = ()
    strict: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.strict, bool):
            raise ValueError("implementation facts strict must be a boolean")
        if not all(isinstance(item, ImplementationFact) for item in self.nodes):
            raise ValueError(
                "implementation facts nodes must contain ImplementationFact values"
            )
        ordered = tuple(sorted(self.nodes, key=lambda item: item.definition_id))
        keys = tuple(item.definition_id for item in ordered)
        if len(keys) != len(set(keys)):
            raise ValueError("implementation facts contain duplicate definition_id")
        object.__setattr__(self, "nodes", ordered)

    def get(self, definition_id: str) -> ImplementationFact | None:
        return next(
            (item for item in self.nodes if item.definition_id == definition_id),
            None,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "strict": self.strict,
            "nodes": [item.to_dict() for item in self.nodes],
        }


@dataclass(frozen=True)
class TargetFeatureSet:
    """Portable feature declaration used for validation and audit output."""

    target: str = "generic"
    features: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not isinstance(self.target, str) or not self.target.strip():
            raise ValueError("target feature set target must be non-empty")
        features = frozenset(self.features)
        if not all(isinstance(item, str) and item for item in features):
            raise ValueError("target features must be non-empty strings")
        object.__setattr__(self, "features", features)

    def supports(self, feature: str) -> bool:
        return feature in self.features

    def to_dict(self) -> dict[str, object]:
        return {"target": self.target, "features": sorted(self.features)}


@dataclass(frozen=True)
class ValidatedWorkflow:
    graph: GraphConfig
    implementation_facts: ImplementationFacts = field(
        default_factory=ImplementationFacts
    )
    target_features: TargetFeatureSet = field(default_factory=TargetFeatureSet)

    def __post_init__(self) -> None:
        if not isinstance(self.graph, GraphConfig):
            raise ValueError("validated workflow graph must be a GraphConfig")
        if not isinstance(self.implementation_facts, ImplementationFacts):
            raise ValueError(
                "validated workflow implementation_facts must be ImplementationFacts"
            )
        if not isinstance(self.target_features, TargetFeatureSet):
            raise ValueError(
                "validated workflow target_features must be TargetFeatureSet"
            )


@dataclass(frozen=True)
class CoreCompileRequest:
    graph: GraphConfig
    implementation_facts: ImplementationFacts = field(
        default_factory=ImplementationFacts
    )
    target_features: TargetFeatureSet = field(default_factory=TargetFeatureSet)
    known_nodeset_types: frozenset[str] = field(default_factory=frozenset)
    owner: str = "pipeline"
    declaration_only: bool = False
    checked_execution: ExecutionDomains | None = None
    execution_entry: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.graph, GraphConfig):
            raise ValueError("core compile graph must be a GraphConfig")
        if not isinstance(self.implementation_facts, ImplementationFacts):
            raise ValueError(
                "core compile implementation_facts must be ImplementationFacts"
            )
        if not isinstance(self.target_features, TargetFeatureSet):
            raise ValueError(
                "core compile target_features must be TargetFeatureSet"
            )
        if not isinstance(self.owner, str) or not self.owner.strip():
            raise ValueError("core compile owner must be non-empty")
        object.__setattr__(self, "known_nodeset_types", frozenset(self.known_nodeset_types))


@dataclass(frozen=True)
class CoreCompilation:
    workflow: ValidatedWorkflow
    compiled_graph: "CompiledGraph"
    findings: tuple["HealthFinding", ...] = ()

    @property
    def graph(self) -> "CompiledGraph":
        return self.compiled_graph


__all__ = [
    "COMPLETIONS",
    "EXECUTORS",
    "CoreCompilation",
    "CoreCompileRequest",
    "ImplementationFact",
    "ImplementationFacts",
    "TargetFeatureSet",
    "ValidatedWorkflow",
]
