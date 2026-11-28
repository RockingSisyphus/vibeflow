"""Compile validated Core workflows into the canonical Block Compiler IR."""

from __future__ import annotations

from dataclasses import replace
from pathlib import PurePath
from typing import Mapping, Sequence

from vibeflow.block_compiler.model import (
    WORKFLOW_ABI_VERSION,
    BlockPlan,
    DataProviderPlan,
    DataRequirementPlan,
    ExecutionLockPlan,
    LoopCarryPlan,
    LoopCollectPlan,
    LoopOutputPlan,
    LoopPlan,
    NodeCallPlan,
    PipelineInputSpec,
    PipelineOutputSpec,
    PortablePlanError,
    RoutePlan,
    SourceRef,
    WorkflowPlan,
    WorkflowEntryPlan,
    freeze_json_object,
)
from vibeflow.core.compiler import CompiledGraph, CoreCompilations, ExecutionDomains, ExecutionLockBinding
from vibeflow.core.flow import (
    LOOP_DEFINITION_IDS,
    GraphConfig,
    LoopSpec,
    NodeCallSpec,
    STATUS_PLANNED,
)
from vibeflow.core.models import (
    CoreCompileRequest,
    ImplementationFacts,
    TargetFeatureSet,
    ValidatedWorkflow,
)
from vibeflow.core.graph_calls import graph_call_subjects
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.core.conditions import Condition
from vibeflow.core.config.binding import CallConfig
from vibeflow.core.config.concurrency import business_config, dispatch_limit


def compile_workflow(
    workflow: ValidatedWorkflow,
    implementation_facts: ImplementationFacts,
    *,
    call_execution_facts: Mapping[tuple[str, ...], object] | None = None,
) -> WorkflowPlan:
    """Compile a validated workflow using static Target implementation facts."""

    if not isinstance(workflow, ValidatedWorkflow):
        raise TypeError("workflow must be a ValidatedWorkflow")
    if not isinstance(implementation_facts, ImplementationFacts):
        raise TypeError("implementation_facts must be ImplementationFacts")
    compilations = CoreCompilations()
    root = compilations.compile(CoreCompileRequest(workflow.graph, implementation_facts, workflow.target_features))
    graph = root.workflow.graph
    compiled_by_path = _compile_call_graphs(graph, compilations, implementation_facts, workflow.target_features)
    return compile_graph_plan(
        graph,
        root.compiled_graph,
        compiled_by_path=compiled_by_path,
        source_by_definition=_sources_from_facts(implementation_facts),
        implementation_facts=implementation_facts,
        call_execution_facts=call_execution_facts,
    )


def _compile_call_graphs(graph, compilations, facts, features, checked=None):
    by_path = dict(checked or {})
    for subject in graph_call_subjects(graph):
        path = subject.call_path
        if path and path not in by_path:
            by_path[path] = compilations.compile(CoreCompileRequest(subject.graph, facts, features,
                owner=f"block {_block_id(path)}")).compiled_graph
    return by_path


def compile_graph_plan(
    graph: GraphConfig,
    compiled: CompiledGraph,
    *,
    workflow_id: str | None = None,
    source_by_definition: Mapping[str, SourceRef] | None = None,
    compiled_by_path: Mapping[tuple[str, ...], CompiledGraph] | None = None,
    call_configs: Mapping[tuple[str, ...], CallConfig] | None = None,
    pipeline_inputs: Sequence[PipelineInputSpec] | None = None,
    pipeline_outputs: Sequence[PipelineOutputSpec] | None = None,
    implementation_facts: ImplementationFacts | None = None,
    call_execution_facts: Mapping[tuple[str, ...], object] | None = None,
    target_features: TargetFeatureSet | None = None,
    compile_nested: bool = False,
) -> WorkflowPlan:
    """Assemble canonical IR from a Core graph compilation."""

    if compile_nested:
        compiled_by_path = _compile_call_graphs(graph, CoreCompilations(), implementation_facts or ImplementationFacts(),
            target_features or TargetFeatureSet(), compiled_by_path)
    resolved_inputs = _root_inputs(graph, pipeline_inputs)
    resolved_outputs = _root_outputs(graph, pipeline_outputs)
    state = _PlannerState(
        source_by_definition,
        execution_domains=compiled.execution_domains,
        compiled_by_path=compiled_by_path,
        call_configs=call_configs,
        implementation_facts=implementation_facts,
        call_execution_facts=call_execution_facts,
    )
    root_id = _block_id(())
    state.add_graph_block(
        graph,
        compiled,
        path=(),
        kind="workflow",
        loop=None,
        active_nodesets=(),
    )
    state.blocks[0] = replace(state.blocks[0], inputs=resolved_inputs, outputs=resolved_outputs)
    entries = []
    for name, definition in graph.entries.items():
        selected = compiled.entries[name]
        entries.append(WorkflowEntryPlan(name, definition.start, selected.topology.order,
            _pipeline_inputs(selected.inputs) if definition.inputs is not None else None,
            _pipeline_outputs(selected.outputs) if definition.outputs is not None else None))
    return WorkflowPlan(
        abi_version=WORKFLOW_ABI_VERSION,
        workflow_id=_workflow_id(graph, workflow_id),
        source=_graph_source(graph, _workflow_id(graph, workflow_id)),
        entry_block=root_id,
        blocks=tuple(state.blocks),
        entry_mode=graph.entry_mode,
        named_entries=tuple(entries), default_entry=graph.default_entry,
        selected_entry=graph.selected_entry,
    )


