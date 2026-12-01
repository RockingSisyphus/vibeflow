"""The declaration contract for a node that performs Workflow operations."""

from vibeflow.core.flow_kinds import FlowCompiler, FlowNodeValidationError
from vibeflow.targets.shared.flow_plugin import builtin_flow_plugin


def validate_node(node):
    if not node.workflow_operations:
        raise FlowNodeValidationError(
            "Workflow NodeType requires at least one entry in workflow_operations",
            code="CONFIG.WORKFLOW_OPERATIONS.INVALID", field="workflow_operations",
        )


def contributions():
    types = (("workflow", "Workflow", "process", {"shape": "notch-rect"}),)
    return builtin_flow_plugin(__file__, "workflow", types, FlowCompiler(validate_node=validate_node))
