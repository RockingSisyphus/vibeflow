"""Fixed workflow operation facts; these describe calls, not permissions."""
from collections.abc import Mapping
from types import MappingProxyType

from vibeflow.core.constants import FlowKind
from vibeflow.core.flow import STATUS_PLANNED

OPERATIONS = frozenset({"invoke_sync", "call", "wait", "send", "receive", "kill"})


def normalize_operations(value):
    if not isinstance(value, (list, tuple)):
        raise ValueError("workflow_operations must be a list")
    result = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) - {"operation", "wait"}:
            raise ValueError("workflow operation accepts operation and optional call wait")
        operation = item.get("operation")
        if not isinstance(operation, str) or operation not in OPERATIONS:
            raise ValueError(f"unknown workflow operation: {operation!r}")
        action = {"operation": operation}
        if operation == "call":
            wait = item.get("wait", False)
            if not isinstance(wait, bool):
                raise ValueError("workflow call wait must be boolean")
            action["wait"] = wait
        elif "wait" in item:
            raise ValueError("wait is only valid on a workflow call operation")
        if action not in result:
            result.append(action)
    return tuple(MappingProxyType(item) for item in result)


def require_workflow_operations(flow_kind, operations):
    if flow_kind is FlowKind.WORKFLOW and not operations:
        raise ValueError("Workflow NodeType requires at least one entry in workflow_operations")


def node_operations(node, descriptor):
    if node is not None and node.status == STATUS_PLANNED and node.workflow_operations:
        declaration = node
    else:
        declaration = descriptor if descriptor is not None else node
    operations = (declaration.get("workflow_operations", ()) if isinstance(declaration, Mapping)
                  else getattr(declaration, "workflow_operations", ()))
    return tuple(dict(item) for item in operations)
