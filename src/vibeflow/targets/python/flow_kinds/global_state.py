"""Plan and observe Python nodes that affect process-wide state."""

from contextlib import contextmanager
from dataclasses import dataclass, field

from vibeflow.core.constants import TARGET_FEATURE_GLOBAL_STATE
from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.core.flow_kinds import FlowCompiler, FlowExecution
from vibeflow.targets.shared.flow_plugin import builtin_flow_plugin


def plan_execution(context):
    return FlowExecution(
        required_features=(TARGET_FEATURE_GLOBAL_STATE,),
        runtime=SourceLocator("module", __name__, "scope"),
    )


def contributions():
    types = (("global_state", "Global State", "global_state", {"shape": "cloud"}),)
    return builtin_flow_plugin(__file__, "global_state", types, FlowCompiler(plan_execution=plan_execution))


@dataclass
class _State:
    nodes: list[str] = field(default_factory=list)


def _report_failure(context, failure):
    state = context.state.get(__name__)
    if state is None or not state.nodes:
        return
    context.emit(
        "global_state_may_have_changed", context.node, "global_state", failure=failure, boundary=True,
        details={**context.lease_details(), "nodes": list(state.nodes)},
    )


@contextmanager
def scope(context):
    context.emit("global_state_enter", context.node, context.definition_id,
                 details=context.lease_details(), boundary=True)
    state = context.state.setdefault(__name__, _State())
    state.nodes.append(context.path)
    context.on_failure(__name__, _report_failure)
    failed = True
    try:
        yield
        failed = False
    finally:
        context.emit("global_state_exit", context.node, context.definition_id,
                     details={**context.lease_details(), "failed": failed}, boundary=True)
