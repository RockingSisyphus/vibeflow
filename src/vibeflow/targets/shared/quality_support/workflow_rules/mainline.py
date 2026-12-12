"""Mainline diagnostics for the workflow review Ruleset."""
from __future__ import annotations

from collections import Counter, deque
from typing import Mapping, Sequence

from vibeflow.core.algorithms import reachable_nodes
from vibeflow.core.conditions import EXCLUSIVE, PARALLEL, POSSIBLE
from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow import JOIN_POLICY_ALL, EdgeSpec
from vibeflow.core.readiness import incoming_routes


def mainline_findings(graph, compiled, *, owner="pipeline", call_path=()):
    dispatches = [(source, dispatch) for source, dispatch in compiled.dispatches.items() if not dispatch.exclusive]
    if not dispatches:
        return ()
    topology = compiled.flow_topology
    mainline_edges = compiled.schedule_edges
    findings = []
    schedule_outgoing = _outgoing(mainline_edges)
    nodes_by_name = {node.id: node for node in graph.nodes}
    predecessors = {name: {edge.source for edge in edges}
                    for name, edges in incoming_routes(mainline_edges).items()}
    joins = {name for name, sources in predecessors.items()
             if nodes_by_name[name].join_policy == JOIN_POLICY_ALL and len(sources) > 1}
    successors = {name: {edge.target for edge in schedule_outgoing.get(name, ())} for name in nodes_by_name}
    post = _postdominators(successors, predecessors)
    # A mandatory convergence and everything after it must equal the
    # intersection for the two branches. Reject ties (e.g. cycles).
    counts = Counter(post.values())
    explicit = {post[name] for name in joins if counts[post[name]] == 1}
    mainline_path = None
    for source, dispatch in dispatches:
        unjoined = {PARALLEL: [], POSSIBLE: []}
        for left, right, kind in dispatch.pairs:
            if kind != EXCLUSIVE and (post[left.target] & post[right.target]) not in explicit:
                unjoined[kind].append((left, right))
        for kind, pairs in unjoined.items():
            if not pairs:
                continue
            if mainline_path is None:
                mainline_path = _first_mainline_path(set(topology.entries), set(topology.exits), schedule_outgoing)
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
                rule_id, owner, related[0], message, attempted=kind, call_path=call_path,
                mainline_path=mainline_path,
                branch_nodes=sorted(reachable_nodes(targets, successors)), branch_edges=related,
                branch_pairs=pairs,
                suggested_fixes=[
                    "connect concurrently eligible routes to an explicit downstream all-join",
                    "use disjoint conditions when exactly one route should run",
                ],
            ))

    return tuple(findings)


def _postdominators(successors, predecessors):
    """Represent mandatory downstream nodes as bit sets, one bit per node."""
    positions = {name: i for i, name in enumerate(successors)}
    all_nodes = (1 << len(positions)) - 1
    post = dict.fromkeys(positions, all_nodes)
    pending = deque(name for name, children in successors.items() if not children)
    queued = set(pending)
    for name in pending:
        post[name] = 1 << positions[name]

    # Start at exits. Each smaller child set narrows its parents' intersection,
    # retaining each parent's own bit. Only changed sets propagate further.
    while pending:
        child = pending.popleft()
        queued.remove(child)
        for parent in predecessors.get(child, ()):
            narrowed = (post[parent] & post[child]) | (1 << positions[parent])
            if narrowed == post[parent]:
                continue
            post[parent] = narrowed
            if parent not in queued:
                queued.add(parent)
                pending.append(parent)
    return post


def _finding(
    rule_id: str,
    owner: str,
    edge: EdgeSpec,
    why_invalid: str,
    *,
    attempted: str,
    call_path: Sequence[str],
    mainline_path: Sequence[str],
    branch_nodes: Sequence[str],
    branch_edges: Sequence[EdgeSpec],
    suggested_fixes: Sequence[str],
    branch_pairs: Sequence[tuple[EdgeSpec, EdgeSpec]],
) -> HealthFinding:
    details = {
        "owner": owner,
        "call_path": call_path,
        "source": edge.source,
        "target": edge.target,
        "edge": edge.to_dict(),
        "edge_classification_attempted": attempted,
        "mainline_path": list(mainline_path),
        "branch_nodes": list(branch_nodes),
        "branch_edges": [item.to_dict() for item in branch_edges],
        "why_invalid": why_invalid,
        "suggested_fixes": list(suggested_fixes),
        "branch_pairs": [[left.to_dict(), right.to_dict()] for left, right in branch_pairs],
    }
    return HealthFinding(code=rule_id, severity="warning", object_type="edge",
        object_id=f"{edge.source}->{edge.target}", message=why_invalid, failure_layer="topology",
        suggested_fix_type="fix_config", details=details)


def _outgoing(edges: tuple[EdgeSpec, ...]) -> dict[str, tuple[EdgeSpec, ...]]:
    grouped: dict[str, list[EdgeSpec]] = {}
    for edge in edges:
        grouped.setdefault(edge.source, []).append(edge)
    return {key: tuple(value) for key, value in grouped.items()}


def _path_between(source: str, target: str, outgoing: Mapping[str, Sequence[EdgeSpec]]) -> list[str]:
    pending = deque([source])
    previous = {source: None}
    while pending:
        node = pending.popleft()
        for edge in outgoing.get(node, ()):
            if edge.target == target:
                path = [target]
                while node is not None:
                    path.append(node)
                    node = previous[node]
                return path[::-1]
            if edge.target not in previous:
                previous[edge.target] = node
                pending.append(edge.target)
    return []


def _first_mainline_path(starts: set[str], ends: set[str], outgoing: Mapping[str, Sequence[EdgeSpec]]) -> list[str]:
    for start in sorted(starts):
        for end in sorted(ends):
            path = _path_between(start, end, outgoing)
            if path:
                return path
    return sorted(starts)