class _PlannerState:
    def __init__(
        self,
        source_by_definition: Mapping[str, SourceRef] | None,
        *,
        execution_domains: ExecutionDomains,
        compiled_by_path: Mapping[tuple[str, ...], CompiledGraph] | None = None,
        call_configs: Mapping[tuple[str, ...], CallConfig] | None = None,
        implementation_facts: ImplementationFacts | None = None,
        call_execution_facts: Mapping[tuple[str, ...], object] | None = None,
    ) -> None:
        self.execution_domains = execution_domains
        self.implementation_facts = implementation_facts or ImplementationFacts()
        self.call_execution_facts = dict(call_execution_facts or {})
        self.source_by_definition = _sources_from_facts(self.implementation_facts)
        self.source_by_definition.update(_normalize_source_map(source_by_definition))
        self.compiled_by_path = dict(compiled_by_path or {})
        self.call_configs = call_configs or {}
        self.blocks: list[BlockPlan] = []

    def add_graph_block(
        self,
        graph: GraphConfig,
        compiled: CompiledGraph,
        *,
        path: tuple[str, ...],
        kind: str,
        loop: LoopPlan | None,
        active_nodesets: tuple[str, ...],
    ) -> None:
        children: list[
            tuple[
                GraphConfig,
                CompiledGraph,
                tuple[str, ...],
                str,
                LoopPlan | None,
                tuple[str, ...],
            ]
        ] = []
        nodes: list[NodeCallPlan] = []
        for spec in graph.nodes:
            is_loop = spec.definition_id in LOOP_DEFINITION_IDS
            is_nodeset = spec.definition_id in graph.nodeset_types and not is_loop
            nodeset = graph.nodeset_types.get(spec.loop.body if is_loop else spec.definition_id) if (is_loop or is_nodeset) else None
            behavior = effective_planned_behavior(spec, nodeset)
            planned_invocation = (
                spec.status == STATUS_PLANNED
                or getattr(nodeset, "status", "implemented") == STATUS_PLANNED
            )
            # A planned nodeset is an architecture/review declaration, not an
            # executable subtree. Its children must not influence Target
            # feature gates or root execution-domain facts.
            has_child = (
                nodeset is not None
                and not planned_invocation
                and behavior.kind != "python_stub"
            )
            child_path = (*path, spec.id)
            child_block = _block_id(child_path) if has_child else ""
            node_plan = self._graph_node(
                spec,
                compiled=compiled,
                nodeset=nodeset,
                is_loop=is_loop,
                is_nodeset=is_nodeset,
                child_block=child_block,
                planned_behavior=behavior.kind,
                call_path=child_path,
            )
            nodes.append(node_plan)
            if not has_child or nodeset is None:
                continue
            if nodeset.type_key in active_nodesets:
                chain = " -> ".join((*active_nodesets, nodeset.type_key))
                raise PortablePlanError(f"recursive nodeset reference cannot be represented as finite blocks: {chain}")
            child_compiled = self.compiled_by_path.get(child_path)
            if child_compiled is None:
                raise PortablePlanError(
                    f"nested block {_block_id(child_path)} requires an execution plan or compiled_by_path entry"
                )
            child_kind = "loop" if is_loop else "nodeset"
            child_loop = _loop_plan(spec.loop) if is_loop else None
            children.append(
                (
                    nodeset.graph,
                    child_compiled,
                    child_path,
                    child_kind,
                    child_loop,
                    (*active_nodesets, nodeset.type_key),
                )
            )
        self.blocks.append(
            _block(
                graph,
                compiled,
                path=path,
                kind=kind,
                loop=loop,
                nodes=tuple(nodes),
                execution_lock=_declared_lock_plan(self.execution_domains.block_locks.get(path)),
                contains_global_state=path in self.execution_domains.global_state_scopes,
            )
        )
        for (
            child_graph,
            child_compiled,
            child_path,
            child_kind,
            child_loop,
            child_active,
        ) in children:
            self.add_graph_block(
                child_graph,
                child_compiled,
                path=child_path,
                kind=child_kind,
                loop=child_loop,
                active_nodesets=child_active,
            )

    def _graph_node(
        self,
        spec: NodeCallSpec,
        *,
        compiled: CompiledGraph,
        nodeset: object | None,
        is_loop: bool,
        is_nodeset: bool,
        child_block: str,
        planned_behavior: str,
        call_path: tuple[str, ...],
    ) -> NodeCallPlan:
        exports = tuple(getattr(nodeset, "provides", ())) if nodeset is not None else ()
        nodeset_type_id = str(getattr(nodeset, "type_key", ""))
        flow_kind = compiled.flow_kinds.get(spec.id)
        status = (
            STATUS_PLANNED
            if spec.status == STATUS_PLANNED
            or getattr(nodeset, "status", "implemented") == STATUS_PLANNED
            else spec.status
        )
        completion, executor = self._execution_semantics(spec, call_path=call_path, native=is_nodeset or is_loop)
        effect_scope = compiled.effect_scopes[spec.id]
        config = self.call_configs.get(call_path)
        if config is None:
            config = CallConfig(business_config(spec.params), dispatch_limit(spec.params))
        return NodeCallPlan(
            id=spec.id,
            definition_id=spec.definition_id,
            implementation=self._source(spec.definition_id),
            requires=_requirements(spec.requires),
            provides=_providers(spec.provides),
            params=freeze_json_object(
                config.params,
                path=f"node[{'.'.join(call_path)}].params",
            ),
            config_overrides=freeze_json_object(
                spec.node_config_overrides,
                path=f"node[{spec.id}].node_config_overrides",
            ),
            flow_kind=flow_kind,
            join_policy=spec.join_policy,
            max_concurrency=config.max_concurrency,
            status=status,
            planned_behavior=planned_behavior,
            is_nodeset=is_nodeset,
            is_loop=is_loop,
            nodeset_type_id=nodeset_type_id,
            child_block=child_block,
            exports=_providers(exports),
            allow_config_override=spec.allow_config_override,
            display_name=spec.metadata.display_name,
            description=spec.metadata.description,
            completion=completion,
            executor=executor,
            effect_scope=effect_scope,
            workflow_operations=freeze_json_object(config.operation_facts()),

            execution_lock=_declared_lock_plan(self.execution_domains.call_locks.get(call_path)),
            contains_global_state=call_path in self.execution_domains.global_state_scopes,
        )

    def _source(self, definition_id: str) -> SourceRef:
        return self.source_by_definition.get(definition_id, SourceRef(kind="catalog", ref=definition_id))

    def _execution_semantics(self, spec: NodeCallSpec, *, call_path, native=False):
        fact = self.call_execution_facts.get(call_path)
        if fact is None and not native:
            fact = self.implementation_facts.get(spec.definition_id)
        if fact is None:
            return ("immediate", "current")
        return (fact.completion, fact.executor)


