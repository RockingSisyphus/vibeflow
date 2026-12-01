"""Assemble a Target-provided FlowKind and its NodeTypes as a built-in Plugin."""

from vibeflow.core.descriptors.contributions import ContributionBuilder
from vibeflow.core.descriptors.node_types import NodeTypeDescriptor
from vibeflow.core.flow_kinds import FlowCompiler, FlowKindDescriptor
from vibeflow.targets.shared.rule_support.plugin import BuiltinPlugin


def builtin_flow_plugin(source, kind, node_types, compiler=None):
    builder = ContributionBuilder(f"vibeflow.flow_kind.{kind}", source=source)
    builder.add(FlowKindDescriptor(kind))
    for name, label, ruleset, presentation in node_types:
        builder.add(NodeTypeDescriptor(
            f"vibeflow.type.{name}", display_name=label, flow_kind=kind,
            rulesets=(f"vibeflow.{ruleset}",), presentation=presentation,
        ))
    return BuiltinPlugin(builder.id, builder.finish(), {("flow_kind", kind): compiler or FlowCompiler()}, source)
