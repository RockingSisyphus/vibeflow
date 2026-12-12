from __future__ import annotations

from vibeflow.targets.javascript.build.driver_session import check_scope

from dataclasses import dataclass, replace
import hashlib
from pathlib import Path
from typing import Any, Callable, Mapping

from vibeflow.targets.javascript.build.builder import BuildRequest, BuildResult, build_aot
from vibeflow.targets.javascript.frontend.errors import ProjectBuildError
from vibeflow.targets.javascript.build.quality_source import javascript_quality_policy
from vibeflow.targets.javascript.build.project_graph import bind_platform_calls, prepare_call_graph
from vibeflow.targets.javascript.quality.rules import JavascriptRuleReport
from vibeflow.targets.javascript.build.project_resources import bind_base_libs
from vibeflow.core import CompiledGraph
from vibeflow.core.descriptors import DescriptorCatalogs
from vibeflow.core.descriptors.resource_use import required_base_libs
from vibeflow.core.flow import GraphConfig
from vibeflow.block_compiler import WorkflowPlan
from vibeflow.targets.javascript.frontend.bindings import (
    JavascriptBindingPlan,
    JavascriptPluginBinding,
    build_javascript_binding_plan,
)
from vibeflow.targets.javascript.frontend.plugin_descriptors import (
    JavascriptPluginBindingPlan,
    JavascriptPluginError,
    resolve_javascript_plugins,
)
from vibeflow.targets.javascript.build.plugin_hooks import (
    JavascriptBuildPluginReport,
    JavascriptBuildPluginRunner,
)
from vibeflow.core.config.scope import ConfigScope, normalize_config_scope
from .source_checks import check_source_rules, check_workflow_rules, prepare_source_project, raise_on_errors
from vibeflow.tooling.project.preparation import ProjectSourceCache
from vibeflow.tooling.project.workspace_model import (
    WorkspaceConfig,
    WorkspaceRoot,
)

@dataclass(frozen=True)
class ProjectBuildRequest:
    """A workspace-aware request for a JavaScript/TypeScript AOT build."""

    workspace: str | Path | WorkspaceConfig
    config: str | Path
    out_dir: str | Path
    target: str
    profile: str
    workflow_id: str = ""
    node_config_overrides: Mapping[str, Mapping[str, Any]] | None = None
    global_config: Mapping[str, Any] | ConfigScope | None = None
    entry_name: str = ""
    sourcemap: str = "external"
    replace: bool = False
    html_template: str | Path | None = None
    app_entry: str | Path | None = None
    node_command: str = "node"
    preview_root: str | Path | None = None


@dataclass(frozen=True)
class PreparedProjectBuild:
    workspace: WorkspaceConfig
    root: WorkspaceRoot
    config_path: Path
    package_root: Path
    rule_report: JavascriptRuleReport
    graph: GraphConfig
    compiled: CompiledGraph
    catalogs: DescriptorCatalogs
    plan: WorkflowPlan
    javascript_bindings: JavascriptBindingPlan
    import_policy: Mapping[str, Any]
    resource_use: object
    external_packages: tuple[str, ...]
    used_node_ids: tuple[str, ...]
    used_base_libs: tuple[str, ...]




    declared_plugins: tuple[Mapping[str, Any], ...] = ()
    planned_plugins: tuple[str, ...] = ()
    plugin_bindings: tuple[Mapping[str, Any], ...] = ()
    plugin_annotations: tuple[Mapping[str, Any], ...] = ()
    plugin_audit_sources: tuple[str, ...] = ()
    warnings: tuple[Mapping[str, object], ...] = ()
    presentation_inputs: object | None = None


@dataclass(frozen=True)
class ProjectBuildResult:
    prepared: PreparedProjectBuild
    build: BuildResult

    @property
    def out_dir(self) -> Path:
        return self.build.out_dir

    @property
    def entry(self) -> Path:
        return self.build.entry

    @property
    def manifest(self) -> Path:
        return self.build.manifest

    @property
    def files(self) -> tuple[str, ...]:
        return self.build.files


