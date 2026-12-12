"""Edge types for the declared and analyzed cross-workflow links."""
from posixpath import normpath
from urllib.parse import quote

from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor
from vibeflow.core.workflows.references import action_references
from vibeflow.extensions.edge_presentation import edge_plugin


_RELATION = "vibeflow.edge.workflow_relation"


def _operation_links(*, workflow, operations):
    for path, actions in operations.items():
        for action in actions:
            kind = action["operation"]
            expected = kind in {"send", "receive"}
            for reference in action_references(action):
                yield _RELATION, {"from_root": workflow["root_id"], "from_workflow": workflow["path"],
                    "from_call_path": "/".join(quote(part, safe="'()*!") for part in path), "call_path": list(path),
                    "to_root": reference["root"], "to_workflow": reference["path"], "entry": reference.get("entry"),
                    "kind": kind, "expected": expected, "label": kind + (" · 预期交互" if expected else ""),
                    **({"planned": True} if action.get("planned") else {})}


def _declared_links(*, roots):
    for root_id, config in roots:
        for link in config.get("preview", {}).get("workflow_links", ()):
            yield _RELATION, {**link, "from_root": root_id,
                "from_workflow": normpath(link["from_workflow"]), "to_workflow": normpath(link["to_workflow"])}


def contributions(_target):
    return edge_plugin("workflow_relations", __file__, EdgeTypeDescriptor(
        _RELATION, "Workflow 关联",
        presentation={"line": {"stroke": "#47453e", "width": 1.6, "arrow": "filled"}}),
        projectors={"workflow": _operation_links, "workspace": _declared_links})
