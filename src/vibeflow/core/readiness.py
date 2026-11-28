"""Call prerequisites shared by graph checks and both targets."""

from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from vibeflow.core.algorithms import strongly_connected_components
from vibeflow.core.constants import FlowKind
from vibeflow.core.contracts import CARDINALITY_EXACTLY_ONE
from vibeflow.core.edge_roles import join_gate
from vibeflow.core.flow import JOIN_POLICY_ALL, STATUS_PLANNED


def incoming_routes(routes):
    incoming = defaultdict(list)
    for route in routes:
        incoming[route.target].append(route)
    return incoming


def input_seed_nodes(nodes, schedule_incoming, starts):
    empty_starts = {name for name in starts if not nodes[name].requires and not nodes[name].provides}
    return {
        name for name, node in nodes.items() if node.requires and (
            not schedule_incoming.get(name)
            or any(route.source in empty_starts for route in schedule_incoming[name])
        )
    }


@dataclass(frozen=True)
class CallReadiness:
    seed_from_inputs: bool
    policy: str | None
    tokens: tuple[tuple[str, str], ...]


def call_readiness(nodes, schedule_incoming, starts):
    seeded = input_seed_nodes(nodes, schedule_incoming, starts)
    return {
        name: CallReadiness(
            name in seeded,
            *join_gate(
                node.join_policy, schedule_incoming.get(name, ()),
                {item.type for item in node.requires}, nodes,
            ),
        )
        for name, node in nodes.items()
    }


def initial_input_nodes(graph, compiled):
    nodes = {node.id: node for node in graph.nodes}
    incoming = incoming_routes(compiled.schedule_edges)
    starts = _starts(compiled.flow_kinds, incoming)
    return input_seed_nodes(nodes, incoming, starts)


def mixed_dependency_cycles(graph, compiled):
    """Prove deadlocks under optimistic choices of routes and input providers."""
    if not any(not edge.schedule for edge in compiled.edges) or not any(not edge.transfer for edge in compiled.edges):
        return ()
    nodes = {node.id: node for node in graph.nodes}
    scheduled = incoming_routes(edge for edge in compiled.schedule_edges if edge.source in nodes and edge.target in nodes)
    starts = _starts(compiled.flow_kinds, scheduled)
    readiness = call_readiness(nodes, scheduled, starts)
    input_types = {item.type for item in graph.inputs}
    transfers = defaultdict(lambda: defaultdict(set))
    for edge in compiled.transfer_edges:
        if edge.source not in nodes or edge.target not in nodes:
            continue
        for provider in nodes[edge.source].provides:
            transfers[edge.target][provider.type].add(edge.source)

    # A call needs one source from each prerequisite group. A group can
    # represent an OR trigger, one all-join predecessor or a required input.
    groups: dict[str, list[tuple[str, set[str]]]] = {}
    for name, node in nodes.items():
        if node.status == STATUS_PLANNED:
            groups[name] = []
            continue
        required = {req.type for req in node.requires if req.cardinality == CARDINALITY_EXACTLY_ONE}
        routes = scheduled[name]
        check = readiness[name]
        predecessors = {source for source, _ in check.tokens} if check.tokens else {edge.source for edge in routes}
        gates = ([("", {source}) for source in sorted(predecessors)] if check.policy == JOIN_POLICY_ALL
                 else [("", predecessors)] if predecessors else [])
        data = [(kind, transfers[name][kind]) for kind in sorted(required)
                if not (check.seed_from_inputs and kind in input_types) and transfers[name].get(kind)]
        groups[name] = gates + data

    unresolved = _unresolved_groups(groups)
    adjacency = {name: sorted({source for _, sources in remaining for source in sources})
                 for name, remaining in unresolved.items()}
    cycles = []
    for group in strongly_connected_components(adjacency):
        if len(group) < 2:
            continue
        members = set(group)
        dependencies = [
            {"node": name, "predecessor": source, "role": "transfer" if kind else "schedule",
             **({"type": kind} if kind else {})}
            for name in sorted(members)
            for kind, sources in unresolved[name]
            for source in sorted(sources & members)
        ]
        if {item["role"] for item in dependencies} == {"schedule", "transfer"}:
            cycles.append({"members": sorted(members), "dependencies": dependencies})
    return tuple(cycles)


def _starts(flow_kinds, incoming):
    return {name for name, kind in flow_kinds.items() if kind is FlowKind.TERMINAL and not incoming.get(name)}


def _unresolved_groups(groups: Mapping[str, Sequence[tuple[str, set[str]]]]):
    waiting = {name: set(range(len(items))) for name, items in groups.items()}
    dependents = defaultdict(list)
    for name, items in groups.items():
        for index, (_, sources) in enumerate(items):
            for source in sources:
                dependents[source].append((name, index))
    ready = deque(name for name, pending in waiting.items() if not pending)
    while ready:
        for name, index in dependents[ready.popleft()]:
            pending = waiting[name]
            if index in pending:
                pending.remove(index)
                if not pending:
                    ready.append(name)
    return {name: [groups[name][index] for index in sorted(pending)]
            for name, pending in waiting.items() if pending}