BeforeCompileHook = Callable[[GraphConfig, DescriptorCatalogs], GraphConfig]


@check_scope
def prepare_project_build(
    request: ProjectBuildRequest,
    *,
    before_compile_hooks: tuple[BeforeCompileHook, ...] = (),
) -> PreparedProjectBuild:
    """Load one workflow and execute its selected static and import rules."""

    prepared, runtime_sources = _prepare_project_build(request, before_compile_hooks=before_compile_hooks)
    if runtime_sources:
        from vibeflow.targets.javascript.build.toolchain import AotToolchainError, run_audit_driver
        from vibeflow.targets.javascript.frontend.flow_runtime import runtime_audit_fields

        try:
            run_audit_driver({
                "typecheckFiles": list(dict.fromkeys(module for module, _ in runtime_sources.values())),
                **runtime_audit_fields(prepared.plan, runtime_sources),
            }, package_root=prepared.package_root, node_command=request.node_command)
        except AotToolchainError as error:
            raise ProjectBuildError(error.code, str(error), diagnostics=error.diagnostics) from error
    return prepared


def _prepare_project_build(request: ProjectBuildRequest, *, before_compile_hooks=(), source_caches=None):
    if request.target not in {"browser", "node"}:
        raise ProjectBuildError(
            "VF_AOT_TARGET",
            "target must be 'browser' or 'node'",
        )
    project = prepare_source_project(request.workspace, request.config,
        node_command=request.node_command, target_code="VF_AOT_PROJECT_TARGET", source_caches=source_caches)
    workspace, root, catalogs = project.workspace, project.root, project.catalogs
    config_path, package_root = project.config_path, project.package_root
    javascript = project.options
    prepared_resources = project.resources
    graph = prepared_resources.graph
    if before_compile_hooks:
        graph = _apply_before_compile_hooks(graph, catalogs=catalogs, hooks=before_compile_hooks)
        prepared_resources, findings = project.preparation.review_graph(config_path, graph)
        raise_on_errors(findings)
    plugin_plan = _javascript_plugin_plan(
        project,
        target=request.target,
        entry_mode=graph.entry_mode,
    )
    quality_policy = javascript_quality_policy()
    active_plugin_ids = frozenset(item.id for item in _active_plugin_bindings(plugin_plan))
    rule_report = check_source_rules(project, graph, plugin_ids=active_plugin_ids,
        quality_policy=quality_policy, target=request.target)
    plugin_report = JavascriptBuildPluginReport()

    def observe_root(authored, compile_root):
        nonlocal plugin_report
        try:
            with JavascriptBuildPluginRunner(
                plugin_plan, package_root=package_root, target=request.target,
                workflow_id=request.workflow_id or config_path.stem, node_command=request.node_command, catalogs=catalogs,
            ) as plugin_runner:
                plugin_runner.before_compile(authored)
                effective, compiled = compile_root()
                plugin_runner.after_compile(effective, compiled)
                plugin_report = plugin_runner.report()
                return effective, compiled
        except JavascriptPluginError as exc:
            raise ProjectBuildError(exc.code, str(exc), details=exc.details) from exc

    global_config = (prepared_resources.global_config if request.global_config is None
                     else normalize_config_scope(request.global_config))
    calls = prepare_call_graph(
        graph, catalogs, target=request.target, global_config=global_config, node_config_overrides=request.node_config_overrides,
        effect_policies=rule_report.policies, call_effect_scopes=rule_report.call_effect_scopes,
        observe_root=observe_root if plugin_plan.compiler_plugins else None,
    )
    graph, compiled = calls.graph, calls.compiled
    used_nodes = calls.used_nodes
    source_by_definition, implementations = bind_platform_calls(calls, target=request.target,
        project_root=root.path, source_roots=catalogs.nodes.source_roots)
    rule_report = check_workflow_rules(project, graph, rule_report,
        compiled_by_path={(): compiled, **calls.compiled_by_path}, compiled_nodeset_types=calls.compiled_definitions, bindings=calls.configs,
        quality_policy=quality_policy, target=request.target)

    library_ids = required_base_libs(catalogs, node_ids=used_nodes, plugin_ids=active_plugin_ids)
    base_lib_order, base_lib_implementations = bind_base_libs(
        tuple(identifier for identifier in library_ids if prepared_resources.resource_use.allows("base_lib", identifier)),
        catalog=catalogs.base_libs, target=request.target, project_root=root.path,
    )
    plan, runtime_sources = calls.prepare_plan(workflow_id=request.workflow_id or None,
        source_by_definition=source_by_definition)

    project_external = tuple(javascript["external_packages"])
    allowed_external = set(project_external)
    for descriptor in base_lib_order:
        allowed_external.update(descriptor.external_packages)

    for binding in _active_plugin_bindings(plugin_plan):
        allowed_external.update(binding.external_packages)
    import_policy, _ = project.imports(node_ids=used_nodes, plugin_ids=active_plugin_ids,
        allowed_external=allowed_external)
    javascript_bindings = build_javascript_binding_plan(
        plan,
        implementations=implementations,
        global_scopes=calls.configs.scopes,
        base_libs_by_definition={
            key: tuple(descriptor.base_libs)
            for key, descriptor in used_nodes.items()
        },
        schemas=calls.schemas,
        base_libs={
            descriptor.id: {
                "implementation": dict(
                    base_lib_implementations[descriptor.id]
                ),
                "dependencies": list(descriptor.dependencies),
                "external_packages": list(
                    descriptor.external_packages
                ),
            }
            for descriptor in base_lib_order
        },

        runtime_plugins=plugin_plan.runtime_plugins,
        import_policy=import_policy,
    )
    warnings = [*(item.to_dict() for item in rule_report.findings if item.severity == "warning")]
    prepared = PreparedProjectBuild(
        workspace=workspace,
        root=root,
        config_path=config_path,
        package_root=package_root,
        rule_report=rule_report,
        graph=graph,
        compiled=compiled,
        catalogs=catalogs,
        plan=plan,
        import_policy=import_policy,
        resource_use=prepared_resources.resource_use,
        external_packages=project_external,
        used_node_ids=tuple(sorted(used_nodes)),
        used_base_libs=tuple(item.id for item in base_lib_order),




        declared_plugins=tuple(
            _plugin_manifest_binding(item, project_root=root.path)
            for item in (
                *_active_plugin_bindings(plugin_plan),
                *plugin_plan.planned_plugins,
            )
        ),
        planned_plugins=tuple(
            item.id for item in plugin_plan.planned_plugins
        ),
        plugin_bindings=tuple(
            _plugin_manifest_binding(item, project_root=root.path)
            for item in _active_plugin_bindings(plugin_plan)
        ),
        plugin_annotations=plugin_report.annotations,
        plugin_audit_sources=tuple(
            item.module for item in _active_plugin_bindings(plugin_plan)
        ),
        warnings=tuple(warnings),
        javascript_bindings=javascript_bindings,
        presentation_inputs={"compiled_definitions": calls.compiled_definitions,
                             "global_config": global_config, "operations": calls.configs.operations},
    )
    return prepared, runtime_sources


