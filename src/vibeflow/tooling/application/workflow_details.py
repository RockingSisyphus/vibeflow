"""Print a workflow's effective rules, NodeType bindings and resource directory."""

import argparse
import json
from pathlib import Path

from vibeflow.core.rules.selection import selection_data
from vibeflow.tooling.application.resource_query import resource_rows
from vibeflow.tooling.application.rule_review import prepared_rule_plans
from vibeflow.tooling.project.resources import prepare_workflow_resources
from vibeflow.tooling.project.workspace_loader import load_project_workspace, load_workspace_config


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vibeflow workflow-details", description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--phase", choices=("import", "static", "run"), default="static")
    parser.add_argument("--node", default="", help="qualified invocation path, e.g. outer/inner")
    args = parser.parse_args(argv)
    try:
        workspace = load_workspace_config(args.workspace) if args.workspace else load_project_workspace(args.config)
        loaded = prepare_workflow_resources(workspace, args.config)
        catalogs = loaded.catalogs
        payload = {
            "status": "PASS",
            "rules": prepared_rule_plans(loaded, workspace, node_path=args.node, phase=args.phase),
            "node_type_rulesets": {
                descriptor.id: selection_data(descriptor.rulesets)
                for descriptor in catalogs.node_types
            },
            "resources": [
                {"kind": kind, "id": descriptor.id, "origin": origin.to_dict()}
                for kind, descriptor, origin in resource_rows(catalogs)
            ],
            "resource_use": loaded.resource_use.to_dict() if loaded.resource_use is not None else None,
        }
    except Exception as error:
        payload = {
            "status": "ERROR",
            "code": getattr(error, "code", getattr(error, "rule_id", "WORKFLOW.DETAILS.FAILED")),
            "error": str(error),
            "diagnostics": list(getattr(error, "diagnostics", ())),
        }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return int(payload["status"] == "ERROR")
