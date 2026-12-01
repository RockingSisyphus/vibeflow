"""Architecture facts of a checked JavaScript graph; shared by audit and build."""
from pathlib import Path
from typing import Mapping
from vibeflow.core import CompiledGraph
from vibeflow.core.flow import GraphConfig, STATUS_PLANNED
from vibeflow.core.descriptors import DescriptorCatalogs
from vibeflow.core.contracts import providers_to_dicts, requirements_to_dicts
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.tooling.presentation.node_presentation import resolve_presentation


def build_architecture_facts(
    graph: GraphConfig,
    *,
    compiled: CompiledGraph,
    compiled_nodeset_types: Mapping[str, CompiledGraph],
    catalogs: DescriptorCatalogs,
    used_node_ids: frozenset[str],
    workspace_path=None,
    findings: tuple = (),
    project_root=None,
    resource_use=None,
    roots=None,
    rule_report=None,
    global_config=None,
    operations=None,
) -> dict[str, object]:
    roots = {**({"@project": catalogs.source_roots[-1]} if len(catalogs.source_roots) > 1 else {}), **(roots or {})}
    from .status import node_health_classes
    if rule_report is not None:
        findings = rule_report.findings
    health_classes = node_health_classes(graph, findings)
    definitions = {}
    for descriptor in catalogs.nodes:
        definition = descriptor.to_dict()
        definition.pop("rulesets", None)
        definitions[descriptor.id] = {**definition, "flow_kind": descriptor.flow_kind.id,
            "effective_presentation": resolve_presentation(descriptor).to_dict()}

    from vibeflow.tooling.architecture.workflow import ArchitectureInputs, build_workflow_architecture
    def compile_graph(body):
        key = next(key for key, value in graph.nodeset_types.items() if value.graph is body)
        return body, compiled_nodeset_types[key]
    payload = build_workflow_architecture(ArchitectureInputs(graph=graph, compiled=compiled,
        target="javascript", descriptor=catalogs.nodes.get, compile_graph=compile_graph,
        node_definitions=definitions, node_types=catalogs.node_types.to_dict(),
        workspace_path=workspace_path, health_classes=health_classes,
        global_config=global_config or {},
        operations=operations or {}))
    if rule_report is not None:
        payload["rule_checks"] = {"findings": [finding.common_dict() for finding in findings]}
    if project_root is not None:
        from vibeflow.tooling.architecture.resources import resource_architecture
        from vibeflow.tooling.presentation.portable_paths import portable_paths
        sources = tuple(item for scope in rule_report.source_scopes.values() for item in scope["sources"]) if rule_report else ()
        payload["implementation_graph"] = resource_architecture(catalogs, project_root=project_root,
            resource_use=resource_use, selected_nodes=used_node_ids, source_facts=sources,
            findings=findings, roots=roots)
        from vibeflow.targets.javascript.build.driver_session import current_scope
        scope = current_scope()
        kernel_roots = {"@vibeflow/javascript": driver.resources for driver in scope.drivers.values()} if scope else {}
        payload = portable_paths(payload, roots={**(roots or {}), **kernel_roots}, primary_root=project_root)
    return payload




def build_prepared_architecture(prepared):
    """Adapt checked build inputs without compiling or interpreting source again."""
    inputs = prepared.presentation_inputs
    return build_architecture_facts(prepared.graph, compiled=prepared.compiled,
        compiled_nodeset_types=inputs["compiled_definitions"], catalogs=prepared.catalogs,
        used_node_ids=frozenset(prepared.used_node_ids), workspace_path=prepared.workspace.path,
        project_root=prepared.root.path, resource_use=prepared.resource_use,
        roots={root.id:root.path for root in prepared.workspace.roots}, rule_report=prepared.rule_report,
        global_config=inputs["global_config"], operations=inputs["operations"])


def render_architecture(result):
    from vibeflow.tooling.architecture.documents import render_architecture_payload
    return render_architecture_payload(result.architecture)
