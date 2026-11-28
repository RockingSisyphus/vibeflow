from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from vibeflow.core.constants import FlowKind
from vibeflow.core.flow import GraphConfig, JOIN_POLICY_ALL, ResolvedEdge

EDGE_CLASS_MAINLINE = "mainline"
EDGE_CLASS_DATA_BYPASS = "data_bypass"


@dataclass(frozen=True)
class MainlineFinding:
    rule_id: str
    source: str
    target: str
    message: str
    details: Mapping[str, object]


def mainline_findings(graph, compiled, *, owner="pipeline"):
    return _mainline_findings(graph, compiled.edges, compiled.schedule_edges,
        tuple(edge for edge in compiled.edges if edge.transfer and not edge.schedule),
        flow_kinds=compiled.flow_kinds, owner=owner)


def _mainline_findings(
    graph: GraphConfig,
    sync_edges: tuple[ResolvedEdge, ...],
    mainline_edges: tuple[ResolvedEdge, ...],
    data_bypass_edges: tuple[ResolvedEdge, ...],
    *,
    flow_kinds: Mapping[str, FlowKind],
    owner: str,
) -> tuple[MainlineFinding, ...]:
    findings: list[MainlineFinding] = []
    schedule_outgoing = _outgoing(mainline_edges)
    schedule_incoming = _incoming(mainline_edges)
    starts = _start_nodes(graph, mainline_edges, flow_kinds)
    ends = _end_nodes(graph, mainline_edges, flow_kinds)
    can_reach_end = _reverse_reachable(ends, mainline_edges)
    reachable_from_start = _walk(starts, schedule_outgoing) | starts

    for edge in data_bypass_edges:
        if edge.target in starts:
            continue
        if edge.target in reachable_from_start and schedule_incoming.get(edge.target):
            continue
        path = _path_between(edge.source, edge.target, mainline_edges)
        findings.append(
            _finding(
                "GRAPH.MAINLINE.DATA_BYPASS_WITHOUT_MAINLINE_TRIGGER",
                owner,
                edge,
                "data bypass target has no independent mainline trigger",
                attempted=EDGE_CLASS_DATA_BYPASS,
                mainline_path=path,
                branch_nodes=[edge.target],
                branch_edges=[edge],
                suggested_fixes=[
                    f"add a mainline edge into '{edge.target}'",
                    f"remove edge {edge.source}->{edge.target} if the target should not run",
                    f"connect the work to an explicit downstream all-join",
                ],
            )
        )

    for node in graph.nodes:
        outgoing = schedule_outgoing.get(node.id, ())
        if len({edge.target for edge in outgoing}) <= 1:
            continue
        if flow_kinds.get(node.id) == FlowKind.DECISION:
            continue
        if _fanout_has_explicit_join(outgoing, schedule_outgoing, {item.id: item for item in graph.nodes}):
            continue
        branch_nodes = sorted({target for edge in outgoing for target in _walk({edge.target}, schedule_outgoing)} | {edge.target for edge in outgoing})
        findings.append(
            _finding(
                "GRAPH.MAINLINE.UNDECLARED_SYNC_FANOUT",
                owner,
                outgoing[0],
                f"node '{node.id}' dispatches multiple branches without an explicit downstream all-join",
                attempted=EDGE_CLASS_MAINLINE,
                mainline_path=_first_mainline_path(starts, ends, mainline_edges),
                branch_nodes=branch_nodes,
                branch_edges=list(outgoing),
                suggested_fixes=[
                    f"serialize the outgoing work after '{node.id}' into a single mainline chain",
                    "keep only shortcut/data-transfer edges when a downstream mainline path already exists",
                    "connect the work to an explicit downstream all-join",
                ],
            )
        )

    for edge in mainline_edges:
        if flow_kinds.get(edge.source) != FlowKind.DECISION:
            continue
        if edge.target in can_reach_end:
            continue
        findings.append(
            _finding(
                "GRAPH.MAINLINE.DECISION_BRANCH_DEAD_END",
                owner,
                edge,
                f"decision branch {edge.source}->{edge.target} cannot reach an end node",
                attempted=EDGE_CLASS_MAINLINE,
                mainline_path=_path_between(edge.target, next(iter(ends), edge.target), mainline_edges),
                branch_nodes=sorted(_walk({edge.target}, schedule_outgoing) | {edge.target}),
                branch_edges=[item for item in mainline_edges if item.source in _walk({edge.target}, schedule_outgoing) | {edge.target}],
                suggested_fixes=[
                    f"connect branch '{edge.when or edge.target}' back to a node that reaches an end terminal",
                    f"remove edge {edge.source}->{edge.target} if this branch is not used",
                    f"connect every branch to an explicit downstream all-join",
                ],
            )
        )

    for node in graph.nodes:
        if node.id in reachable_from_start:
            continue
        related = tuple(edge for edge in sync_edges if edge.source == node.id or edge.target == node.id)
        if not related:
            continue
        findings.append(
            _finding(
                "GRAPH.MAINLINE.AMBIGUOUS_SIDE_BRANCH",
                owner,
                related[0],
                f"sync node '{node.id}' is not covered by any inferred mainline path",
                attempted=EDGE_CLASS_MAINLINE,
                mainline_path=_first_mainline_path(starts, ends, mainline_edges),
                branch_nodes=[node.id],
                branch_edges=list(related),
                suggested_fixes=[
                    f"connect '{node.id}' into the synchronous mainline",
                    f"connect the work to an explicit downstream all-join",
                    "remove the side branch if it is only an unused data dependency sketch",
                ],
            )
        )
    return tuple(findings)


