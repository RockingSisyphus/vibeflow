"""Build facts, then execute explicitly selected workflow and Node rules."""
from __future__ import annotations
from dataclasses import dataclass, field, replace
from vibeflow.core.findings import HealthFinding
from vibeflow.core.workflows.entries import project_execution_entry
from vibeflow.targets.python.quality.rule_adapter import execute_python_node_rules
from vibeflow.targets.python.quality.workflow.rule_phase import execute_workflow_rules
from vibeflow.core.rules.planning import graph_rule_subjects
from vibeflow.targets.python.quality.workflow.report import _build_health_report

@dataclass
class _HealthValidationState:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    node_metrics: dict = field(default_factory=dict)
    node_effect_scopes: dict = field(default_factory=dict)
    call_definitions: dict = field(default_factory=dict)
    node_similarities: dict = field(default_factory=dict)
    nodeset_findings: dict = field(default_factory=dict)
    fingerprints: dict = field(default_factory=dict)
    rule_executions: list = field(default_factory=list)
    call_effect_policies: list = field(default_factory=list)
    rule_selections: list = field(default_factory=list)


def validate_graph_health(graph, *, registry=None, plugin_registry=None,
    global_config=None, purity_policy=None,
    source_context=None, rule_phase="static", quality_policy=None, compilation=None):
    """Validate the checked entry, or the full graph for review and build.

    A source context factory receives the same graph as the Rules. Callers
    supplying a prepared source context own its scope.
    """
    from vibeflow.targets.python.project.compiler import GraphCompiler, GraphCompileError
    from vibeflow.core.compiler import CoreCompilations
    from vibeflow.targets.python.project.check_session import CheckedPythonScope, current_python_check
    from vibeflow.targets.python.runtime.helpers import planned_items
    session = current_python_check(registry) if registry is not None else None
    compilations = session.core_compilations if session is not None else CoreCompilations()
    if compilation is None and session is not None:
        compilation = session.compiler_stage(graph)
    if session is not None:
        session.compilation = session.compilation_input = None
    entry = compilation.compiled_graph.execution_entry if compilation is not None and rule_phase == "run" else None
    scope_graph = project_execution_entry(compilation, entry).workflow.graph if entry is not None else graph
    if callable(source_context):
        source_context = source_context(scope_graph)
    state = _HealthValidationState()
    _append_findings(state, getattr(plugin_registry, "review_findings", ()))
    if registry is not None:
        registry.configure_rule_defaults(purity_policy=purity_policy,quality_policy=quality_policy)
    execute_workflow_rules(scope_graph, state, registry=registry, source_context=source_context, phase="import",
        purity_policy=purity_policy, quality_policy=quality_policy, global_config=global_config)
    if state.errors:
        return _build_health_report(scope_graph, None, plugin_registry, state, rule_phase="import")
    source_report = None
    if registry is not None and source_context is not None:
        if rule_phase != "import":
            import_report = execute_python_node_rules(registry, source_context, phase="import", purity_policy=purity_policy, quality_policy=quality_policy)
            _append_findings(state, import_report.findings)
            state.rule_executions.extend(import_report.executions)
            if state.errors:
                return _build_health_report(scope_graph, None, plugin_registry, state, rule_phase="import")
        source_report = execute_python_node_rules(registry, source_context, phase=rule_phase, purity_policy=purity_policy, quality_policy=quality_policy)
        _append_findings(state, source_report.findings)
        state.rule_executions.extend(source_report.executions)
        state.rule_selections.extend(source_report.selections)
        state.call_effect_policies.extend({"owner":owner,"node":call,"policies":policies,
            "effect_scope":source_report.call_effect_scopes.get((owner,call),"unconstrained")}
            for (owner,call),policies in source_report.call_effect_policies.items())
    if rule_phase == "import":
        return _build_health_report(scope_graph, None, plugin_registry, state, rule_phase="import")
    try:
        compiler = GraphCompiler()
        if compilation is None:
            compilation = compiler.compile_with_findings(graph, registry=registry, plugin_registry=plugin_registry,
                compilations=compilations)
        elif registry is not None:
            compilation = compiler._refresh_rule_facts(compilation, registry=registry)
    except GraphCompileError as exc:
        _append_findings(state, (HealthFinding(code=exc.rule_id, severity="error",
            object_type="pipeline", object_id="pipeline", failure_layer="topology", message=str(exc), details=dict(exc.details or {})),))
        return _build_health_report(scope_graph, None, plugin_registry, state)
    if session is not None:
        session.compilation_input = graph
        session.compilation = compilation
    full_graph = compilation.workflow.graph
    if entry is not None:
        # Incorporate the Rule effects added to the checked topology while
        # retaining the exact graph that supplied the Rule subjects and sources.
        checked_entry = compilation.compiled_graph.entries[entry]
        compilation = replace(compilation, workflow=replace(compilation.workflow, graph=scope_graph),
            compiled_graph=checked_entry.topology, findings=checked_entry.findings)
    graph, compiled = compilation.workflow.graph, compilation.compiled_graph
    _append_findings(state, compilation.findings)
    from vibeflow.targets.python.runtime.flow_plugins import check_flow_sources
    flow_sources, flow_findings = check_flow_sources(compiled.execution_domains,
        source_roots=getattr(registry, "source_roots", ()) or (graph.project_root,))
    _append_findings(state, flow_findings)
    planned = planned_items(graph)
    if registry is not None and source_context is not None:
        for call in source_context.calls:
            key = (call.owner,call.node_id)
            state.call_definitions[call.node_id] = call.definition_id
            state.node_effect_scopes[call.node_id] = source_report.call_effect_scopes.get(key,
                source_report.effect_scopes.get(call.definition_id,"unconstrained"))
            if key in source_report.call_node_metrics:
                state.node_metrics[call.node_id] = dict(source_report.call_node_metrics[key])
    config = None
    if registry is not None:
        from vibeflow.core.config.binding import bind_graph_config
        available = set(registry.available())
        config = bind_graph_config(graph, lambda key: registry.descriptor(key) if key in available else None,
            global_config=global_config, path_graph=full_graph, include_drafts=not graph.selected_entry)
        _append_findings(state, config.findings)
        if session is not None:
            session.remember_call_config(full_graph, graph.selected_entry, global_config,
                                         CheckedPythonScope(compilation, config, flow_sources))
    execute_workflow_rules(graph, state, registry=registry, source_context=source_context, phase=rule_phase,
        purity_policy=purity_policy, quality_policy=quality_policy,
        global_config=global_config, compiled=compiled, source_report=source_report, bindings=config,
        implementation_facts=compilation.workflow.implementation_facts, compilations=compilations)
    if registry is not None:
        from vibeflow.targets.python.runtime.contracts import graph_sync_findings
        _append_findings(state, graph_sync_findings(graph, registry, source_context=source_context))
    return _build_health_report(graph, compiled, plugin_registry, state, planned=planned)


def workflow_graphs(graph):
    """The current workflow and actual Nodeset/Loop invocation closure."""
    return tuple((item.owner, item.graph) for item in graph_rule_subjects(graph))


def _append_findings(state, findings):
    for finding in findings:
        finding = HealthFinding.from_finding(
            finding,
            rule_source=f"rule:{finding.definition_id}" if finding.definition_id else "kernel.default_policy",
            failure_layer="implementation",
        )
        (state.warnings if finding.severity in {"warning", "info"} else state.errors).append(finding)
        if finding.object_type == "nodeset":
            state.nodeset_findings.setdefault(finding.object_id, []).append(finding.to_dict())

__all__ = ["validate_graph_health", "workflow_graphs"]