def _block(
    graph: GraphConfig,
    compiled: CompiledGraph,
    *,
    path: tuple[str, ...],
    kind: str,
    loop: LoopPlan | None,
    nodes: tuple[NodeCallPlan, ...],
    execution_lock: ExecutionLockPlan | None,
    contains_global_state: bool,
) -> BlockPlan:
    routes = _routes(compiled)
    incoming = {route.target for route in routes if route.schedule}
    outgoing = {route.source for route in routes if route.schedule}
    terminal_by_id = {node.id: node.is_terminal for node in nodes}
    entries = tuple(node_id for node_id in compiled.order if node_id not in incoming and terminal_by_id.get(node_id, False))
    exits = tuple(node_id for node_id in compiled.order if node_id not in outgoing and terminal_by_id.get(node_id, False))
    return BlockPlan(
        id=_block_id(path),
        kind=kind,
        path=path,
        source=_graph_source(graph, _block_id(path)),
        inputs=_pipeline_inputs(graph.inputs),
        outputs=_pipeline_outputs(graph.outputs),
        nodes=nodes,
        routes=routes,
        order=compiled.order,
        entries=entries,
        exits=exits,
        max_steps=graph.max_steps,
        loop=loop,
        execution_lock=execution_lock,
        contains_global_state=contains_global_state,
    )


def _routes(compiled: CompiledGraph) -> tuple[RoutePlan, ...]:
    return tuple(
        RoutePlan(edge.source, edge.target, edge.condition, schedule=edge.schedule, transfer=edge.transfer)
        for edge in compiled.edges
    )


