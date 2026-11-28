"""Resolve authored route roles before selecting or executing an entry."""

from collections import deque
from typing import Mapping, Sequence

from vibeflow.core.algorithms import strongly_connected_components
from vibeflow.core.constants import FlowKind
from vibeflow.core.flow import EdgeSpec, JOIN_POLICY_ALL, JOIN_POLICY_ANY_ACTIVE, ResolvedEdge


def resolve_edges(edges: tuple[EdgeSpec, ...], flow_kinds: Mapping[str, FlowKind]) -> tuple[ResolvedEdge, ...]:
    """Resolve every route once, preserving authored identity and order."""
    unique = tuple(dict.fromkeys(edges))
    unconditional = {
        edge for edge in unique
        if edge.schedule is not False and edge.condition is None
        and flow_kinds.get(edge.source) != FlowKind.DECISION
    }
    outgoing: dict[str, list[str]] = {}
    for edge in unique:
        if edge in unconditional:
            targets = outgoing.setdefault(edge.source, [])
            if edge.target not in targets:
                targets.append(edge.target)
    components = {
        node: index
        for index, group in enumerate(strongly_connected_components(outgoing))
        for node in group
    }
    resolved = []
    for edge in unique:
        transfer = edge.transfer is not False
        schedule = edge.schedule
        if schedule is None:
            # Reduce only shortcuts between components. Inside a component,
            # leave the cycle intact for Core's schedule cycle diagnostic.
            schedule = not (
                transfer and edge in unconditional
                and components[edge.source] != components[edge.target]
                and _has_indirect_path(edge.source, edge.target, outgoing)
            )
        resolved.append(ResolvedEdge(edge, schedule=schedule, transfer=transfer))
    return tuple(resolved)


def _has_indirect_path(source: str, target: str, outgoing: Mapping[str, Sequence[str]]) -> bool:
    pending = deque(node for node in outgoing[source] if node != target)
    seen = {source, *pending}
    while pending:
        for node in outgoing.get(pending.popleft(), ()):
            if node == target:
                return True
            if node not in seen:
                seen.add(node)
                pending.append(node)
    return False


def join_gate(policy, incoming, required_types, nodes):
    """Project resolved schedule routes into the predecessor tokens for a call."""
    if not incoming:
        return None, ()
    if policy in {JOIN_POLICY_ALL, JOIN_POLICY_ANY_ACTIVE}:
        selected = incoming
    else:
        conditional = [edge for edge in incoming if edge.condition is not None]
        selected = conditional if len(conditional) == len(incoming) else [
            edge for edge in conditional if not edge.transfer
            or not any(provider.type in required_types for provider in nodes[edge.source].provides)
        ]
        if not selected:
            return None, ()
        policy = JOIN_POLICY_ANY_ACTIVE
    pairs = tuple(dict.fromkeys((edge.source, edge.target) for edge in selected))
    return policy, pairs
