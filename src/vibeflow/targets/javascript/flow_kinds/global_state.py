"""Plan and observe JavaScript nodes that may change shared state."""

from vibeflow.core.constants import TARGET_FEATURE_GLOBAL_STATE
from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.core.flow_kinds import FlowCompiler, FlowExecution
from vibeflow.targets.shared.flow_plugin import builtin_flow_plugin


def plan_execution(context):
    return FlowExecution(
        required_features=(TARGET_FEATURE_GLOBAL_STATE,),
        runtime=SourceLocator("package", __package__ + ":global_state.mjs", "globalStateScope"),
    )


def contributions():
    types = (("global_state", "Global State", "global_state", {"shape": "cloud"}),)
    return builtin_flow_plugin(__file__, "global_state", types, FlowCompiler(plan_execution=plan_execution))
