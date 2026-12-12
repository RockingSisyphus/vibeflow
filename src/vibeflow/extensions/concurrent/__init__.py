"""Shared declarations for the linked concurrent FlowKind."""

from vibeflow.core.compiler import GraphCompileError
from vibeflow.core.contracts import CARDINALITY_EXACTLY_ONE
from vibeflow.core.descriptors.contributions import ContributionBuilder
from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor
from vibeflow.core.descriptors.node_types import NodeTypeDescriptor
from vibeflow.core.flow import ENTRY_MODE_ASYNC, GraphConfigError, JOIN_POLICY_ALL
from vibeflow.core.flow_kinds import CompositeBinding, FlowCompiler, FlowExecution, FlowKindDescriptor, LinkedRelation
from vibeflow.core.readiness import incoming_routes, input_seed_nodes
from vibeflow.targets.shared.rule_support.plugin import BuiltinPlugin


MANAGES = EdgeTypeDescriptor("vibeflow.edge.concurrent_manages", "可管理任务", presentation={
    "line": {"stroke": "#2463a9", "width": 2, "dash": [6, 4], "arrow": "open"},
    "show_label": False, "routing": "right",
    "notes": ["外层并发回调可以查看、等待和取消这一路任务。"],
})


def bind_group(call, child, _descriptor):
    def invalid(message):
        raise GraphConfigError(f"node '{call.id}': {message}", "CONFIG.CONCURRENT.BODY")

    if call.link.kind != "nodeset":
        invalid("Concurrent requires a link to a Nodeset")
    body = child.graph
    nodes = {node.id: node for node in body.nodes}
    incoming, outgoing = ({name: set() for name in nodes} for _ in range(2))
    schedule = tuple(edge for edge in body.edges if edge.schedule)
    for edge in schedule:
        if edge.condition is not None or edge.optional_trigger:
            invalid("managed dispatch and settlement edges must be unconditional")
        incoming[edge.target].add(edge.source)
        outgoing[edge.source].add(edge.target)
    starts = [name for name, edges in incoming.items() if not edges]
    ends = [name for name, edges in outgoing.items() if not edges]
    if len(starts) != 1 or len(ends) != 1:
        invalid("the linked Nodeset needs one start and one end")
    start, end = starts[0], ends[0]
    tasks = tuple(name for name in nodes if name not in (start, end))
    if not tasks or any(incoming[name] != {start} or outgoing[name] != {end} for name in tasks):
        invalid("connect the start to each managed task and each task directly to the end")
    if len(incoming[end]) > 1 and nodes[end].join_policy != JOIN_POLICY_ALL:
        invalid("connect the start to each managed task and each task directly to the all-join end")
    if any(edge.transfer and edge.source in tasks and edge.target in tasks for edge in body.edges):
        invalid("managed tasks must be independent; put dependent steps inside one task Nodeset")
    available_at_end = set()
    if end in input_seed_nodes(nodes, incoming_routes(schedule), {start}):
        available_at_end.update(port.type for port in body.inputs if port.required)
    for edge in body.edges:
        if edge.source == start and edge.target == end and edge.condition is None and not edge.optional_transfer:
            available_at_end.update(port.type for port in nodes[start].provides if edge.transfers_output(port.key))
    if any(item.cardinality == CARDINALITY_EXACTLY_ONE and item.type not in available_at_end for item in nodes[end].requires):
        invalid("the all-join end must accept branches that settle without output")
    return CompositeBinding(options={"tasks": list(tasks)},
                            relations=tuple(LinkedRelation(MANAGES, (task,)) for task in tasks))


def plan_group(context):
    path = "/".join(context.path)
    if context.entry_mode != ENTRY_MODE_ASYNC:
        raise GraphCompileError(f"Concurrent call '{path}' requires an async workflow entry",
                                "CONFIG.CONCURRENT.ASYNC_REQUIRED")
    topology = context.linked_topology
    if topology is None or len(topology.entries) != 1 or len(topology.exits) != 1:
        raise GraphCompileError(f"Concurrent call '{path}' needs one executable start and one executable end",
                                "CONFIG.CONCURRENT.BODY")
    return FlowExecution()


def concurrent_plugin(source, runtime):
    builder = ContributionBuilder("vibeflow.flow_kind.concurrent", source=source)
    builder.add(FlowKindDescriptor("concurrent"))
    builder.add(MANAGES)
    builder.add(NodeTypeDescriptor("vibeflow.type.concurrent", display_name="Concurrent",
                                   flow_kind="concurrent", rulesets=("vibeflow.process",),
                                   presentation={"shape": "chamfer-rect"}))
    compiler = FlowCompiler(bind_composite=bind_group, plan_execution=plan_group,
                            composite_runtime=runtime)
    return BuiltinPlugin(builder.id, builder.finish(), {("flow_kind", "concurrent"): compiler}, source)
