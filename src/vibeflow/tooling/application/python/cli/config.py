from __future__ import annotations

from pathlib import Path

from vibeflow.core.contracts import providers_to_dicts, requirements_to_dicts
from vibeflow.core.findings import HealthReport
from vibeflow.tooling.project.diagnostics import workspace_or_report


def config_workspace(args):
    if args._workspace is not None:
        return args._workspace
    if args.workspace:
        return workspace_or_report(Path(args.workspace))
    return workspace_or_report(Path(args.config), registered_source=True)


def inspect_config_payload(path: Path, *, workspace, include_workspace: bool) -> tuple[dict[str, object], int]:
    if isinstance(workspace, HealthReport):
        return {"health": workspace.to_dict()}, 1
    prepared = _inspect_workspace_graph(path, workspace=workspace)
    report = prepared if isinstance(prepared, HealthReport) else prepared.health
    payload: dict[str, object] = {"health": report.to_dict()}
    if include_workspace:
        payload["workspace"] = report.info.get("workspace", {})
    if report.status not in {"PASS", "CONCERNS"}:
        return payload, 1
    document, graph, compiled = prepared.document, prepared.graph, prepared.compiled
    payload["config"] = {
        "inputs": providers_to_dicts(graph.inputs),
        "outputs": requirements_to_dicts(graph.outputs),
        "nodes": [
            {
                "id": node.id,
                "definition_id": node.definition_id,
                "requires": requirements_to_dicts(node.requires),
                "provides": providers_to_dicts(node.provides),
                "status": node.status,
                "planned_behavior": node.planned_behavior.to_dict(),
                "similar_to": node.similar_to.to_dict(),
                **({"root_id": graph.root_id, "source_path": graph.source_path} if include_workspace else {}),
            }
            for node in graph.nodes
        ],
        "nodeset_types": [
            {
                "type_key": nodeset.type_key,
                "expand": nodeset.expand,
                "display_name": nodeset.display_name,
                "description": nodeset.description,
                "requires": requirements_to_dicts(nodeset.requires),
                "provides": providers_to_dicts(nodeset.provides),
                "status": nodeset.status,
                "planned_behavior": nodeset.planned_behavior.to_dict(),
                "node_count": len(nodeset.graph.nodes),
                **({"root_id": nodeset.root_id, "root_path": nodeset.root_path,
                    "source_path": nodeset.source_path} if include_workspace else {}),
            }
            for nodeset in graph.nodeset_types.values()
        ],
        "nodeset_imports": [dict(item) for item in document.nodeset_imports],
        "resources": prepared.resources.to_dict() if include_workspace else report.info.get("resources", {}),
        "max_steps": graph.max_steps,
        "edges": [edge.to_dict() for edge in compiled.edges],
    }
    return payload, 0


def _inspect_workspace_graph(path, *, workspace):
    """Consume one prepared/check result without invoking the export pipeline."""
    from vibeflow.tooling.application.python.workspace_service import (
        _environment_or_report, _prepare_workspace_graph, _validate_prepared_workspace_graph,
        _python_check_scope,
    )
    env = _environment_or_report(workspace, path)
    if isinstance(env, HealthReport):
        return env
    with _python_check_scope(env.registry):
        prepared = _prepare_workspace_graph(path, workspace=workspace, env=env)
        if isinstance(prepared, HealthReport):
            return prepared
        _validate_prepared_workspace_graph(prepared, env=env, workspace=workspace)
        return prepared


__all__ = ["config_workspace", "inspect_config_payload"]
