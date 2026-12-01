from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from vibeflow.tooling.application.python.reports import (
    _workspace_error_report,
    _workspace_info,
    annotate_health_report,
    config_load_error_report,
    dedupe_findings,
    fail_report,
    graph_config_error_report,
)
from vibeflow.core.findings import HealthFinding, HealthReport
from vibeflow.core.flow import GraphConfigError
from vibeflow.tooling.application.python.project.prepared_graph import PreparedWorkspaceGraph
from vibeflow.targets.python.project.compiler import GraphCompileError, GraphCompiler
from vibeflow.targets.python.quality.workflow.validation import validate_graph_health
from vibeflow.targets.python.project.policy import default_effective_policy
from vibeflow.targets.python.runtime.options import RuntimeOptions
from vibeflow.targets.python.sdk.loading import source_paths
from vibeflow.tooling.project.graph_config import parse_graph_config
from vibeflow.tooling.application.python.project.declarations import collect_workflow_source_context
from vibeflow.tooling.project.config_loader import (
    ConfigLoadError,
    load_workspace_config_document,
)
from vibeflow.tooling.project.config_schema import (
    ConfigSchemaError,
)
from vibeflow.tooling.project.resources import ResourcePreparationError
from vibeflow.tooling.application.python.project.resource_bindings import PythonResources

from vibeflow.tooling.application.python.presentation.architecture_validation import (
    _validate_registered_architecture_document,
)
from vibeflow.tooling.application.python.project.core import (
    annotate_findings,
    build_workspace_environment,
    build_workspace_node_registry,
    load_workspace_config,
    load_workspace_resources,
    workspace_finding,
)
from vibeflow.tooling.application.python.project.project_options import (
    _workspace_runtime_options,
)
from vibeflow.tooling.application.python.project.types import WorkspaceEnvironment
from vibeflow.tooling.project.architecture_types import ArchitectureDocumentSpec, WorkspaceConfigError
from vibeflow.tooling.project.workspace_model import (
    PROJECT_CONFIG_NAME,
    WORKSPACE_CONFIG_NAME,
    WORKSPACE_FORBIDDEN_CONFIG_FIELDS,
    WorkspaceConfig,
    WorkspaceRoot,
)
from vibeflow.targets.python.project.check_session import current_python_check, python_check_scope as _python_check_scope


def validate_workspace_config_path(path: Path, *, workspace: WorkspaceConfig, environment=None) -> HealthReport:
    env = environment if environment is not None else _environment_or_report(workspace, path)
    if isinstance(env, HealthReport):
        return env
    with _python_check_scope(env.registry):
        prepared = _prepare_workspace_graph(path, workspace=workspace, env=env)
        if isinstance(prepared, HealthReport):
            return prepared
        effective_runtime_options = _workspace_runtime_options(path, workspace=workspace)
        return _validate_prepared_workspace_graph(
            prepared,
            env=env,
            workspace=workspace,
            runtime_options=effective_runtime_options,
        )


def load_workspace_graph_for_export(
    path: Path,
    *,
    workspace: WorkspaceConfig,
    validate_health: bool = False,
    _include_presentation: bool = False,
    preparation=None, governance=None,
) -> tuple[object, object, object, PythonResources, HealthReport | None]:
    result = _load_workspace_graph_for_presentation(path, workspace=workspace, validate_health=validate_health, preparation=preparation, governance=governance)
    return result if _include_presentation else result[:5]


def _load_workspace_graph_for_presentation(path, *, workspace, validate_health, preparation=None, governance=None):
    env = _environment_or_report(workspace, path, preparation=preparation, governance=governance)
    if isinstance(env, HealthReport):
        return None, None, None, PythonResources(), env, env, None
    with _python_check_scope(env.registry):
        prepared = _prepare_workspace_graph(path, workspace=workspace, env=env)
        if isinstance(prepared, HealthReport):
            return None, None, None, PythonResources(), prepared, prepared, None
        graph, compiled, resources = prepared.graph, prepared.compiled, prepared.resources
        health = _validate_prepared_workspace_graph(prepared, env=env, workspace=workspace,
            runtime_options=_workspace_runtime_options(path, workspace=workspace), check_architecture_document=False)
        if validate_health and health.status in {"FAIL", "ERROR"}:
            return None, None, None, PythonResources(), health, health, None
        presentation = None
        if health.status not in {"FAIL", "ERROR"}:
            presentation = prepared.presentation_for(env.registry, workspace=workspace)
            graph, compiled = presentation.graph, presentation.compiled
        return graph, compiled, env.registry, resources, None, health, presentation


