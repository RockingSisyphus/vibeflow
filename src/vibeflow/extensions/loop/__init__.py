"""Loop declarations shared by the two Target adapters."""
from collections.abc import Mapping

from vibeflow.core.descriptors.contributions import ContributionBuilder
from vibeflow.core.descriptors.models import RuleImplementationDescriptor, SourceLocator
from vibeflow.core.descriptors.node_types import NodeTypeDescriptor
from vibeflow.core.flow_kinds import CompositeBinding, FlowCompiler, FlowKindDescriptor
from vibeflow.core.findings import HealthFinding
from vibeflow.core.rules.models import RuleCall, RuleDescriptor, RuleResult, RulesetDescriptor
from vibeflow.targets.shared.rule_support.plugin import BuiltinPlugin


def _object(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _items(properties, required):
    return {"type": "array", "items": _object(properties, required)}


_name = {"type": "string", "minLength": 1}
_limit = {"type": "integer", "minimum": 1, "maximum": 9007199254740991}
LOOP_OPTIONS = _object({
    "max_iterations": {**_limit, "type": ["integer", "null"], "default": 1000},
    "stop_after": _limit,
    "stop_when": _object({"from": _name, "equals": {"type": "boolean", "default": True}}, ("from",)),
    "carry": _items({"from": _name, "as": _name, "update": _name}, ("from", "as", "update")),
    "collect": _items({"from": _name, "as": _name, "mode": {"type": "string", "const": "all"}}, ("from", "as")),
})


def bind_loop(_call, _child, descriptor):
    return CompositeBinding(options={"schema": LOOP_OPTIONS}, long_lived_endpoint=descriptor.metadata.get("long_lived_endpoint") is True)


def loop_plugin(source, runtime: SourceLocator):
    builder = ContributionBuilder("vibeflow.flow_kind.loop", source=source)
    rule_id = "vibeflow.loop.termination"
    builder.add(FlowKindDescriptor("loop"))
    builder.add(NodeTypeDescriptor("vibeflow.type.loop", display_name="Loop", flow_kind="loop",
                                   rulesets=("vibeflow.loop",), presentation={"shape": "trap-b"}))
    builder.add(RuleDescriptor(rule_id, display_name="Loop termination", implementations=(
        RuleImplementationDescriptor("python", SourceLocator("file", __file__, "check_termination")),
    )))
    builder.add(RulesetDescriptor("vibeflow.loop", calls=(RuleCall("termination", rule_id=rule_id),),
                                   entrypoints={"static": ("termination",), "run": ("termination",)}))
    compiler = FlowCompiler(bind_composite=bind_loop, composite_runtime=runtime)
    return BuiltinPlugin(builder.id, builder.finish(),
                         {("flow_kind", "loop"): compiler, ("rule", rule_id): check_termination}, source)


def check_termination(context, _inputs, _params):
    descriptor = context.subject.get("descriptor")
    metadata = descriptor.get("metadata", {}) if isinstance(descriptor, Mapping) else getattr(descriptor, "metadata", {})
    path = context.subject.get("call_path") or ()
    if not path or metadata.get("long_lived_endpoint") is not True:
        return RuleResult()
    return RuleResult(findings=(HealthFinding(code="CONFIG.LOOP.PERMANENT", severity="warning",
        object_type="node", object_id=path[-1], message="Loop is declared as a long-lived endpoint",
        failure_layer="config", details={"call_path": list(path)}),))
