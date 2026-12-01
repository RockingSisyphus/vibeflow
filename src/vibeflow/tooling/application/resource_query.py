"""Inspect the current workflow's fixed resource contributions without checks."""
import argparse
import json

from vibeflow.core.descriptors.contributions import RESOURCE_GROUPS
from vibeflow.tooling.project.resources import prepare_workflow_resources
from vibeflow.tooling.project.workspace_loader import load_project_workspace, load_workspace_config


def resource_rows(catalogs, *, kind=None, resource_id=None):
    for entry_kind, group in RESOURCE_GROUPS.items():
        if kind and entry_kind != kind:
            continue
        for descriptor in getattr(catalogs, group):
            if not resource_id or descriptor.id == resource_id:
                yield entry_kind, descriptor, catalogs.origins[(group, descriptor.id)]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vibeflow inspect-resources")
    parser.add_argument("--config", required=True)
    parser.add_argument("--workspace")
    parser.add_argument("--kind", choices=tuple(RESOURCE_GROUPS))
    parser.add_argument("--id")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        workspace = load_workspace_config(args.workspace) if args.workspace else load_project_workspace(args.config)
        loaded = prepare_workflow_resources(workspace, args.config)
        resources = [
            {"descriptor": descriptor.to_dict(), "origin": origin.to_dict()}
            for _, descriptor, origin in resource_rows(loaded.catalogs, kind=args.kind, resource_id=args.id)
        ]
        payload = {"status":"PASS", "resources":resources}
    except Exception as error:
        payload = {"status":"ERROR", "code":getattr(error,"code",getattr(error,"rule_id","PLUGIN.DECLARATION.LOAD")), "error":str(error), "diagnostics":list(getattr(error,"diagnostics",()))}
    if args.json:
        print(json.dumps(payload,ensure_ascii=False))
    else:
        for item in payload.get("resources",[]):
            descriptor = item["descriptor"]
            print(f'{descriptor["kind"]} {descriptor.get("id",descriptor.get("type_key"))}: {item["origin"]["owner"]["id"]}')
        if payload["status"] == "ERROR": print(f'{payload["code"]}: {payload["error"]}')
    return int(payload["status"] == "ERROR")