@check_scope
def build_project_aot(request: ProjectBuildRequest, *,
                      source_caches: dict[Path, ProjectSourceCache] | None = None) -> ProjectBuildResult:
    prepared, runtime_sources = _prepare_project_build(request, source_caches=source_caches)
    from vibeflow.tooling.presentation.preview.diagnostics import incidental_preview, preview_operation
    from vibeflow.tooling.application.javascript.presentation.preview import publish_build_preview
    record = incidental_preview(publish_build_preview, prepared=prepared, preview_root=request.preview_root)
    with preview_operation(record):
        result = build_aot(
            BuildRequest(
                plan=prepared.plan,
                flow_runtime_sources=runtime_sources,
                project_root=prepared.root.path,
                package_root=prepared.package_root,
                out_dir=request.out_dir,
                target=request.target,
                profile=request.profile,
                external_packages=prepared.external_packages,
                entry_name=request.entry_name,
                sourcemap=request.sourcemap,
                replace=request.replace,
                html_template=request.html_template,
                app_entry=request.app_entry,
                node_command=request.node_command,
                javascript_bindings=prepared.javascript_bindings,
                resource_use=prepared.resource_use.to_dict(),
                plugin_manifest={
                    "declared": list(prepared.declared_plugins),
                    "planned": list(prepared.planned_plugins),
                    "active": list(prepared.plugin_bindings),
                    "annotations": [
                        dict(item) for item in prepared.plugin_annotations
                    ],
                },
                audit_sources=prepared.plugin_audit_sources,
                workflow_reference={"root":prepared.root.id,"path":prepared.config_path.relative_to(prepared.root.path).as_posix()},
            )
        )
    return ProjectBuildResult(prepared=prepared, build=result)


