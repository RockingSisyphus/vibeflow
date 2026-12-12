"""Project and source checks shared by JavaScript audit and AOT build."""
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping

from vibeflow.core.descriptors import DescriptorCatalogs
from vibeflow.core.flow import STATUS_PLANNED
from vibeflow.targets.javascript.build.project_paths import javascript_options, safe_project_path
from vibeflow.targets.javascript.build.project_resources import source_import_facts
from vibeflow.targets.javascript.frontend.errors import ProjectBuildError
from vibeflow.targets.javascript.frontend.facts import (
    JavascriptImplementationFactsError, validate_javascript_descriptor_catalogs,
)
from vibeflow.targets.javascript.frontend.plugin_descriptors import parse_javascript_plugin_selection
from vibeflow.targets.javascript.quality.rules import (
    run_javascript_rules, run_javascript_workflow_rules, source_node_calls,
)
from vibeflow.tooling.project.config_schema import ConfigSchemaError
from vibeflow.tooling.project.preparation import ProjectPreparation, ProjectSourceCache
from vibeflow.tooling.project.workspace_loader import load_workspace_config
from vibeflow.tooling.project.workspace_model import WorkspaceConfig, WorkspaceRoot


@dataclass(frozen=True)
class JavascriptSourceProject:
    workspace: WorkspaceConfig
    root: WorkspaceRoot
    config_path: Path
    package_root: Path
    options: Mapping[str, object]
    preparation: ProjectPreparation
    catalogs: DescriptorCatalogs
    node_command: str

    @property
    def resources(self):
        return self.preparation.workflow_resources(self.config_path)

    def plugin_selections(self):
        resource_use = self.resources.resource_use
        return tuple(
            parse_javascript_plugin_selection(item) for item in self.catalogs.lifecycle_selections
            if item.get("status") == STATUS_PLANNED or resource_use.allows("plugin", item["id"])
        )

    def imports(self, *, node_ids, plugin_ids, allowed_external):
        prepared = self.resources
        return source_import_facts(resource_use=prepared.resource_use, resource_inventory=prepared.resource_inventory,
            catalogs=self.catalogs, project_root=self.root.path, allowed_external=allowed_external,
            node_ids=frozenset(node_ids), plugin_ids=frozenset(plugin_ids))


def prepare_source_project(workspace, config, *, node_command, target_code,
                           preparation=None, governance=None, catalogs=None,
                           source_caches: dict[Path, ProjectSourceCache] | None = None):
    config = Path(config).expanduser().resolve()
    if not isinstance(workspace, WorkspaceConfig):
        workspace = load_workspace_config(Path(workspace).expanduser().resolve())
    root = workspace.root_for_path(config)
    if root is None:
        raise ProjectBuildError("VF_AOT_CONFIG_ROOT", f"config is not under a workspace root: {config}")
    if root.project_target != "javascript":
        raise ProjectBuildError(target_code,
            f"JavaScript requires project_target='javascript'; root {root.id!r} declares {root.project_target!r}")
    if not config.is_file():
        raise ProjectBuildError("VF_AOT_CONFIG", f"workflow config does not exist: {config}")

    if preparation is None:
        source_cache = source_caches.setdefault(root.path, ProjectSourceCache()) if source_caches is not None else None
        preparation = ProjectPreparation(workspace, root=root, workflow=config,
                                         node_command=node_command, source_cache=source_cache)
    try:
        resources = preparation.workflow_resources(config)
    except ConfigSchemaError as error:
        raise ProjectBuildError(error.code, str(error), diagnostics=error.diagnostics) from error
    raise_on_errors((governance or preparation.review()).findings)
    catalogs = catalogs or resources.catalogs
    try:
        validate_javascript_descriptor_catalogs(catalogs)
    except JavascriptImplementationFactsError as error:
        raise ProjectBuildError(error.code, error.message) from error
    options = javascript_options(root)
    package_root = safe_project_path(root.path, options["package_root"],
        subject="javascript.package_root", require_directory=True)
    return JavascriptSourceProject(workspace, root, config, package_root, options, preparation, catalogs, node_command)


def check_source_rules(project, graph, *, plugin_ids, quality_policy, target="javascript", evaluate_sources=True):
    import_policy, _ = project.imports(node_ids=source_node_calls(graph), plugin_ids=plugin_ids,
        allowed_external=set(project.options["external_packages"]))
    report = run_javascript_rules(graph, project.catalogs, project_root=project.root.path,
        package_root=project.package_root, phase="static", target=target, import_policy=import_policy,
        node_command=project.node_command, evaluate_sources=evaluate_sources, quality_policy=quality_policy)
    raise_on_errors(report.findings)
    return check_workflow_rules(project, graph, report, compiled_by_path={}, phase="import",
        quality_policy=quality_policy, target=target, evaluate_sources=evaluate_sources)


def check_workflow_rules(project, graph, report, *, compiled_by_path, quality_policy, compiled_nodeset_types=None, bindings=None,
                         phase="static", target="javascript", evaluate_sources=True):
    checked = run_javascript_workflow_rules(graph, project.catalogs, compiled_by_path=compiled_by_path,
        compiled_nodeset_types=compiled_nodeset_types, bindings=bindings, node_report=report, project_root=project.root.path,
        package_root=project.package_root, phase=phase, target=target, node_command=project.node_command,
        evaluate_sources=evaluate_sources, quality_policy=quality_policy)
    root = compiled_by_path.get(())
    if root is not None:
        checked = replace(checked, findings=(*checked.findings, *root.execution_domains.findings))
    raise_on_errors(checked.findings)
    return checked


def raise_on_errors(findings):
    first = next((finding for finding in findings if finding.severity == "error"), None)
    if first is not None:
        raise ProjectBuildError(first.code, first.message, diagnostics=tuple(item.to_dict() for item in findings))
