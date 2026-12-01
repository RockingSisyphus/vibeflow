from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from vibeflow.targets.javascript.build.driver_session import current_scope
from vibeflow.targets.javascript.frontend.errors import AotPlanError, ProjectBuildError
from vibeflow.targets.javascript.frontend.flow_runtime import resolve_flow_runtimes
from vibeflow.targets.javascript.frontend.plan_validation import JAVASCRIPT_FEATURES
from vibeflow.targets.javascript.build.project_paths import safe_project_path
from vibeflow.core.compiler import CompiledGraph, CoreCompilations
from vibeflow.core.config.binding import GraphConfigBindings
from vibeflow.core.models import CoreCompileRequest, ImplementationFacts, TargetFeatureSet
from vibeflow.core.descriptors import (
    DescriptorCatalogs,
    ImplementationDescriptor,
    NodeDescriptor,
)
from vibeflow.core.flow import (
    GraphConfig,
    STATUS_PLANNED,
)
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.block_compiler import SourceRef, compile_graph_plan
from vibeflow.targets.javascript.frontend.facts import (
    JavascriptImplementationFactsError, apply_call_effect_scopes, implementation_facts_from_catalog,
)


@dataclass(frozen=True)
class PreparedCallGraph:
    graph: GraphConfig
    compiled: CompiledGraph
    compiled_by_path: Mapping[tuple[str, ...], CompiledGraph]
    compiled_definitions: Mapping[str, CompiledGraph]
    configs: GraphConfigBindings
    implementation_facts: ImplementationFacts
    node_calls: Mapping[tuple[str, ...], NodeDescriptor]
    schemas: Mapping[str, Mapping[str, object]]

    @property
    def used_nodes(self):
        return {descriptor.id: descriptor for descriptor in self.node_calls.values()}

    def prepare_plan(self, *, package_root, node_command, workflow_id=None, source_by_definition=None):
        """Return the plan and runtime bindings for the caller's check scope."""
        plan = compile_graph_plan(
            self.graph, self.compiled, workflow_id=workflow_id, source_by_definition=source_by_definition,
            compiled_by_path=self.compiled_by_path, call_configs=self.configs.calls,
            implementation_facts=self.implementation_facts,
        )
        if plan.entry_mode == "sync":
            from vibeflow.core.workflows.coordination import synchronous_violation
            for block in plan.blocks:
                for call in block.nodes:
                    path = (*block.path, call.id)
                    problem = synchronous_violation(call.completion) if path in self.node_calls else None
                    if problem:
                        raise ProjectBuildError("VF_ENTRY_MODE_SUSPEND_IN_SYNC",
                            f"sync workflow contains {problem} at '{'.'.join(path)}'", path)
        try:
            runtime_sources = resolve_flow_runtimes(
                plan, project_root=self.graph.project_root, package_file=current_scope().package_file,
            )
        except AotPlanError as error:
            raise ProjectBuildError(error.code, str(error)) from error
        if runtime_sources:
            from vibeflow.targets.javascript.build.toolchain import AotToolchainError, run_audit_driver

            scopes = {call.flow_runtime for block in plan.blocks for call in block.nodes if call.flow_runtime is not None}
            try:
                run_audit_driver({
                    "typecheckFiles": list(dict.fromkeys(path for path, _ in runtime_sources.values())),
                    "flowRuntimeExports": [
                        {"module": module, "export": exported, "scope": source in scopes}
                        for source, (module, exported) in runtime_sources.items()
                    ],
                    "flowRuntimeAsyncCleanup": plan.entry_mode == "async",
                }, package_root=package_root, node_command=node_command)
            except AotToolchainError as error:
                raise ProjectBuildError(error.code, str(error), diagnostics=error.diagnostics) from error
        return plan, runtime_sources