def _loop_plan(spec: LoopSpec) -> LoopPlan:
    stop_when = (
        Condition(key=spec.stop_when.source, operator="==", literal=spec.stop_when.equals)
        if spec.stop_when.source
        else None
    )
    return LoopPlan(
        body_type_key=spec.body,
        max_iterations=spec.max_iterations,
        stop_after=spec.stop_after or None,
        stop_when=stop_when,
        carry=tuple(LoopCarryPlan(item.source, item.target, item.update) for item in spec.carry),
        collect=tuple(LoopCollectPlan(item.source, item.target, item.mode) for item in spec.collect),
        outputs=tuple(LoopOutputPlan(item.source, item.target) for item in spec.outputs),
    )


def _declared_lock_plan(binding: ExecutionLockBinding | None) -> ExecutionLockPlan | None:
    if binding is None or binding.inherited:
        return None
    return ExecutionLockPlan(key=binding.key, scope=binding.scope)


def _sources_from_facts(
    facts: ImplementationFacts,
) -> dict[str, SourceRef]:
    return {
        fact.definition_id: SourceRef(
            kind=fact.source_kind or "catalog",
            ref=fact.source_ref or fact.definition_id,
            export=fact.source_export,
        )
        for fact in facts.nodes
    }


def _normalize_source_map(
    values: Mapping[str, SourceRef] | None,
) -> dict[str, SourceRef]:
    sources: dict[str, SourceRef] = {}
    for definition_id, source in (values or {}).items():
        if not isinstance(definition_id, str) or not definition_id.strip():
            raise PortablePlanError(
                "implementation source keys must be non-empty strings"
            )
        if not isinstance(source, SourceRef):
            raise PortablePlanError(
                f"implementation source for '{definition_id}' must be a SourceRef"
            )
        sources[definition_id] = source
    return sources


def _providers(items: Sequence[object]) -> tuple[DataProviderPlan, ...]:
    return tuple(
        DataProviderPlan(
            key=str(getattr(item, "key", "")),
            type=str(getattr(item, "type", "")),
            display_name=str(getattr(item, "display_name", "")),
        )
        for item in items
    )


def _requirements(items: Sequence[object]) -> tuple[DataRequirementPlan, ...]:
    return tuple(
        DataRequirementPlan(
            type=str(getattr(item, "type", "")),
            cardinality=str(getattr(item, "cardinality", "")),
            display_name=str(getattr(item, "display_name", "")),
        )
        for item in items
    )


def _pipeline_inputs(inputs) -> tuple[PipelineInputSpec, ...]:
    return tuple(
        PipelineInputSpec(
            key=item.key,
            type=item.type,
            required=item.required,
            display_name=item.display_name,
        )
        for item in inputs
    )


def _pipeline_outputs(outputs) -> tuple[PipelineOutputSpec, ...]:
    return tuple(
        PipelineOutputSpec(
            type=item.type,
            cardinality=item.cardinality,
            as_key=str(getattr(item, "public_name", "") or getattr(item, "alias", "") or item.type),
            display_name=item.display_name,
        )
        for item in outputs
    )


def _root_inputs(
    graph: GraphConfig,
    supplied: Sequence[PipelineInputSpec] | None,
) -> tuple[PipelineInputSpec, ...]:
    values = tuple(supplied) if supplied is not None else _pipeline_inputs(graph.inputs)
    expected = tuple((item.key, item.type, item.required) for item in graph.inputs)
    actual = tuple((item.key, item.type, item.required) for item in values)
    if actual != expected:
        raise PortablePlanError("portable pipeline inputs must match GraphConfig input key/type/required order")
    return values


def _root_outputs(
    graph: GraphConfig,
    supplied: Sequence[PipelineOutputSpec] | None,
) -> tuple[PipelineOutputSpec, ...]:
    values = tuple(supplied) if supplied is not None else _pipeline_outputs(graph.outputs)
    expected = tuple((item.type, item.cardinality) for item in graph.outputs)
    actual = tuple((item.type, item.cardinality) for item in values)
    if actual != expected:
        raise PortablePlanError("portable pipeline outputs must match GraphConfig output type/cardinality order")
    if len({item.as_key for item in values}) != len(values):
        raise PortablePlanError("portable pipeline outputs must have unique aliases")
    return values


def _workflow_id(graph: GraphConfig, supplied: str | None) -> str:
    if supplied is not None and supplied.strip():
        return supplied.strip()
    if graph.source_path:
        return PurePath(graph.source_path).stem
    return graph.root_id or "workflow"


def _graph_source(graph: GraphConfig, fallback: str) -> SourceRef:
    if graph.source_path:
        return SourceRef(kind="config", ref=graph.source_path)
    if graph.root_path:
        return SourceRef(kind="config_root", ref=graph.root_path)
    return SourceRef(kind="graph", ref=fallback)


def _block_id(path: tuple[str, ...]) -> str:
    if not path:
        return "block:/"
    escaped = (part.replace("~", "~0").replace("/", "~1") for part in path)
    return "block:/" + "/".join(escaped)
