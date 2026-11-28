"""Prepare a portable workflow, then bind it to Python runtime objects."""
from __future__ import annotations

from dataclasses import dataclass, replace
from inspect import signature
from typing import Mapping

from vibeflow.block_compiler import WorkflowPlan, compile_graph_plan
from vibeflow.block_compiler.compiler import _block_id
from vibeflow.core.compiler import CoreCompilations
from vibeflow.core.config.binding import bind_graph_config
from vibeflow.core.config.scope import normalize_node_config_overrides
from vibeflow.core.descriptors.json_values import thaw_json
from vibeflow.core.flow import GraphConfig, LOOP_DEFINITION_IDS, LoopSpec, LoopStopWhenSpec
from vibeflow.core.models import CoreCompilation, ImplementationFact
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.targets.python.project.check_session import current_python_check
from vibeflow.targets.python.project.compiler import GraphCompiler


@dataclass(frozen=True)
class PreparedPythonWorkflow:
    """Immutable structure plus native binding inputs; never live Node instances."""
    workflow: WorkflowPlan
    graph: GraphConfig
    globals: Mapping[str, Mapping[str, object]]


def prepare_python_workflow(compilation: CoreCompilation, *, registry, global_config=None, node_config_overrides=None,
                            entry=None, for_execution=False, allow_planned_stub=False,
                            core_compilations: CoreCompilations | None = None):
    from vibeflow.targets.python.runtime.errors import PipelineRuntimeError

    try:
        overrides = normalize_node_config_overrides(node_config_overrides or {})
    except ValueError as error:
        raise PipelineRuntimeError(str(error)) from error
    from vibeflow.core.workflows.entries import choose_entry, project_execution_entry
    full_graph = compilation.workflow.graph
    selection = choose_entry(full_graph.entries, full_graph.default_entry, entry) if for_execution else None
    session = current_python_check(registry)
    if core_compilations is None:
        core_compilations = session.core_compilations if session is not None else CoreCompilations()
    checked = session.checked_call_config(full_graph, selection or "", global_config) if session else None
    if checked is not None:
        compilation, config = checked.compilation, checked.config
    elif selection is not None:
        compilation = project_execution_entry(compilation, selection)
    graph, compiled = compilation.workflow.graph, compilation.compiled_graph
    if checked is None or overrides:
        available = set(registry.available())
        config = bind_graph_config(graph, lambda key: registry.descriptor(key) if key in available else None,
            global_config=global_config, node_config_overrides=overrides, path_graph=full_graph,
            include_drafts=not for_execution)
    if config.findings:
        from vibeflow.targets.python.project.registry import NodeRegistryError
        raise NodeRegistryError(config.findings[0].message, findings=config.findings)

    facts = compilation.workflow.implementation_facts
    compilations, globals_by_block = {}, {}
    call_facts = {}
    for subject in config.subjects:
        if subject.planned:
            continue
        path = subject.call_path
        artifact = None if not path else GraphCompiler().compile_with_findings(
            subject.graph, registry=registry, owner=subject.owner, call_path=path,
            implementation_facts=facts, compilations=core_compilations)
        current = artifact.workflow.graph if artifact is not None else graph
        current_compiled = artifact.compiled_graph if artifact is not None else compiled
        key = _block_id(path)
        compilations[path] = current_compiled
        globals_by_block[key] = config.scopes[path]
        for spec in current.nodes:
            nodeset = current.nodeset_types.get(spec.loop.body if spec.definition_id in LOOP_DEFINITION_IDS else spec.definition_id)
            if (spec.definition_id in LOOP_DEFINITION_IDS or nodeset is not None
                    ) and effective_planned_behavior(spec, nodeset).kind != 'python_stub':
                call_facts[(*path,spec.id)] = ImplementationFact(spec.definition_id,
                    completion='suspend' if graph.entry_mode == 'async' else 'immediate',
                    executor='event_loop' if graph.entry_mode == 'async' else 'current')
    try:
        workflow = compile_graph_plan(graph, compiled, implementation_facts=facts,
            compiled_by_path=compilations, call_configs=config.calls, call_execution_facts=call_facts)
    except ValueError as exc:
        raise PipelineRuntimeError(str(exc)) from exc
    if for_execution:
        from vibeflow.targets.python.runtime.helpers import assert_planned_runtime_allowed, planned_items
        planned = checked.planned if checked is not None else planned_items(graph)
        assert_planned_runtime_allowed(planned, allow_stub=allow_planned_stub)
    return PreparedPythonWorkflow(workflow, graph, globals_by_block)


