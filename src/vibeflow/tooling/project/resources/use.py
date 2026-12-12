"""Collect typed Rule results and prepare language-neutral workflow facts."""
from dataclasses import replace

from vibeflow.core.descriptors.resource_use import ResourceUse, RESOURCE_USE_TYPE
from vibeflow.core.findings import HealthFinding
from .use_facts import workflow_resource_facts, source_owners


def resource_workflows(preparation, root):
    from vibeflow.tooling.application.project_targets import preparation_adapter
    values = []
    for path, prepared in preparation.workflows.items():
        if preparation.workspace.root_for_path(path) != root:
            continue
        facts = workflow_resource_facts(preparation.workspace, path, prepared)
        imports = preparation_adapter(root.project_target).resource_import_facts(
            preparation.workspace, root, prepared, source_owners(prepared),
            syntax_cache=preparation.source_cache.syntax_caches.setdefault(root.project_target, {}),
            node_command=preparation.node_command)
        values.append({**facts, **imports})
    return tuple(values)


def collect_resource_uses(preparation, executions):
    values, findings, unavailable = {}, [], set()
    facts_by_path = {path: workflow_resource_facts(preparation.workspace, path, prepared)
                     for path, prepared in preparation.workflows.items()}
    facts_by_key = {facts["workflow"]: facts for facts in facts_by_path.values()}
    for execution in executions:
        producers = tuple(call for call in execution.plan.invocations if RESOURCE_USE_TYPE in call.rule.outputs.values())
        if not producers:
            continue
        root_id = execution.scope["id"] if execution.scope["level"] == "root" else ""
        expected = {key for key, facts in facts_by_key.items() if not root_id or facts["root_id"] == root_id}
        for call in producers:
            result = execution.results[call.id]
            if result.state != "completed":
                unavailable.update(expected)
                findings.append(HealthFinding(code="RESOURCE.RULE.UNAVAILABLE", severity="error", object_type="rule",
                    object_id=call.rule.id, root_id=root_id, message="a selected resource-use Rule did not complete"))
                continue
            for record in result.records.values():
                if record.type_id != RESOURCE_USE_TYPE:
                    continue
                try:
                    if set(record.value["workflows"]) != expected:
                        raise ValueError("resource use must cover exactly the workflows in its Rule scope")
                    for key, value in record.value["workflows"].items():
                        if "resources" not in value:
                            raise ValueError("resource use requires an explicit resources field")
                        use = ResourceUse(**value)
                        if use.workflow != key:
                            raise ValueError("resource use workflow identity does not match its key")
                        known = {(item["kind"],item["id"]) for item in facts_by_key[key]["resources"]}
                        if any((item["kind"],item["id"]) not in known for item in use.resources or ()):
                            raise ValueError(f"resource use references an unknown resource in {key}")
                        if key in values and values[key] != use:
                            raise ValueError(f"conflicting resource use records for {key}")
                        values[key] = use
                except (KeyError, TypeError, ValueError) as error:
                    unavailable.update(expected)
                    findings.append(HealthFinding(code="RESOURCE.RECORD.INVALID", severity="error", object_type="rule",
                        object_id=call.rule.id, root_id=root_id, message=str(error)))
    for path, facts in facts_by_path.items():
        key = facts["workflow"]
        use = None if key in unavailable else values.get(key)
        if use is None and key not in unavailable:
            annotations = tuple({"kind": "base_lib", "id": item["id"], "selection": item}
                                for item in facts["base_lib"] if item.get("status") != "planned")
            use = ResourceUse(key, planned=facts["planned"], annotations=annotations)
        preparation.workflows[path] = replace(preparation.workflows[path], resource_use=use)
    return tuple(findings)
