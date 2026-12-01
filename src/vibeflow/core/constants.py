"""Language-neutral constants shared by Core models and compilers."""

from __future__ import annotations


from enum import StrEnum


class FlowKind(StrEnum):
    """Public names for the built-in kinds. Plugins can declare other IDs."""

    PROCESS = "process"
    TERMINAL = "terminal"
    WORKFLOW = "workflow"
    GLOBAL_STATE = "global_state"


EFFECT_SCOPE_NONE = "none"
EFFECT_SCOPE_TRUSTED = "trusted"
EFFECT_SCOPE_GLOBAL_STATE = "global_state"

TARGET_FEATURE_GLOBAL_STATE = "global_state"
TARGET_FEATURE_NODE_FLOW_SCOPE = "node_flow_scope"
TARGET_FEATURE_EXECUTION_LOCKS = "execution_locks"

__all__ = [
    "FlowKind",
    "EFFECT_SCOPE_NONE",
    "EFFECT_SCOPE_GLOBAL_STATE",
    "EFFECT_SCOPE_TRUSTED",
    "TARGET_FEATURE_EXECUTION_LOCKS",
    "TARGET_FEATURE_GLOBAL_STATE",
    "TARGET_FEATURE_NODE_FLOW_SCOPE",
]
