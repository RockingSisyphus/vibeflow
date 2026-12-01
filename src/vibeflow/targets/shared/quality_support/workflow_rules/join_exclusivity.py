from __future__ import annotations

from typing import Mapping, Sequence

from vibeflow.core.conditions import EXCLUSIVE, condition_overlap
from vibeflow.core.flow import EdgeSpec
from vibeflow.targets.shared.quality_support.workflow_rules.helpers import _data_finding


def append_all_join_mutual_exclusion_finding(
    node,
    schedule_incoming,
    transfer_incoming,
    schedule_edges,
    nodes_by_name,
    topology,
    state,
    *,
    owner: str,
) -> None:
    if len(schedule_incoming) < 2:
        return
    evidence = _mutually_exclusive_join_evidence(
        schedule_incoming,
        schedule_edges,
        nodes_by_name,
        topology,
    )
    if not evidence:
        return
    state.errors.append(
        _data_finding(
            "GRAPH.JOIN.ALL_BRANCHES_MUTUALLY_EXCLUSIVE",
            node.id,
            (
                f"node '{node.id}' declares join_policy='all', but at least two required schedule "
                "predecessors are controlled by mutually exclusive routes from the same node"
            ),
            node=node.id,
            severity="error",
            details={
                "owner": owner,
                "join_policy": node.join_policy,
                "required_types": sorted({requirement.type for requirement in node.requires}),
                "schedule_incoming": [_edge_summary(edge) for edge in schedule_incoming],
                "transfer_incoming": [_edge_summary(edge) for edge in transfer_incoming],
                "candidate_providers": [
                    {
                        "node": source.id,
                        "provides": [{"key": item.key, "type": item.type} for item in source.provides],
                    }
                    for source in (nodes_by_name.get(edge.source) for edge in transfer_incoming)
                    if source is not None
                ],
                "exclusive_branch_pairs": evidence,
                "suggestion": (
                    "Use the default any_active join for mutually exclusive alternatives, or merge each "
                    "decision alternative before an 'all' join that waits only for independently active branches."
                ),
            },
        )
    )


def _mutually_exclusive_join_evidence(schedule_incoming, schedule_edges, nodes_by_name, topology) -> list[dict[str, object]]:
    node_names = set(nodes_by_name)
    outgoing: dict[str, list[str]] = {name: [] for name in node_names}
    outgoing_edges: dict[str, list[object]] = {name: [] for name in node_names}
    incoming: dict[str, list[str]] = {name: [] for name in node_names}
    for edge in schedule_edges:
        if edge.source not in node_names or edge.target not in node_names:
            continue
        outgoing[edge.source].append(edge.target)
        outgoing_edges[edge.source].append(edge)
        incoming[edge.target].append(edge.source)

    starts = {
        name
        for name in node_names
        if name in topology.entries
    }
    dominators = _schedule_dominators(starts, incoming, outgoing)
    if not dominators:
        return []

    reachability = {name: _walk({name}, outgoing) for name in node_names}
    decision_nodes = sorted(
        name
        for name in node_names
        if any(edge.condition is not None for edge in outgoing_edges[name])
    )
    evidence: list[dict[str, object]] = []
    for left_index, left_edge in enumerate(schedule_incoming):
        for right_edge in schedule_incoming[left_index + 1 :]:
            left_source = str(left_edge.source)
            right_source = str(right_edge.source)
            if left_source == right_source:
                continue
            for decision in decision_nodes:
                if decision not in dominators.get(left_source, set()) or decision not in dominators.get(right_source, set()):
                    continue
                left_restriction = _decision_branch_restriction(
                    decision,
                    left_source,
                    outgoing_edges,
                    reachability,
                )
                right_restriction = _decision_branch_restriction(
                    decision,
                    right_source,
                    outgoing_edges,
                    reachability,
                )
                if left_restriction is None or right_restriction is None:
                    continue
                left_key, left_conditions = left_restriction
                right_key, right_conditions = right_restriction
                if left_key != right_key:
                    continue
                if not all(
                    condition_overlap(left.condition, right.condition) == EXCLUSIVE
                    for left in left_conditions
                    for right in right_conditions
                ):
                    continue
                evidence.append(
                    {
                        "decision": decision,
                        "condition_key": left_key,
                        "left_predecessor": left_source,
                        "right_predecessor": right_source,
                        "left_conditions": [_branch_condition_details(item) for item in left_conditions],
                        "right_conditions": [_branch_condition_details(item) for item in right_conditions],
                    }
                )
    return evidence


def _schedule_dominators(
    starts: set[str],
    incoming: Mapping[str, Sequence[str]],
    outgoing: Mapping[str, Sequence[str]],
) -> dict[str, set[str]]:
    if not starts:
        return {}
    reachable = _walk(starts, outgoing)
    dominators = {
        name: ({name} if name in starts else set(reachable))
        for name in reachable
    }
    changed = True
    while changed:
        changed = False
        for name in sorted(reachable - starts):
            predecessors = [source for source in incoming.get(name, ()) if source in reachable]
            if not predecessors:
                new_value = {name}
            else:
                shared = set(dominators[predecessors[0]])
                for predecessor in predecessors[1:]:
                    shared.intersection_update(dominators[predecessor])
                new_value = {name, *shared}
            if new_value != dominators[name]:
                dominators[name] = new_value
                changed = True
    return dominators


def _decision_branch_restriction(
    decision: str,
    source: str,
    outgoing_edges,
    reachability,
) -> tuple[str, tuple[EdgeSpec, ...]] | None:
    relevant = tuple(
        edge
        for edge in outgoing_edges.get(decision, ())
        if source in reachability.get(str(edge.target), set())
    )
    parsed = [edge.condition for edge in relevant]
    if any(item is None for item in parsed):
        return None
    keys = {item.key for item in parsed if item is not None}
    if len(keys) != 1:
        return None
    return next(iter(keys)), relevant


def _branch_condition_details(edge: EdgeSpec) -> dict[str, object]:
    condition = edge.condition
    return {
        "edge": _edge_summary(edge),
        "operator": condition.operator,
        "value": condition.literal,
    }


def _edge_summary(edge) -> dict[str, object]:
    return {
        "source": str(getattr(edge, "source", "")),
        "target": str(getattr(edge, "target", "")),
        "when": str(getattr(edge, "when", "")),
    }


def _walk(starts: set[str], adjacency: Mapping[str, Sequence[str]]) -> set[str]:
    seen = set(starts)
    queue = list(starts)
    while queue:
        node = queue.pop(0)
        for target in adjacency.get(node, ()):
            if target in seen:
                continue
            seen.add(target)
            queue.append(target)
    return seen


__all__ = ["append_all_join_mutual_exclusion_finding"]