def prepare_call_graph(
    graph: GraphConfig,
    catalogs: DescriptorCatalogs,
    *,
    effect_policies,
    call_effect_scopes,
    global_config,
    target: str | None = None,
    node_config_overrides=None,
    observe_root=None,
) -> PreparedCallGraph:
    """Prepare effective call graphs and definition graphs using one compilation scope."""
    from vibeflow.targets.javascript.build.project_resources import schemas_for_types

    try:
        facts = implementation_facts_from_catalog(catalogs.nodes, target=target, effect_policies=effect_policies)
    except JavascriptImplementationFactsError as error:
        raise ProjectBuildError(error.code, error.message) from error
    features = TargetFeatureSet(target=target or "javascript", features=JAVASCRIPT_FEATURES)
    compilations = CoreCompilations()

    def compile_graph(current, owner, *, declaration_only=False, checked_execution=None):
        return compilations.compile(CoreCompileRequest(
            graph=current, owner=owner, implementation_facts=facts, target_features=features,
            known_nodeset_types=frozenset(current.nodeset_types),
            declaration_only=declaration_only,
            checked_execution=checked_execution,
        ))

    def compile_root():
        result = compile_graph(graph, "pipeline")
        effective = result.workflow.graph
        return effective, apply_call_effect_scopes(result.compiled_graph, effective, call_effect_scopes)

    graph, compiled = observe_root(graph, compile_root) if observe_root is not None else compile_root()
    configs = bind_javascript_calls(
        graph, catalogs.nodes, global_config=global_config, overrides=node_config_overrides,
    )
    subjects = {subject.call_path: subject for subject in configs.subjects if not subject.planned}
    by_path = {}
    node_calls = {}
    types = set()
    for path, subject in subjects.items():
        if path:
            execution = compiled.execution_domains.for_block(path)
            definition = compile_graph(subject.graph, subject.owner, checked_execution=execution)
            current = definition.compiled_graph
            by_path[path] = apply_call_effect_scopes(current, definition.workflow.graph, call_effect_scopes, path)
        _collect_calls(subject, subjects=subjects, catalogs=catalogs, target=target, calls=node_calls, types=types)
    definitions = {key: compile_graph(item.graph, f"nodeset:{key}", declaration_only=True).compiled_graph
                   for key, item in sorted(graph.nodeset_types.items())}
    return PreparedCallGraph(graph, compiled, by_path, definitions, configs, facts,
                             node_calls, schemas_for_types(types, catalogs=catalogs))


def _collect_calls(subject, *, subjects, catalogs, target, calls, types):
    graph = subject.graph
    types.update(item.type for item in (*graph.inputs, *graph.outputs))
    for entry in graph.entries.values():
        types.update(item.type for item in (*(entry.inputs or ()), *(entry.outputs or ())))
    for node in graph.nodes:
        path = (*subject.call_path, node.id)
        descriptor = catalogs.nodes.get(node.definition_id)
        types.update(item.type for item in (*node.requires, *node.provides))
        if node.status == STATUS_PLANNED:
            if target is not None:
                raise ProjectBuildError("VF_AOT_PLANNED_NODE", "planned nodes cannot target JavaScript", path)
            continue
        from vibeflow.core.nodeset_dependencies import nodeset_call_target
        key = nodeset_call_target(node)
        nodeset = subject.available_nodeset_types.get(key)
        if nodeset is not None:
            behavior = effective_planned_behavior(node, nodeset)
            if nodeset.status == STATUS_PLANNED or behavior.kind != "blocking":
                if target is not None:
                    raise ProjectBuildError("VF_AOT_PLANNED_NODE",
                        f"nodeset '{key}' uses unsupported planned behavior '{behavior.kind}'", path)
            elif path not in subjects:
                chain = [subjects[path[:depth]].definition.type_key for depth in range(1, len(path))]
                raise ProjectBuildError("VF_AOT_NODESET_RECURSION",
                    "recursive nodeset calls cannot target AOT: " + " -> ".join((*chain, key)), path)
            if descriptor is None or descriptor.flow_kind.compiler.bind_composite is None:
                continue
        if descriptor is None:
            raise ProjectBuildError("VF_AOT_NODE_UNKNOWN", f"node type '{node.definition_id}' has no descriptor", path)
        for base_lib_id in descriptor.base_libs:
            if catalogs.base_libs.get(base_lib_id) is None:
                raise ProjectBuildError("VF_AOT_BASE_LIB_UNKNOWN", f"unknown required base_lib '{base_lib_id}'", path)
        calls[path] = descriptor