def _validate_prepared_workspace_graph(
    prepared,
    *,
    env: WorkspaceEnvironment,
    workspace: WorkspaceConfig,
    runtime_options: RuntimeOptions,
    check_architecture_document: bool = True,
    delegate_cli: bool = False,
    entry: str | None = None,
    rule_phase: str = "static",
) -> HealthReport:
    document, graph, compiled = prepared.document, prepared.graph, prepared.compiled
    resources, plugin_registry = prepared.resources, prepared.plugin_registry
    effective_policy, warnings = prepared.effective_policy, prepared.warnings
    purity_policy = effective_policy.to_purity_policy()
    health = validate_graph_health(
        graph,
        registry=env.registry,
        plugin_registry=plugin_registry,
        global_config=resources.global_config,
        purity_policy=purity_policy,
        source_context=collect_workflow_source_context(env.registry, graph),
        rule_phase=rule_phase,
        compilation=prepared.compilation,
        **({"entry": entry} if entry is not None and rule_phase == "run" else {}),
    )
    session = current_python_check(env.registry)
    compilation = session.checked_compilation(graph) if session is not None else None
    if entry is None and compilation is not None and env.preparation is not None:
        checked = session.checked_call_config(compilation.workflow.graph, "", resources.global_config)
        if checked is not None:
            env.preparation.remember_call_config(document.path, checked.config)
    if health.status not in {"FAIL", "ERROR"}:
        if compilation is None:
            compiler = GraphCompiler()
            facts = compiler.prepare_implementation_facts(graph, registry=env.registry)
            compilation = compiler.compile_with_findings(graph, implementation_facts=facts)
        graph, compiled = compilation.workflow.graph, compilation.compiled_graph
        prepared.graph, prepared.compilation = graph, compilation
    info = dict(health.info)
    info["nodeset_imports"] = [dict(item) for item in document.nodeset_imports]
    info["resources"] = resources.to_dict()
    info["effective_resources"] = resources.to_dict()
    info["available_resources"] = env.available_resources.to_dict()
    info["production_ready"] = (
        bool(info.get("production_ready", True))
        and not resources.has_planned
    )
    info["workspace"] = _workspace_info(workspace)
    report = replace(
        health,
        status="CONCERNS" if health.status == "PASS" and warnings else health.status,
        warnings=(*warnings, *health.warnings),
        info=info,
        effective_policy=effective_policy.to_dict(),
    )
    report = annotate_health_report(report, graph, workspace=workspace)
    env.registry.review_findings = (*report.errors, *report.warnings)
    if delegate_cli:
        from vibeflow.tooling.application.python.delegate_contract import (
            validate_delegate_cli_graph_contract,
        )

        from vibeflow.core.workflows.entries import project_entry
        selected, _ = project_entry(graph, compiled, entry)
        report = validate_delegate_cli_graph_contract(selected, report)
    prepared.health = report
    prepared.presentation = None
    if report.status in {"FAIL", "ERROR"} or not check_architecture_document:
        return report
    prepared.health = _validate_registered_architecture_document(
        report,
        document_path=document.path,
        workspace=workspace,
        prepare_presentation=lambda: prepared.presentation_for(env.registry, workspace=workspace),
    )
    return prepared.health


