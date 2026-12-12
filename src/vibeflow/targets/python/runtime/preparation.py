"""Prepare a portable workflow, then bind it to Python runtime objects."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from inspect import signature
from pathlib import Path
from typing import Mapping

from vibeflow.block_compiler import WorkflowPlan, compile_graph_plan
from vibeflow.block_compiler.model import SourceRef
from vibeflow.block_compiler.compiler import _block_id
from vibeflow.core.compiler import CoreCompilations
from vibeflow.core.config.binding import bind_graph_config
from vibeflow.core.config.scope import normalize_node_config_overrides
from vibeflow.core.descriptors.json_values import thaw_json
from vibeflow.core.flow import GraphConfig
from vibeflow.core.models import CoreCompilation, ImplementationFact
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.core.nodeset_dependencies import nodeset_call_target
from vibeflow.targets.python.project.check_session import current_python_check
from vibeflow.targets.python.project.compiler import GraphCompiler


@dataclass(frozen=True)
class PreparedPythonWorkflow:
    """Immutable structure plus native binding inputs; never live Node instances."""
    workflow: WorkflowPlan
    graph: GraphConfig
    globals: Mapping[str, Mapping[str, object]]
    flow_module_origins: Mapping[str, Path] = field(default_factory=dict)


def prepare_python_workflow(compilation: CoreCompilation, *, registry, global_config=None, node_config_overrides=None,
                            for_execution=False, allow_planned_stub=False,
                            core_compilations: CoreCompilations | None = None):
    from vibeflow.targets.python.runtime.errors import PipelineRuntimeError
    from vibeflow.targets.python.runtime.flow_plugins import check_flow_sources, resolve_runtime_source

    try:
        overrides = normalize_node_config_overrides(node_config_overrides or {})
    except ValueError as error:
        raise PipelineRuntimeError(str(error)) from error
    from vibeflow.core.workflows.entries import project_execution_entry
    full_graph = compilation.workflow.graph
    selection = compilation.compiled_graph.execution_entry if for_execution else None
    session = current_python_check(registry)
    if core_compilations is None:
        core_compilations = session.core_compilations if session is not None else CoreCompilations()
    checked = session.checked_call_config(full_graph, selection or "", global_config) if session else None
    if checked is not None:
        compilation, config = checked.compilation, checked.config
    elif selection is not None:
        compilation = project_execution_entry(compilation, selection)
    graph, compiled = compilation.workflow.graph, compilation.compiled_graph
    if checked is not None:
        flow_sources, source_findings = checked.flow_sources, ()
    else:
        flow_sources, source_findings = check_flow_sources(compiled.execution_domains,
            source_roots=getattr(registry, "source_roots", ()) or (graph.project_root,))
    errors = tuple(item for item in (*compilation.findings, *source_findings) if item.severity == "error")
    if errors:
        from vibeflow.targets.python.project.registry import NodeRegistryError
        raise NodeRegistryError(errors[0].message, findings=errors)
    domains = compiled.execution_domains
    def resolved(source):
        return flow_sources[source].locator if source is not None else None

    compiled = replace(compiled, execution_domains=replace(domains, flow_executions={
        path: replace(plan, runtime=resolved(plan.runtime), composite_runtime=resolved(plan.composite_runtime))
        for path, plan in domains.flow_executions.items()
    }))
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
            implementation_facts=facts, compilations=core_compilations,
            checked_execution=compiled.execution_domains.for_block(path))
        current = artifact.workflow.graph if artifact is not None else graph
        current_compiled = artifact.compiled_graph if artifact is not None else compiled
        key = _block_id(path)
        compilations[path] = current_compiled
        globals_by_block[key] = config.scopes[path]
        for spec in current.nodes:
            call_path = (*path, spec.id)
            execution = compiled.execution_domains.flow_executions.get(call_path)
            if execution is not None and execution.composite_runtime is not None:
                continue
            nodeset = current.nodeset_types.get(nodeset_call_target(spec))
            if nodeset is not None and effective_planned_behavior(spec, nodeset).kind != 'python_stub':
                call_facts[call_path] = ImplementationFact(spec.definition_id,
                    completion='suspend' if graph.entry_mode == 'async' else 'immediate',
                    executor='event_loop' if graph.entry_mode == 'async' else 'current')
    try:
        workflow = compile_graph_plan(graph, compiled, implementation_facts=facts,
            compiled_by_path=compilations, call_configs=config.calls, call_execution_facts=call_facts)
    except ValueError as exc:
        raise PipelineRuntimeError(str(exc)) from exc
    from vibeflow.targets.python.runtime.helpers import require_executable_planned_calls
    require_executable_planned_calls(workflow, allow_stub=allow_planned_stub)
    module_origins = {source.locator.ref: source.environment_path for source in flow_sources.values()
                      if source.environment_path is not None}
    roots = tuple(Path(path).resolve() for path in getattr(registry, "source_roots", ()) or (graph.project_root,))
    edge_sources = {}
    for block in workflow.blocks:
        for route in block.routes:
            if route.runtime not in edge_sources:
                source = resolve_runtime_source(route.runtime, roots)
                edge_sources[route.runtime] = SourceRef(**source.locator.to_dict())
                if source.environment_path is not None:
                    module_origins[source.locator.ref] = source.environment_path
    workflow = replace(workflow, blocks=tuple(replace(block, routes=tuple(
        replace(route, runtime=edge_sources[route.runtime]) for route in block.routes)) for block in workflow.blocks))
    return PreparedPythonWorkflow(workflow, graph, globals_by_block, module_origins)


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


def bind_python_workflow(prepared, *, source_roots=(), namespaces=None, source_hash_for_path=None):
    """Bind executable facts and the native inputs specific to Python."""
    from vibeflow.core.readiness import incoming_routes
    from vibeflow.targets.python.runtime.block_observation import graph_trace_failures
    from vibeflow.targets.python.runtime.planning import ExecutionPlan, NodeFrame
    from vibeflow.targets.python.runtime.support.planned import resolve_stub_module_path, hash_file

    workflow = prepared.workflow
    trace_failures = graph_trace_failures(workflow)
    from vibeflow.targets.python.runtime.flow_plugins import bind_flow_runtime
    roots = tuple(dict.fromkeys(Path(root).resolve() for root in source_roots))
    namespaces = {} if namespaces is None else namespaces
    references = dict.fromkeys(
        reference for block in workflow.blocks for call in block.nodes
        for reference in (call.flow_runtime, call.composite_runtime) if reference is not None
    )
    references.update(dict.fromkeys(route.runtime for block in workflow.blocks for route in block.routes))
    runtimes = {reference: bind_flow_runtime(reference, roots=roots, namespaces=namespaces)
                for reference in references}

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
                global_config=global_template if is_stub or not call.is_nodeset or call.link_kind else None,
                max_concurrency=call.max_concurrency,
                incoming=tuple(incoming.get(call.id, ())), outgoing=tuple(outgoing.get(call.id, ())),
                flow_scope=runtimes.get(call.flow_runtime), is_nodeset=call.is_nodeset, link_kind=call.link_kind,
                status=call.status, effect_scope="unconstrained" if is_stub else call.effect_scope,
                nodeset_type_id=call.nodeset_type_id,
                composite_strategy=runtimes.get(call.composite_runtime),
                composite_options=call.composite_options.to_value(),
                execution_lock=call.execution_lock, subplan=subplan,
                workflow_operations=call.workflow_operations.to_value(), completion=call.completion,
                planned_stub_module=stub_module, planned_stub_path=stub_path, planned_stub_hash=stub_hash,
            )
        return ExecutionPlan(
            graph=graph, block=block, workflow_plan=workflow, frames=frames, block_trace_failure=trace_failures[block_id],
            edge_handlers={route.runtime: runtimes[route.runtime] for route in block.routes},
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
        if frame.link_kind or not (frame.is_nodeset or frame.is_planned_stub):
            node = registry.get(frame.definition_id)()
            if frame.link_kind:
                for name in ("link_inputs", "link_outputs"):
                    if not callable(getattr(node, name, None)):
                        raise PipelineRuntimeError(f"node '{frame.id}' must implement {name}")
            # A subclass must opt in again: it may override run_pure with blocking work.
            dispatch = vars(type(node)).get("__vibeflow_async_dispatch__", "thread")
            frame = replace(frame, node=node, accepts_context=len(signature(node.run_pure).parameters) == 3,
                            async_dispatch=dispatch)
        frames[frame.id] = frame
    return replace(plan, frames=frames)
