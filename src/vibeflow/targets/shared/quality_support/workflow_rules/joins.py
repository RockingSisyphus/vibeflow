"""Scheduling join checks, separate from topology and payload checks."""
from itertools import combinations
from typing import Mapping
from vibeflow.core.flow import JOIN_POLICY_ALL
from vibeflow.targets.shared.quality_support.workflow_rules.helpers import _data_finding

def append_join_policy_health(graph, compiled, state, *, paths, owner: str = "pipeline") -> None:
    nodes_by_name = {node.id: node for node in graph.nodes}
    schedule_edges = tuple(compiled.schedule_edges)
    transfer_edges = tuple(compiled.transfer_edges)
    incoming_edges: dict[str, list[object]] = {node.id: [] for node in graph.nodes}
    transfer_incoming: dict[str, list[object]] = {node.id: [] for node in graph.nodes}
    for edge in schedule_edges:
        incoming_edges.setdefault(edge.target, []).append(edge)
    for edge in transfer_edges:
        transfer_incoming.setdefault(edge.target, []).append(edge)
    for node in graph.nodes:
        if node.join_policy == JOIN_POLICY_ALL:
            dispatch = compiled.dispatches.get(node.id)
            predecessors = {edge.source for edge in incoming_edges.get(node.id, ())}
            if len(predecessors) > 1 and dispatch is not None and not dispatch.exclusive:
                successors = {edge.target for edge in dispatch.edge_kinds}
                state.warnings.append(_data_finding(
                    "GRAPH.JOIN.FORK_CONFLICT", node.id,
                    f"node '{node.id}' collects multiple branches and dispatches another fanout in the same call",
                    node=node.id, details={"owner": owner,
                        "predecessors": sorted(predecessors), "successors": sorted(successors),
                        "suggestion": "Consider a separate dispatch node if the two stages are hard to distinguish."}))
            _append_all_join_edge_class_findings(
                node,
                incoming_edges.get(node.id, ()),
                transfer_incoming.get(node.id, ()),
                nodes_by_name,
                state,
                owner=owner,
            )
            _append_exclusive_all_join(
                node,
                incoming_edges.get(node.id, ()),
                transfer_incoming.get(node.id, ()),
                nodes_by_name,
                paths,
                state,
                owner=owner,
            )
            continue
        edges = incoming_edges.get(node.id, [])
        if not edges or not any(edge.when for edge in edges) or not any(not edge.when for edge in edges):
            continue
        for requirement in node.requires:
            unconditional = _incoming_sources_providing_type(edges, nodes_by_name, requirement.type, conditional=False)
            conditional = _incoming_sources_providing_type(edges, nodes_by_name, requirement.type, conditional=True)
            if not any(left != right for left in unconditional for right in conditional):
                continue
            relevant = [edge for edge in edges if edge.transfer and edge.source in {*unconditional, *conditional}]
            if all(left.source == right.source or paths.exclusive(left, right)
                   for left in relevant if left.when for right in relevant if not right.when):
                continue
            state.errors.append(
                _data_finding(
                    "GRAPH.JOIN.AMBIGUOUS_UNCONDITIONAL",
                    requirement.type,
                    f"node '{node.id}' mixes conditional and unconditional incoming providers for type '{requirement.type}', which can activate an any_active join before the selected branch is ready",
                    node=node.id,
                    severity="error",
                    details={
                        "join_policy": node.join_policy,
                        "owner": owner,
                        "required_type": requirement.type,
                        "unconditional_sources": unconditional,
                        "conditional_sources": conditional,
                        "suggestion": "Make the sources mutually conditional, set join_policy='all' when all inputs are required, or add an explicit merge/select node.",
                    },
                )
            )


def _incoming_details(node, schedule_incoming, transfer_incoming, nodes_by_name, owner):
    return {
        "owner": owner,
        "node": node.id,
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
    }


def _append_exclusive_all_join(node, schedule_incoming, transfer_incoming, nodes_by_name, paths, state, *, owner):
    arrivals = {}
    for edge in schedule_incoming:
        arrivals.setdefault(edge.source, []).append(edge)
    evidence = []
    for (left, left_routes), (right, right_routes) in combinations(arrivals.items(), 2):
        conflicts = paths.exclusion(left_routes, right_routes)
        if conflicts:
            evidence.append({
                "left_predecessor": left,
                "right_predecessor": right,
                "condition_pairs": [[_edge_summary(first), _edge_summary(second)] for first, second in conflicts],
            })
    if evidence:
        state.errors.append(_data_finding(
            "GRAPH.JOIN.ALL_BRANCHES_MUTUALLY_EXCLUSIVE", node.id,
            f"node '{node.id}' declares join_policy='all' but requires mutually exclusive scheduling arrivals",
            node=node.id, severity="error", details={
                **_incoming_details(node, schedule_incoming, transfer_incoming, nodes_by_name, owner),
                "exclusive_branch_pairs": evidence,
                "suggestion": "Use any_active for alternatives. Join parallel work within each alternative before merging.",
            },
        ))


def _append_all_join_edge_class_findings(node, schedule_incoming, transfer_incoming, nodes_by_name, state, *, owner: str) -> None:
    schedule_pairs = {edge.pair for edge in schedule_incoming}
    transfer_only = [edge for edge in transfer_incoming if edge.pair not in schedule_pairs]
    predecessor_count = len(schedule_pairs)
    if predecessor_count > 1 or (predecessor_count == 0 and not transfer_only):
        return
    base_details = {
        **_incoming_details(node, schedule_incoming, transfer_incoming, nodes_by_name, owner),
        "transfer_only_incoming": [_edge_summary(edge) for edge in transfer_only],
    }
    if predecessor_count < 2 and transfer_only:
        state.errors.append(
            _data_finding(
                "GRAPH.JOIN.ALL_DEPENDS_ON_TRANSFER_ONLY",
                node.id,
                (
                    f"node '{node.id}' declares join_policy='all', but only {predecessor_count} "
                    "incoming edge participates in scheduling; transfer-only edges never activate the join"
                ),
                node=node.id,
                severity="error",
                details={
                    **base_details,
                    "suggestion": (
                        "Keep join_policy='all' only for at least two real parallel schedule branches. "
                        "For a sequential chain, remove 'all' and keep payload shortcuts as valid data-bypass edges."
                    ),
                },
            )
        )
        return
    if predecessor_count == 1:
        state.warnings.append(
            _data_finding(
                "GRAPH.JOIN.REDUNDANT_ALL",
                node.id,
                f"node '{node.id}' has join_policy='all' but only one scheduling predecessor",
                node=node.id,
                details={
                    **base_details,
                    "suggestion": "Remove join_policy='all'. The default any_active join is sufficient for one scheduling predecessor.",
                },
            )
        )


def _incoming_sources_providing_type(edges: list[object], nodes_by_name: Mapping[str, object], data_type: str, *, conditional: bool) -> list[str]:
    sources: list[str] = []
    for edge in edges:
        if not edge.transfer or bool(edge.when) != conditional:
            continue
        source = nodes_by_name.get(edge.source)
        if source is None:
            continue
        if any(provider.type == data_type for provider in getattr(source, "provides", ())):
            sources.append(str(edge.source))
    return sorted(set(sources))

def _edge_summary(edge) -> dict[str, object]:
    return {
        "source": str(getattr(edge, "source", "")),
        "target": str(getattr(edge, "target", "")),
        "when": str(getattr(edge, "when", "")),
    }