def _prepare_workspace_graph(path: Path, *, workspace: WorkspaceConfig, env: WorkspaceEnvironment,
                             for_execution=False, entry: str | None = None):
    config_path = path.resolve()
    root = workspace.root_for_path(config_path)
    if root is None:
        return _workspace_error_report("WORKSPACE.CONFIG.OUTSIDE_ROOT", f"config is not under any workspace root: {config_path}", config_path, env.effective_policy)
    if root.project_target != "python":
        return _workspace_error_report(
            "CLI.PROJECT_TARGET.MISMATCH",
            (
                "Python Application requires project_target='python'; "
                f"root {root.id!r} declares {root.project_target!r}"
            ),
            config_path,
            env.effective_policy,
        )
    try:
        prepared_resources = env.registry.prepared_resources
        document = prepared_resources.document
    except ConfigLoadError as exc:
        return config_load_error_report(exc, object_type="config", object_id=str(config_path))
    forbidden = _forbidden_config_findings(document.data, root=root, source_path=config_path) if workspace.path.name == WORKSPACE_CONFIG_NAME else ()
    preflight_findings = [*prepared_resources.schema_findings, *forbidden,
                          *annotate_findings(env.findings, root=root, source_path=config_path)]
    source_policy = env.effective_policy
    env.registry.configure_rule_defaults(purity_policy=source_policy.to_purity_policy())
    from vibeflow.tooling.application.python.project.lifecycle import lifecycle_registry
    from vibeflow.targets.python.project.resource_rules import review_python_resource
    descriptor_catalogs = env.registry.rule_catalogs[0]
    # Libraries are reviewed when reached by the Node source closure. Lifecycle
    # factories are the resources about to bind at this stage.
    for resource in descriptor_catalogs.plugins:
        owner = env.registry.resource_roots.get(("plugins" if resource.to_dict()["kind"] == "plugin" else "base_libs", resource.id))
        if owner is not None:
            for phase in ("import", "static"):
                preflight_findings.extend(review_python_resource(resource, base_path=owner.path, registry=env.registry, phase=phase))
    from vibeflow.core.descriptors.source_bundle import declaration_descriptor
    for record in descriptor_catalogs.plugin_records:
        if record.get("loaded") and record.get("declaration"):
            resource = declaration_descriptor(record["declaration"])
            from vibeflow.tooling.project.resources.ownership import ResourceScope
            owner = (ResourceScope("project", workspace.root, "python", {}) if record.get("scope") == "project"
                     else workspace.root_by_id(record["root"]))
            for phase in ("import", "static"):
                preflight_findings.extend(review_python_resource(resource, base_path=owner.path, registry=env.registry, phase=phase))
    if any(item.severity == "error" for item in preflight_findings):
        return HealthReport(status="FAIL", errors=tuple(item for item in preflight_findings if item.severity == "error"),
                            warnings=tuple(item for item in preflight_findings if item.severity != "error"),
                            effective_policy=env.effective_policy.to_dict())
    try:
        plugin_registry = lifecycle_registry(env.registry, workflow_id=str(config_path), config_path=config_path,
                                             plugin_types=("compiler",))
    except Exception as exc:
        return _workspace_error_report("PLUGIN.FACTORY.LOAD", str(exc), config_path, env.effective_policy)
    from vibeflow.targets.python.project.plugins import plugin_lifetime
    with source_paths(env.registry.source_roots), plugin_lifetime(plugin_registry, plugin_type="compiler"):
        resources = env.resources
        resources = replace(
            resources,
            base_libs=_with_effective_resource_source(resources.base_libs, root=root, source_path=config_path),
            plugins=_with_effective_resource_source(resources.plugins, root=root, source_path=config_path),

        )
        effective_policy = env.effective_policy
        env.registry.configure_rule_defaults(purity_policy=effective_policy.to_purity_policy())
        warnings = tuple(finding for finding in dedupe_findings(preflight_findings) if finding.severity == "warning")
        try:
            graph = prepared_resources.graph
            from vibeflow.core.workflows.entries import choose_entry
            selection = choose_entry(graph.entries, graph.default_entry, entry) if for_execution else None
            compilation = GraphCompiler().compile_with_findings(
                graph,
                registry=env.registry,
                plugin_registry=plugin_registry,
                execution_entry=selection,
            )
            graph = compilation.workflow.graph
            compiled = compilation.compiled_graph
            if env.preparation is not None:
                review = env.preparation.review_graph(config_path, graph)
                errors = tuple(item for item in review.findings if item.severity == "error")
                if errors:
                    return HealthReport(status="FAIL", errors=errors, warnings=warnings,
                                        effective_policy=effective_policy.to_dict())
                from vibeflow.tooling.application.python.project.resource_bindings import bind_python_resources
                resources = bind_python_resources(env.registry, env.preparation.resource_use(config_path))
        except GraphConfigError as exc:
            return graph_config_error_report(exc, path=config_path, effective_policy=effective_policy.to_dict())
        except GraphCompileError as exc:
            return fail_report(exc.rule_id, str(exc), "pipeline", "pipeline", "topology",
                effective_policy=effective_policy.to_dict(), details=exc.details)
        return PreparedWorkspaceGraph(document, graph, compilation, resources, plugin_registry, effective_policy, warnings,
                                      execution_entry=selection)


