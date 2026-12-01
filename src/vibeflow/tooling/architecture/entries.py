"""Common entry, target and evaluated operation facts for architecture consumers."""
import json


def call_path_key(path):
    return json.dumps(list(path), ensure_ascii=False, separators=(",", ":"))


def entry_facts(graph, compiled):
    entries = {}
    for name, declaration in graph.entries.items():
        selected = compiled.entries[name]
        entries[name] = {**declaration.to_dict(), "nodes": list(selected.topology.order),
            "inputs": [item.to_dict() for item in selected.inputs],
            "outputs": [item.to_dict() for item in selected.outputs]}
    return {"entries": entries, "default_entry": graph.default_entry}


def workflow_operation_facts(operations):
    return {call_path_key(path): value for path, value in operations.items()
            if value.get("actions")}
