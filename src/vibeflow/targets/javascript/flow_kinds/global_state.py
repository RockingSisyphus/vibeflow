"""Plan and observe JavaScript nodes that may change shared state."""

from vibeflow.core.constants import TARGET_FEATURE_GLOBAL_STATE
from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow_kinds import FlowCompiler, FlowExecution
from vibeflow.targets.shared.flow_plugin import builtin_flow_plugin


def plan_execution(context):
    path = ".".join(context.path)
    findings = () if context.lock_key is not None else (HealthFinding(
        code="GRAPH.EXECUTION_LOCK.GLOBAL_STATE_UNCOORDINATED",
        severity="warning", object_type="node", object_id=path, failure_layer="topology",
        message=f"global_state node '{path}' has no effective execution_lock and will run without coordination",
        details={
            "owner": context.owner, "node": path, "source": path, "target": "",
            "severity": "warning", "execution_lock": None,
            "suggested_fixes": [
                "declare execution_lock on the node or an enclosing scope when concurrent runs may conflict"
            ],
        },
    ),)
    return FlowExecution(
        required_features=(TARGET_FEATURE_GLOBAL_STATE,),
        runtime=SourceLocator("package", __package__ + ":global_state.mjs", "globalStateScope"),
        findings=findings,
    )


def contributions():
    types = (("global_state", "Global State", "global_state", {"shape": "cloud"}),)
    return builtin_flow_plugin(__file__, "global_state", types, FlowCompiler(plan_execution=plan_execution))