def _with_effective_resource_source(resources, *, root: WorkspaceRoot, source_path: Path) -> tuple[object, ...]:
    return tuple(
        replace(
            resource,
            root_id=getattr(resource, "root_id", "") or root.id,
            root_path=getattr(resource, "root_path", "") or str(root.path),
            source_path=getattr(resource, "source_path", "") or str(source_path),
        )
        for resource in resources
    )


def _environment_or_report(workspace: WorkspaceConfig, config_path=None, *, preparation=None, governance=None) -> WorkspaceEnvironment | HealthReport:
    root = workspace.root_for_path(Path(config_path).resolve()) if config_path else None
    if root is not None and root.project_target != "python":
        return _workspace_error_report(
            "CLI.PROJECT_TARGET.MISMATCH",
            f"Python Application requires project_target='python'; root {root.id!r} declares {root.project_target!r}",
            Path(config_path), default_effective_policy(),
        )
    try:
        return build_workspace_environment(workspace, config_path=config_path, preparation=preparation, governance=governance)
    except ConfigLoadError as exc:
        return config_load_error_report(exc, object_type="config", object_id=str(config_path))
    except ConfigSchemaError as exc:
        return HealthReport(status="FAIL", errors=annotate_findings(exc.findings, root=root, source_path=Path(config_path)) if root else exc.findings)
    except GraphConfigError as exc:
        return graph_config_error_report(exc, path=Path(getattr(exc, "location", {}).get("path") or config_path), effective_policy=default_effective_policy().to_dict())
    except WorkspaceConfigError as exc:
        path = Path(str(exc.source_location.get("path", workspace.path)))
        return _workspace_error_report(exc.rule_id, exc.message, path, default_effective_policy())
    except ResourcePreparationError as exc:
        return HealthReport(status="ERROR", errors=(HealthFinding(rule_id=exc.code, severity="error",
            object_type="descriptor", object_id=str(exc.details.get("resource_id", "")), message=exc.message,
            source_location={"path":exc.path, **exc.details.get("location", {})}, failure_layer="descriptor",
            details={"field":exc.field, "source":exc.path, **exc.details}),))
    except Exception as exc:
        return _workspace_error_report("WORKSPACE.LOAD", str(exc), workspace.path, default_effective_policy())


def _forbidden_config_findings(config: Mapping[str, Any], *, root: WorkspaceRoot, source_path: Path) -> tuple[HealthFinding, ...]:
    findings: list[HealthFinding] = []
    for field in sorted(WORKSPACE_FORBIDDEN_CONFIG_FIELDS & set(config)):
        findings.append(
            workspace_finding(
                "WORKSPACE.CONFIG.FIELD_FORBIDDEN",
                f"workspace mode does not allow config field '{field}'; move it to {WORKSPACE_CONFIG_NAME}",
                root=root,
                source_path=source_path,
                object_id=field,
                failure_layer="schema",
            )
        )
    return tuple(findings)


__all__ = [
    "ArchitectureDocumentSpec",
    "PROJECT_CONFIG_NAME",
    "WORKSPACE_CONFIG_NAME",
    "WORKSPACE_FORBIDDEN_CONFIG_FIELDS",
    "WorkspaceConfig",
    "WorkspaceConfigError",
    "WorkspaceEnvironment",
    "WorkspaceRoot",
    "annotate_health_report",
    "build_workspace_environment",
    "build_workspace_node_registry",
    "load_workspace_config",
    "load_workspace_graph_for_export",
    "load_workspace_resources",
    "validate_workspace_config_path",
]
