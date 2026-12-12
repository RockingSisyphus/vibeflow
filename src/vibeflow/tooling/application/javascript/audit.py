"""Target-neutral JavaScript workflow validation and architecture snapshots."""

from __future__ import annotations

from vibeflow.targets.javascript.build.driver_session import check_scope

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from vibeflow.block_compiler import WorkflowPlan
from vibeflow.core import (
    CompiledGraph,
    ImplementationFacts,
)
from vibeflow.core.contracts import providers_to_dicts, requirements_to_dicts
from vibeflow.core.descriptors import (
    DescriptorCatalogs, PluginReviewRecord, PluginSelectionError, resolve_plugin_selections,
)
from vibeflow.core.flow_kinds import flow_kind_id
from vibeflow.core.flow import GraphConfig
from vibeflow.tooling.architecture.graph_facts import execution_lock_label
from vibeflow.targets.shared.quality_support import QualityPolicy
from vibeflow.targets.javascript.build.quality_source import javascript_quality_policy
from vibeflow.targets.javascript.build.project_resources import driver_import_policy
from vibeflow.targets.javascript.build.project_graph import prepare_call_graph
from vibeflow.targets.javascript.build.toolchain import (
    AotToolchainError,
    AuditToolchainInfo,
    run_audit_driver,
)
from vibeflow.targets.javascript.quality.rules import JavascriptRuleReport
from vibeflow.targets.javascript.frontend.errors import ProjectBuildError
from vibeflow.targets.javascript.frontend.flow_runtime import runtime_audit_fields
from vibeflow.tooling.project.config_loader import ConfigDocument
from vibeflow.targets.javascript.frontend.plugin_descriptors import (
    JavascriptPluginError, javascript_plugin_completion,
)
from vibeflow.tooling.project.workspace_model import WorkspaceConfig, WorkspaceRoot
from vibeflow.tooling.application.javascript.presentation.architecture import build_architecture_facts
from .source_checks import check_source_rules, check_workflow_rules, prepare_source_project


@dataclass(frozen=True)
class JavascriptAuditRequest:
    workspace: str | Path | WorkspaceConfig
    config: str | Path
    node_command: str = "node"
    audit_sources: bool = True
    quality_policy: QualityPolicy | None = None
    catalogs: DescriptorCatalogs | None = None
    preparation: object | None = None
    governance: object | None = None


@dataclass(frozen=True)
class JavascriptAuditResult:
    workspace: WorkspaceConfig
    root: WorkspaceRoot
    document: ConfigDocument
    graph: GraphConfig
    compiled: CompiledGraph
    compiled_by_path: Mapping[tuple[str, ...], CompiledGraph]
    compiled_nodeset_types: Mapping[str, CompiledGraph]
    catalogs: DescriptorCatalogs
    implementation_facts: ImplementationFacts
    plan: WorkflowPlan
    architecture: Mapping[str, object]
    import_policy: Mapping[str, Any]
    source_files: tuple[str, ...]
    warnings: tuple[Mapping[str, object], ...] = ()
    plugin_records: tuple[Mapping[str, object], ...] = ()

    toolchain: AuditToolchainInfo | None = None
    rule_report: JavascriptRuleReport | None = None
    rule_facts: Mapping[str, Any] | None = None

    @property
    def config_path(self) -> Path:
        return self.document.path


