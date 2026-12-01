"""Native target feasibility and graph contracts for canonical JS plans."""
from vibeflow.block_compiler.model import BlockPlan, WorkflowPlan
from vibeflow.core.constants import (
    TARGET_FEATURE_EXECUTION_LOCKS,
    TARGET_FEATURE_GLOBAL_STATE,
    TARGET_FEATURE_NODE_FLOW_SCOPE,
)
from vibeflow.targets.javascript.frontend.errors import AotPlanError


JAVASCRIPT_FEATURES = frozenset({
    TARGET_FEATURE_EXECUTION_LOCKS, TARGET_FEATURE_GLOBAL_STATE, TARGET_FEATURE_NODE_FLOW_SCOPE,
})


def validate_javascript_plan(plan: WorkflowPlan) -> None:
    """Validate executable structure independently of optional review Rules."""
    root = plan.root_block
    _unique((item.key for item in root.inputs), "pipeline input key")
    _unique((item.as_key for item in root.outputs), "pipeline output alias")
    for block in plan.blocks:
        _supported(block, block.id)
        _validate_block(block)
        for node in block.nodes:
            if node.status != "planned":
                _supported(node, ".".join((*block.path, node.id)))
            if node.status == "planned" or node.planned_behavior not in ("", "blocking"):
                raise AotPlanError(f"node '{node.id}' uses planned/Python-only behavior and cannot target JS")
            _unique((item.type for item in node.requires), f"node '{node.id}' requirement type")
            _unique((item.key for item in node.provides), f"node '{node.id}' provider key")
            if (node.is_nodeset) and not node.child_block:
                raise AotPlanError(f"composite node '{node.id}' has no child block")


def _supported(value: object, location: str) -> None:
    feature = ""
    if getattr(value, "executor", "") == "thread":
        feature = "thread_executor"
    else:
        feature = next((feature for feature in getattr(value, "required_features", ())
                        if feature not in JAVASCRIPT_FEATURES), "")
    if feature:
        raise AotPlanError(
            f"JavaScript target does not support feature '{feature}' at {location}",
            code="TARGET.FEATURE.UNSUPPORTED",
        )


def _unique(values, subject: str) -> None:
    items = tuple(values)
    if len(items) != len(set(items)):
        raise AotPlanError(f"{subject} must contain unique values")


def _validate_block(block: BlockPlan) -> None:
    ids = {node.id for node in block.nodes}
    if len(ids) != len(block.nodes):
        raise AotPlanError(f"block '{block.id}' contains duplicate node ids")
    if set(block.order) != ids or len(block.order) != len(ids):
        raise AotPlanError("workflow order must contain every node exactly once")
    _unique(block.entries, "workflow entry")
    _unique(block.exits, "workflow exit")
    for label, boundary, linked in (
        ("entries", block.entries, {route.target for route in block.routes if route.schedule}),
        ("exits", block.exits, {route.source for route in block.routes if route.schedule}),
    ):
        invalid = [node for node in boundary if node not in ids or node in linked]
        if invalid:
            raise AotPlanError(f"invalid workflow {label}: {invalid}", code="VF_WORKFLOW_ENTRY")
    if block.nodes and not block.entries:
        raise AotPlanError("workflow block has nodes but no executable entry", code="VF_WORKFLOW_ENTRY")
    for route in block.routes:
        if route.source not in ids or route.target not in ids:
            raise AotPlanError(f"route '{route.source} -> {route.target}' is not a workflow route")
        if not route.schedule and not route.transfer:
            raise AotPlanError(f"route '{route.source} -> {route.target}' must schedule, transfer, or both")
