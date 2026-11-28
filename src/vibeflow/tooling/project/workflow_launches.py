"""Prepare node-owned launch declarations for a source service or deployment."""
import json
from pathlib import Path
from vibeflow.core.config.binding import bind_graph_config
from vibeflow.core.workflows.references import launch_declarations


def source_launches(workspace, *, preparation=None, config=None):
    from .preparation import ProjectPreparation
    selected = Path(config).resolve() if config is not None else None
    preparation = preparation or ProjectPreparation(workspace,
        root=workspace.root_for_path(selected) if selected is not None else None, workflow=selected)
    paths = (selected,) if selected is not None else tuple(item.path for item in preparation.inventory.workflows)
    result = []
    for path in paths:
        prepared = preparation.workflow_resources(path)
        bound = bind_graph_config(prepared.graph, prepared.catalogs.nodes.get,
            global_config=prepared.document.data.get("global_config", {}))
        if bound.findings:
            from .resources import ResourcePreparationError
            finding = bound.findings[0]
            raise ResourcePreparationError(finding.rule_id, finding.message, str(path),
                                           "/".join(finding.details["call_path"]))
        root = workspace.root_for_path(path)
        caller = {"root": root.id, "path": path.relative_to(root.path).as_posix()}
        result.extend(launch_declarations(bound.operations.values(), base=str(root.path), caller=caller))
    return result


def write_bundle_launches(destination, launches, *, base=".", workflow=None):
    """Save portable declarations, not source-discovery instructions."""
    from vibeflow.tooling.file_io import atomic_write
    from vibeflow.core.workflows.references import launch_document
    value = launch_document(launches, base=base, workflow=workflow)
    atomic_write(Path(destination)/"workflow-launches.json", json.dumps(value, ensure_ascii=False, indent=2)+"\n")


def bundle_launches(path):
    path = Path(path).resolve()
    value = json.loads((path/"workflow-launches.json").read_text(encoding="utf-8"))
    if value.get("format") != "vibeflow.workflow-launches.v2":
        raise ValueError("unsupported workflow launch declarations; rebuild the bundle")
    return [{**item, "base":str(path/item["base"])} for item in value["launches"]]
