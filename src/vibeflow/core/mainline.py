from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from vibeflow.core.conditions import EXCLUSIVE, PARALLEL, POSSIBLE
from vibeflow.core.flow import JOIN_POLICY_ALL, EdgeSpec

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
    topology = compiled.flow_topology
    sync_edges, mainline_edges = compiled.edges, compiled.schedule_edges
    data_bypass_edges = (edge for edge in compiled.transfer_edges if not edge.schedule)
    findings: list[MainlineFinding] = []
    schedule_outgoing = _outgoing(mainline_edges)
    schedule_incoming = _incoming(mainline_edges)
    starts, ends = set(topology.entries), set(topology.exits)
    reachable_from_start = _walk(starts, schedule_outgoing) | starts
    mainline_path = _first_mainline_path(starts, ends, mainline_edges)

    for edge in data_bypass_edges:
        if not starts or edge.target in starts:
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

    nodes_by_name = {node.id: node for node in graph.nodes}
    postdominators = None
    for source, dispatch in compiled.dispatches.items():
        if dispatch.exclusive:
            continue

        if postdominators is None:
            postdominators = _postdominators(schedule_outgoing, nodes_by_name)
        unjoined = {PARALLEL: [], POSSIBLE: []}
        for left, right, kind in dispatch.pairs:
            if kind != EXCLUSIVE and not _has_explicit_join(left, right, postdominators, schedule_incoming, nodes_by_name):
                unjoined[kind].append((left, right))
        for kind, pairs in unjoined.items():
            if not pairs:
                continue
            related = tuple(dict.fromkeys(edge for pair in pairs for edge in pair))
            targets = {edge.target for edge in related}
            rule_id = ("GRAPH.MAINLINE.UNDECLARED_SYNC_FANOUT" if kind == PARALLEL
                       else "GRAPH.MAINLINE.POSSIBLY_CONCURRENT_FANOUT")
            message = (
                f"node '{source}' dispatches routes that can trigger together without an explicit downstream all-join"
                if kind == PARALLEL else
                f"node '{source}' has scheduling conditions that may trigger together without an explicit downstream all-join"
            )
            findings.append(_finding(
                rule_id, owner, related[0], message, attempted=kind,
                mainline_path=mainline_path,
                branch_nodes=sorted(_walk(targets, schedule_outgoing) | targets), branch_edges=related,
                branch_pairs=pairs,
                suggested_fixes=[
                    "connect concurrently eligible routes to an explicit downstream all-join",
                    "use disjoint conditions when exactly one route should run",
                ],
            ))

    for node in graph.nodes:
        if not starts or node.id in reachable_from_start:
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
                mainline_path=mainline_path,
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


def _postdominators(schedule_outgoing, nodes_by_name):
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
    return post


def _has_explicit_join(left, right, post, incoming, nodes_by_name):
    common = post[left.target] & post[right.target]
    # The first mandatory convergence must collect the branches. A later
    # one-input all marker cannot repair an earlier implicit merge.
    nearest = [name for name in common if common - {name} <= post[name]]
    if len(nearest) != 1:
        return False
    join = nearest[0]
    predecessors = {edge.source for edge in incoming.get(join, ())}
    return len(predecessors) > 1 and getattr(nodes_by_name[join], "join_policy", "") == JOIN_POLICY_ALL


def _finding(
    rule_id: str,
    owner: str,
    edge: EdgeSpec,
    why_invalid: str,
    *,
    attempted: str,
    mainline_path: Sequence[str],
    branch_nodes: Sequence[str],
    branch_edges: Sequence[EdgeSpec],
    suggested_fixes: Sequence[str],
    branch_pairs: Sequence[tuple[EdgeSpec, EdgeSpec]] = (),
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
    if branch_pairs:
        details["branch_pairs"] = [[left.to_dict(), right.to_dict()] for left, right in branch_pairs]
    return MainlineFinding(rule_id=rule_id, source=edge.source, target=edge.target, message=why_invalid, details=details)


def _outgoing(edges: tuple[EdgeSpec, ...]) -> dict[str, tuple[EdgeSpec, ...]]:
    grouped: dict[str, list[EdgeSpec]] = {}
    for edge in edges:
        grouped.setdefault(edge.source, []).append(edge)
    return {key: tuple(value) for key, value in grouped.items()}


def _incoming(edges: tuple[EdgeSpec, ...]) -> dict[str, tuple[EdgeSpec, ...]]:
    grouped: dict[str, list[EdgeSpec]] = {}
    for edge in edges:
        grouped.setdefault(edge.target, []).append(edge)
    return {key: tuple(value) for key, value in grouped.items()}


def _walk(starts: set[str], outgoing: Mapping[str, Sequence[EdgeSpec]]) -> set[str]:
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


def _path_between(source: str, target: str, edges: tuple[EdgeSpec, ...]) -> list[str]:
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


def _first_mainline_path(starts: set[str], ends: set[str], edges: tuple[EdgeSpec, ...]) -> list[str]:
    for start in sorted(starts):
        for end in sorted(ends):
            path = _path_between(start, end, edges)
            if path:
                return path
    return sorted(starts)