def _fanout_has_explicit_join(
    outgoing: Sequence[ResolvedEdge],
    schedule_outgoing: Mapping[str, Sequence[ResolvedEdge]],
    nodes_by_name: Mapping[str, object],
) -> bool:
    if len(outgoing) <= 1:
        return False
    # Every terminating branch path must pass the join. Mere reachability
    # would also accept a branch that bypasses it and reaches an early end.
    names = set(nodes_by_name)
    successors = {name: {edge.target for edge in schedule_outgoing.get(name, ())} for name in names}
    post = {name: ({name} if not successors[name] else set(names)) for name in names}
    changed = True
    while changed:
        changed = False
        for name in sorted(names):
            children = successors[name]
            value = {name} | (set.intersection(*(post[child] for child in children)) if children else set())
            if value != post[name]:
                post[name] = value
                changed = True
    common = set.intersection(*(post[edge.target] for edge in outgoing))
    # The first mandatory convergence must collect the branches. A later
    # one-input all marker cannot repair an earlier implicit merge.
    nearest = [name for name in common if common - {name} <= post[name]]
    if len(nearest) != 1:
        return False
    join = nearest[0]
    predecessors = {source for source, children in successors.items() if join in children}
    return len(predecessors) > 1 and getattr(nodes_by_name[join], "join_policy", "") == JOIN_POLICY_ALL


def _start_nodes(graph: GraphConfig, edges: tuple[ResolvedEdge, ...], flow_kinds: Mapping[str, FlowKind]) -> set[str]:
    incoming = _incoming(edges)
    starts = {
        node.id
        for node in graph.nodes
        if flow_kinds.get(node.id) == FlowKind.TERMINAL and not incoming.get(node.id)
    }
    if starts:
        return starts
    return {node.id for node in graph.nodes[:1]}


def _end_nodes(graph: GraphConfig, edges: tuple[ResolvedEdge, ...], flow_kinds: Mapping[str, FlowKind]) -> set[str]:
    outgoing = _outgoing(edges)
    ends = {
        node.id
        for node in graph.nodes
        if flow_kinds.get(node.id) == FlowKind.TERMINAL and not outgoing.get(node.id)
    }
    if ends:
        return ends
    return {graph.nodes[-1].id} if graph.nodes else set()


def _finding(
    rule_id: str,
    owner: str,
    edge: ResolvedEdge,
    why_invalid: str,
    *,
    attempted: str,
    mainline_path: Sequence[str],
    branch_nodes: Sequence[str],
    branch_edges: Sequence[ResolvedEdge],
    suggested_fixes: Sequence[str],
) -> MainlineFinding:
    details = {
        "owner": owner,
        "source": edge.source,
        "target": edge.target,
        "edge": edge.to_dict(),
        "edge_classification_attempted": attempted,
        "mainline_path": list(mainline_path),
        "branch_nodes": list(branch_nodes),
        "branch_edges": [item.to_dict() for item in branch_edges],
        "why_invalid": why_invalid,
        "suggested_fixes": list(suggested_fixes),
    }
    return MainlineFinding(rule_id=rule_id, source=edge.source, target=edge.target, message=why_invalid, details=details)


def _outgoing(edges: tuple[ResolvedEdge, ...]) -> dict[str, tuple[ResolvedEdge, ...]]:
    grouped: dict[str, list[ResolvedEdge]] = {}
    for edge in edges:
        grouped.setdefault(edge.source, []).append(edge)
    return {key: tuple(value) for key, value in grouped.items()}


def _incoming(edges: tuple[ResolvedEdge, ...]) -> dict[str, tuple[ResolvedEdge, ...]]:
    grouped: dict[str, list[ResolvedEdge]] = {}
    for edge in edges:
        grouped.setdefault(edge.target, []).append(edge)
    return {key: tuple(value) for key, value in grouped.items()}


def _walk(starts: set[str], outgoing: Mapping[str, Sequence[ResolvedEdge]]) -> set[str]:
    seen: set[str] = set()
    pending = list(starts)
    while pending:
        node = pending.pop(0)
        for edge in outgoing.get(node, ()):
            if edge.target in seen:
                continue
            seen.add(edge.target)
            pending.append(edge.target)
    return seen


def _reverse_reachable(ends: set[str], edges: tuple[ResolvedEdge, ...]) -> set[str]:
    incoming = _incoming(edges)
    seen: set[str] = set()
    pending = list(ends)
    while pending:
        node = pending.pop(0)
        for edge in incoming.get(node, ()):
            if edge.source in seen:
                continue
            seen.add(edge.source)
            pending.append(edge.source)
    return seen | ends


def _path_between(source: str, target: str, edges: tuple[ResolvedEdge, ...]) -> list[str]:
    outgoing = _outgoing(edges)
    pending: list[tuple[str, list[str]]] = [(source, [source])]
    seen = {source}
    while pending:
        node, path = pending.pop(0)
        for edge in outgoing.get(node, ()):
            if edge.target == target:
                return [*path, target]
            if edge.target in seen:
                continue
            seen.add(edge.target)
            pending.append((edge.target, [*path, edge.target]))
    return []


def _first_mainline_path(starts: set[str], ends: set[str], edges: tuple[ResolvedEdge, ...]) -> list[str]:
    for start in sorted(starts):
        for end in sorted(ends):
            path = _path_between(start, end, edges)
            if path:
                return path
    return sorted(starts)