def _apply_before_compile_hooks(
    graph: GraphConfig,
    *,
    catalogs: DescriptorCatalogs,
    hooks: tuple[BeforeCompileHook, ...],
) -> GraphConfig:
    """Apply optional target-owned, in-memory compile transforms in order."""

    current = graph
    for index, hook in enumerate(hooks):
        try:
            transformed = hook(current, catalogs)
        except Exception as exc:
            raise ProjectBuildError(
                "VF_AOT_BEFORE_COMPILE_HOOK",
                f"before-compile hook {index} failed: {exc}",
            ) from exc
        if not isinstance(transformed, GraphConfig):
            raise ProjectBuildError(
                "VF_AOT_BEFORE_COMPILE_HOOK",
                f"before-compile hook {index} must return GraphConfig",
            )
        current = transformed
    if current is not graph:
        from vibeflow.core.call_links import bind_call_links
        from vibeflow.core.descriptors.edge_types import bind_edge_types
        current = bind_call_links(bind_edge_types(current, catalogs), catalogs.nodes)
    return current


def _javascript_plugin_plan(
    project,
    *,
    target: str,
    entry_mode: str,
) -> JavascriptPluginBindingPlan:
    try:
        plan = resolve_javascript_plugins(
            project.plugin_selections(),
            catalog=project.catalogs.plugins,
            target=target,
            entry_mode=entry_mode,
            project_root=project.root.path,
        )
        return _with_plugin_source_hashes(plan)
    except JavascriptPluginError as exc:
        raise ProjectBuildError(exc.code, str(exc)) from exc


def _active_plugin_bindings(
    plan: JavascriptPluginBindingPlan,
) -> tuple[JavascriptPluginBinding, ...]:
    return (
        *plan.compiler_plugins,
        *plan.runtime_plugins,
    )


def _plugin_manifest_binding(
    binding: JavascriptPluginBinding,
    *,
    project_root: Path,
) -> Mapping[str, Any]:
    """Return a relocatable manifest view without changing emitter bindings."""

    payload = binding.to_dict()
    if not binding.module:
        return payload
    root = project_root.resolve()
    source = Path(binding.module).resolve()
    from os.path import relpath
    payload["module"] = Path(relpath(source, root)).as_posix()
    return payload


def _with_plugin_source_hashes(
    plan: JavascriptPluginBindingPlan,
) -> JavascriptPluginBindingPlan:
    def hashed(binding: JavascriptPluginBinding) -> JavascriptPluginBinding:
        if not binding.module:
            return binding
        source = Path(binding.module)
        if not source.is_file():
            raise JavascriptPluginError(
                "VF_AOT_PLUGIN_SOURCE",
                f"plugin '{binding.id}' source is not a file: {source}",
                binding.id,
            )
        return replace(
            binding,
            source_hash=hashlib.sha256(source.read_bytes()).hexdigest(),
        )

    return JavascriptPluginBindingPlan(
        compiler_plugins=tuple(hashed(item) for item in plan.compiler_plugins),
        runtime_plugins=tuple(hashed(item) for item in plan.runtime_plugins),
        planned_plugins=plan.planned_plugins,
    )


__all__ = [
    "BeforeCompileHook",
    "PreparedProjectBuild",
    "ProjectBuildError",
    "ProjectBuildRequest",
    "ProjectBuildResult",
    "build_project_aot",
    "prepare_project_build",
]