@check_scope
def audit_javascript_project(
    request: JavascriptAuditRequest,
) -> JavascriptAuditResult:
    """Validate one JS root without choosing browser or Node semantics."""

    project = prepare_source_project(request.workspace, request.config,
        node_command=request.node_command, target_code="CLI.PROJECT_TARGET.MISMATCH",
        preparation=request.preparation, governance=request.governance, catalogs=request.catalogs)
    workspace, root, catalogs = project.workspace, project.root, project.catalogs
    prepared = project.resources
    document, graph = prepared.document, prepared.graph
    plugin_records, plugin_ids = _plugin_records(project, entry_mode=graph.entry_mode)
    quality_policy = request.quality_policy or javascript_quality_policy()
    rule_report = check_source_rules(project, graph, plugin_ids=plugin_ids,
        quality_policy=quality_policy, evaluate_sources=request.audit_sources)
    global_config = prepared.global_config
    calls = prepare_call_graph(
        graph, catalogs, global_config=global_config,
        effect_policies=rule_report.policies, call_effect_scopes=rule_report.call_effect_scopes,
    )
    graph, compiled = calls.graph, calls.compiled
    used_node_ids = frozenset(calls.used_nodes)
    if catalogs is prepared.catalogs:
        project.preparation.remember_call_config(document.path, calls.configs)
    import_policy, source_files = project.imports(node_ids=used_node_ids, plugin_ids=plugin_ids,
        allowed_external=set(project.options["external_packages"]))
    rule_report = check_workflow_rules(project, graph, rule_report,
        compiled_by_path={(): compiled, **calls.compiled_by_path}, compiled_nodeset_types=calls.compiled_definitions, bindings=calls.configs,
        quality_policy=quality_policy, evaluate_sources=request.audit_sources)
    plan, runtime_sources = calls.prepare_plan()

    toolchain: AuditToolchainInfo | None = None
    audited_sources = source_files if request.audit_sources else ()
    typecheck_files = list(dict.fromkeys((*audited_sources, *(module for module, _ in runtime_sources.values()))))
    if typecheck_files:
        try:
            audited = run_audit_driver(
                {
                    "typecheckFiles": typecheck_files,
                    "importPolicy": driver_import_policy(import_policy) if audited_sources else {},
                    **runtime_audit_fields(plan, runtime_sources),
                },
                package_root=project.package_root,
                node_command=request.node_command,
            )
            if audited_sources:
                toolchain = audited.toolchain
        except AotToolchainError as exc:
            raise ProjectBuildError(
                exc.code,
                str(exc),
                diagnostics=exc.diagnostics,
            ) from exc
    architecture = build_architecture_facts(
        graph,
        compiled=compiled,
        compiled_nodeset_types=calls.compiled_definitions,
        catalogs=catalogs,
        used_node_ids=used_node_ids,
        workspace=workspace,
        project_root=root.path, resource_use=prepared.resource_use, roots={item.id:item.path for item in workspace.roots},
        rule_report=rule_report,
        global_config=global_config,
        operations=calls.configs.operations,
    )
    return JavascriptAuditResult(
        workspace=workspace,
        root=root,
        document=document,
        graph=graph,
        compiled=compiled,
        compiled_by_path=calls.compiled_by_path,
        compiled_nodeset_types=calls.compiled_definitions,
        catalogs=catalogs,
        implementation_facts=calls.implementation_facts,
        plan=plan,
        architecture=architecture,
        import_policy=import_policy,
        source_files=source_files,
        warnings=tuple(item.to_dict() for item in rule_report.findings if item.severity == "warning"),
        plugin_records=plugin_records,

        toolchain=toolchain,
        rule_report=rule_report, rule_facts=rule_report.facts,
    )


def inspect_payload(result: JavascriptAuditResult) -> dict[str, object]:
    graph = result.graph
    compiled = result.compiled
    facts = {item["id"]: item for item in result.architecture["workflow"]["nodes"]}
    return {
        "status": "PASS",
        "project_target": "javascript",
        "config": str(result.config_path),
        "workflow": {
            "entry_mode": graph.entry_mode,
            "inputs": providers_to_dicts(graph.inputs),
            "outputs": requirements_to_dicts(graph.outputs),
            "nodes": [
                {
                    "id": node.id,
                    "definition_id": node.definition_id,
                    "status": node.status,
                    "flow_kind": flow_kind_id(compiled.flow_kinds.get(node.id)),
                    "effect_scope": facts[node.id]["effect_scope"],

                    "effective_execution_lock": (
                        execution_lock_label(facts[node.id]["effective_execution_lock"]) or None
                    ),
                    "requires": requirements_to_dicts(node.requires),
                    "provides": providers_to_dicts(node.provides),
                }
                for node in graph.nodes
            ],
            "edges": [edge.to_dict() for edge in compiled.edges],
        },
        "architecture": dict(result.architecture),
    }


def _plugin_records(project, *, entry_mode):
    catalog = project.catalogs.plugins
    try:
        resolution = resolve_plugin_selections(project.plugin_selections(), catalog=catalog, target=None)
        for item in resolution.active:
            javascript_plugin_completion(item.descriptor, entry_mode=entry_mode)
    except PluginSelectionError as error:
        raise ProjectBuildError("VF_AOT_CONTRACT_INVALID", str(error)) from error
    except JavascriptPluginError as error:
        raise ProjectBuildError(error.code, error.message) from error
    records = tuple(PluginReviewRecord.from_resolved(item).to_dict() for item in resolution.declared)
    return records, tuple(item.id for item in resolution.active)


__all__ = [
    "JavascriptAuditRequest",
    "JavascriptAuditResult",
    "audit_javascript_project",
    "inspect_payload",
]
