from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Callable, Mapping

from vibeflow.core.compiler import CompiledGraph, CoreCompilations
from vibeflow.core.contracts import provider_keys, requirement_types
from vibeflow.block_compiler.model import BlockPlan, DataProviderPlan, DataRequirementPlan, ExecutionLockPlan, RoutePlan, WorkflowPlan
from vibeflow.core.flow import GraphConfig, STATUS_IMPLEMENTED, STATUS_PLANNED
from vibeflow.targets.python.sdk.composites import CompositeRuntime
from vibeflow.targets.python.sdk.protocols import PureNode
from vibeflow.targets.python.project.registry import NodeRegistry
from vibeflow.core.config.scope import ConfigScope, attach_global_config


@dataclass(frozen=True)
class NodeFrame:
    id: str
    definition_id: str
    node: PureNode | None
    requires: tuple[DataRequirementPlan, ...]
    provides: tuple[DataProviderPlan, ...]
    params: Mapping[str, object]
    incoming: tuple[RoutePlan, ...]
    outgoing: tuple[RoutePlan, ...]
    is_nodeset: bool
    link_kind: str = ""
    flow_scope: Callable | None = None
    status: str = STATUS_IMPLEMENTED
    effect_scope: str = "unconstrained"
    max_concurrency: int = 8
    nodeset_type_id: str = ""
    composite_strategy: CompositeRuntime | None = None
    composite_options: Mapping[str, object] = field(default_factory=dict)
    execution_lock: ExecutionLockPlan | None = None
    subplan: "ExecutionPlan | None" = None
    accepts_context: bool = False
    planned_stub_module: str = ""
    planned_stub_path: str = ""
    planned_stub_hash: str = ""
    workflow_operations: Mapping[str, object] = field(default_factory=dict)
    completion: str = "immediate"
    global_config: Mapping[str, object] | None = None
    async_dispatch: str = field(default="thread", kw_only=True)

    def invocation_params(self) -> dict[str, object]:
        return deepcopy(attach_global_config(self.params, self.global_config))

    @cached_property
    def schedule_outgoing(self) -> tuple[RoutePlan, ...]:
        return tuple(edge for edge in self.outgoing if edge.schedule)

    @property
    def is_planned_stub(self) -> bool:
        return bool(self.planned_stub_module)

    @property
    def is_planned(self) -> bool:
        return self.status == STATUS_PLANNED

    @cached_property
    def require_types(self) -> tuple[str, ...]:
        return requirement_types(self.requires)

    @cached_property
    def provide_keys(self) -> tuple[str, ...]:
        return provider_keys(self.provides)


@dataclass(frozen=True)
class ExecutionPlan:
    """Prepared Python frames and their corresponding portable block."""

    graph: GraphConfig
    block: BlockPlan
    workflow_plan: WorkflowPlan
    frames: Mapping[str, NodeFrame]
    block_trace_failure: str
    edge_handlers: Mapping[object, Callable]
    contains_execution_locks: bool = False

    def frame(self, name: str) -> NodeFrame:
        return self.frames[name]

    @property
    def block_id(self):
        return self.block.id

    @property
    def order(self):
        return self.block.order

    @cached_property
    def positions(self):
        return {name: position for position, name in enumerate(self.order)}

    def source_position(self, envelope):
        return self.positions.get(envelope.source_node, -1)

    @cached_property
    def input_targets(self):
        return tuple(name for name in self.order if self.block.readiness[name].seed_from_inputs)

    def to_workflow_plan(
        self,
        *,
        workflow_id: str | None = None,
        source_by_definition: Mapping[str, object] | None = None,
        pipeline_inputs: object | None = None,
        pipeline_outputs: object | None = None,
    ):
        """Expose the prepared common plan with native call parameters.

        The import remains lazy so the established Python execution path does
        not acquire a dependency cycle. Non-JSON Python params fail explicitly
        in the portable planner while remaining valid for Python execution.
        """

        from vibeflow.targets.python.runtime.support.portable_adapter import (
            workflow_plan_from_execution_plan,
        )

        return workflow_plan_from_execution_plan(
            self,
            workflow_id=workflow_id,
            source_by_definition=source_by_definition,
            pipeline_inputs=pipeline_inputs,
            pipeline_outputs=pipeline_outputs,
        )


def build_execution_plan(
    graph: GraphConfig,
    compiled: CompiledGraph | None = None,
    *,
    registry: NodeRegistry,
    node_config_overrides: Mapping[str, Mapping[str, Any]] | None = None,
    global_config: Mapping[str, Any] | ConfigScope | None = None,
    runtime_options: object | None = None,
    plugin_registry: object | None = None,
    instantiate: bool = True,
    entry: str | None = None,
) -> ExecutionPlan:
    """Bind this operation's checked graph and implementation facts to Python.

    The Python Target API also accepts the caller's compiled topology. Runtime
    binding uses the complete compilation from the current registry scope.
    """
    from vibeflow.targets.python.runtime.preparation import prepare_python_workflow, bind_python_workflow, bind_node_instances
    from vibeflow.targets.python.project.check_session import current_python_check
    from vibeflow.targets.python.runtime.options import runtime_options as normalize_options

    session = current_python_check(registry)
    compilations = session.core_compilations if session is not None else CoreCompilations()
    compilation = session.checked_compilation(graph) if session is not None else None
    if compilation is None or (graph.entries and compilation.compiled_graph.execution_entry is None):
        from vibeflow.core.workflows.entries import choose_entry
        from vibeflow.targets.python.project.compiler import GraphCompiler
        compilation = GraphCompiler().compile_with_findings(graph, registry=registry, plugin_registry=plugin_registry,
            compilations=compilations, execution_entry=choose_entry(graph.entries, graph.default_entry, entry))
    if getattr(registry, "_loaders", {}):
        from vibeflow.targets.python.project.sources import collect_workflow_source_context
        collect_workflow_source_context(registry, compilation.workflow.graph)
    prepared = prepare_python_workflow(compilation, registry=registry,
        global_config=global_config, node_config_overrides=node_config_overrides,
        for_execution=True, allow_planned_stub=normalize_options(runtime_options).allow_planned_stub,
        core_compilations=compilations)
    plan = bind_python_workflow(prepared, source_roots=getattr(registry, "source_roots", ()),
                                namespaces=registry.source_namespaces)
    return bind_node_instances(plan, registry) if instantiate else plan


__all__ = ["ExecutionPlan", "NodeFrame", "build_execution_plan"]
