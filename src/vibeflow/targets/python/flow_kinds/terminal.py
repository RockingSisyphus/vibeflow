"""Resolve the executable boundaries contributed by terminal calls."""

from vibeflow.core.flow_kinds import FlowCompiler, FlowTopology
from vibeflow.targets.shared.flow_plugin import builtin_flow_plugin


def analyze_graph(context):
    nodes = {node.id for node in context.nodes}
    incoming = {edge.target for edge in context.schedule_edges}
    outgoing = {edge.source for edge in context.schedule_edges}
    return FlowTopology(frozenset(nodes - incoming), frozenset(nodes - outgoing))


def contributions():
    types = (("terminal", "Terminal", "process", {"shape": "stadium"}),)
    return builtin_flow_plugin(__file__, "terminal", types, FlowCompiler(analyze_graph=analyze_graph))