def select_python_entry(prepared, entry=None):
    if prepared.workflow.selected_entry:
        return prepared
    from vibeflow.block_compiler.entries import select_workflow_entry
    from vibeflow.core.workflows.entries import project_entry_config
    workflow = select_workflow_entry(prepared.workflow, entry)
    if not workflow.selected_entry:
        return prepared
    graph = project_entry_config(prepared.graph, workflow.selected_entry, set(workflow.root_block.order))
    return replace(prepared, workflow=workflow, graph=graph)


def bind_python_workflow(prepared, *, source_hash_for_path=None, root_block_trace_available=True):
    """Bind executable facts and the native inputs specific to Python."""
    from vibeflow.core.readiness import incoming_routes
    from vibeflow.targets.python.runtime.block_observation import graph_trace_failures
    from vibeflow.targets.python.runtime.planning import ExecutionPlan, NodeFrame
    from vibeflow.targets.python.runtime.support.planned import resolve_stub_module_path, hash_file

    workflow = prepared.workflow
    trace_failures = graph_trace_failures(workflow)

    def bind(block_id, body):
        block = workflow.block(block_id)
        graph = replace(body, entry_mode=workflow.entry_mode)
        specs = {node.id: node for node in graph.nodes}
        incoming = incoming_routes(route for route in block.routes if route.schedule)
        outgoing = {}
        for route in block.routes:
            outgoing.setdefault(route.source, []).append(route)
        global_template = thaw_json(prepared.globals[block_id])
        frames = {}
        for call in block.nodes:
            stub_module, stub_path, stub_hash = "", "", ""
            is_stub = call.planned_behavior == "python_stub"
            if is_stub:
                spec = specs[call.id]
                nodeset = graph.nodeset_types.get(call.nodeset_type_id)
                stub_module = effective_planned_behavior(spec, nodeset).stub_module
                path = resolve_stub_module_path(stub_module, graph.project_root)
                stub_path = str(path)
                if source_hash_for_path is not None:
                    stub_hash = source_hash_for_path(path)
                elif path.is_file():
                    stub_hash = hash_file(path)

            subplan = bind(call.child_block, graph.nodeset_types[call.nodeset_type_id].graph) if call.child_block else None
            frames[call.id] = NodeFrame(
                id=call.id, definition_id=call.definition_id, node=None,
                requires=call.requires, provides=call.provides, params=call.params.to_value(),
                global_config=global_template if is_stub or not (call.is_nodeset or call.is_loop) else None,
                max_concurrency=call.max_concurrency,
                incoming=tuple(incoming.get(call.id, ())), outgoing=tuple(outgoing.get(call.id, ())),
                flow_kind=call.flow_kind, is_nodeset=call.is_nodeset, is_loop=call.is_loop,
                status=call.status, effect_scope="unconstrained" if is_stub else call.effect_scope,
                nodeset_type_id=call.nodeset_type_id, exports=call.exports,
                loop_spec=_runtime_loop(subplan.block.loop if subplan is not None else None),
                execution_lock=call.execution_lock, subplan=subplan,
                workflow_operations=call.workflow_operations.to_value(), completion=call.completion,
                planned_stub_module=stub_module, planned_stub_path=stub_path, planned_stub_hash=stub_hash,
            )
        reason = trace_failures[block_id]
        if block_id == workflow.entry_block and not root_block_trace_available and not reason:
            reason = "graph_block_not_available"
        return ExecutionPlan(
            graph=graph, block=block, workflow_plan=workflow, frames=frames, block_trace_failure=reason,
            contains_execution_locks=bool(block.execution_lock) or any(
                not frame.is_planned and (frame.execution_lock or (
                    frame.subplan and frame.subplan.contains_execution_locks
                )) for frame in frames.values()
            ),
        )

    return bind(workflow.entry_block, prepared.graph)


def bind_node_instances(plan, registry):
    frames = {}
    for frame in plan.frames.values():
        if frame.subplan is not None:
            frame = replace(frame, subplan=bind_node_instances(frame.subplan, registry))
        elif not (frame.is_nodeset or frame.is_loop or frame.is_planned_stub):
            node = registry.get(frame.definition_id)()
            frame = replace(frame, node=node, accepts_context=len(signature(node.run_pure).parameters) == 3)
        frames[frame.id] = frame
    return replace(plan, frames=frames)


def _runtime_loop(loop):
    if loop is None:
        return LoopSpec()
    stop = loop.stop_when
    return LoopSpec(
        body=loop.body_type_key, max_iterations=loop.max_iterations, stop_after=loop.stop_after or 0,
        stop_when=LoopStopWhenSpec(stop.key, stop.literal) if stop is not None else LoopStopWhenSpec(),
        carry=loop.carry, collect=loop.collect, outputs=loop.outputs,
    )
