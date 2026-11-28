"""Pure coordination contracts shared by hosts, Targets and presentation."""
from collections.abc import Mapping

TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
STATES = ("starting", "running", "stopping", *sorted(TERMINAL))


def workflow_descriptor(plan, reference):
    """Describe a prepared artifact without retaining a graph or live objects."""
    from .references import workflow_reference
    def contract(inputs, outputs):
        return {"inputs": [item.to_dict() for item in inputs],
                "outputs": [item.to_dict() for item in outputs]}
    normalized = workflow_reference(reference) if reference is not None else None
    root = plan.root_block
    calls = [action for actions in plan_workflow_operations(plan) for action in actions
             if action["operation"] in {"invoke_sync", "call"} and not action.get("planned")]
    return {"workflow": normalized, "entry_mode": plan.entry_mode, "calls": calls,
            "entries": {item.name: contract(*item.contract(root)) for item in plan.named_entries},
            "default_entry": plan.default_entry, **contract(root.inputs, root.outputs)}


def plan_workflow_operations(plan):
    for block in plan.blocks:
        for node in block.nodes:
            yield node.workflow_operations.to_value().get("actions", ())


def validate_descriptor(value):
    from .references import workflow_reference
    if not isinstance(value, Mapping) or value.get("entry_mode") not in {"sync", "async"}:
        raise ValueError("workflow descriptor requires entry_mode sync or async")
    return {**value, "workflow": workflow_reference(value.get("workflow"))}


def synchronous_violation(completion):
    return "suspending implementation" if completion == "suspend" else None