def bind_platform_calls(prepared: PreparedCallGraph, *, target, project_root, source_roots):
    """Bind each used Node declaration to one implementation for this AOT artifact."""
    sources, implementations = {}, {}
    for path, descriptor in prepared.node_calls.items():
        if descriptor.id in implementations:
            continue
        subject = f"node '{descriptor.id}'"
        implementation = select_implementation(descriptor.implementations, target=target, subject=subject, path=path)
        source, binding = implementation_source(implementation, project_root=project_root, source_roots=source_roots,
                                                subject=subject, path=path)
        sources[descriptor.id] = source
        implementations[descriptor.id] = {
            **binding,
            "params_schema": dict(descriptor.contract.params_schema),
            "params_defaults": dict(descriptor.contract.params_defaults),
        }
    return sources, implementations


def bind_javascript_calls(graph, catalog, *, global_config=None, overrides=None):
    from vibeflow.core.config.binding import bind_graph_config
    from vibeflow.core.config.scope import ConfigBindingError, normalize_node_config_overrides

    try:
        bound = bind_graph_config(graph, catalog.get, global_config=global_config,
            node_config_overrides=normalize_node_config_overrides(overrides or {}), include_drafts=True)
    except ConfigBindingError as error:
        raise ProjectBuildError("VF_AOT_PARAMS", str(error)) from error
    if bound.findings:
        first = bound.findings[0]
        code = first.code if first.code == "NODE.WORKFLOW.OPERATION_CONFIG" else "VF_AOT_PARAMS"
        raise ProjectBuildError(code, first.message,
            tuple(first.details["call_path"]), diagnostics=tuple(item.to_dict() for item in bound.findings))
    return bound


def select_implementation(
    implementations: tuple[ImplementationDescriptor, ...],
    *,
    target: str,
    subject: str,
    path: tuple[str, ...] = (),
) -> ImplementationDescriptor:
    selected = [
        item
        for item in implementations
        if target in item.targets
        and item.language in {"javascript", "typescript"}
    ]
    if not selected:
        available = sorted(
            {
                target_name
                for item in implementations
                for target_name in item.targets
            }
        )
        raise ProjectBuildError(
            "VF_AOT_TARGET_IMPLEMENTATION_MISSING",
            (
                f"{subject} has no JS/TS implementation for "
                f"target '{target}'; available targets: {available}"
            ),
            path,
        )
    if len(selected) > 1:
        raise ProjectBuildError(
            "VF_AOT_CONTRACT_INVALID",
            (
                f"{subject} declares more than one JS/TS implementation for "
                f"target '{target}'"
            ),
            path,
        )
    return selected[0]


def implementation_source(
    implementation: ImplementationDescriptor,
    *,
    project_root: Path,
    subject: str,
    path: tuple[str, ...] = (),
    source_roots: tuple[str, ...] = (),
) -> tuple[SourceRef, dict[str, str]]:
    source = implementation.source
    if source.kind != "file":
        raise ProjectBuildError(
            "VF_AOT_IMPLEMENTATION_SOURCE",
            (
                f"{subject} uses source kind '{source.kind}', but the first "
                "JS/TS AOT release only accepts audited project files"
            ),
            path,
        )
    resolved = safe_project_path(
        project_root,
        source.ref,
        subject=f"{subject} source",
        require_file=True,
        allowed_roots=source_roots,
    )
    module = str(resolved)
    export = source.export or "run"
    return (
        SourceRef(kind=source.kind, ref=module, export=export),
        {
            "module": module,
            "export": export,
            "language": implementation.language,
            "completion": implementation.completion,
        },
    )




__all__ = [
    "implementation_source",
    "prepare_call_graph",
    "bind_platform_calls",
    "select_implementation",
]
