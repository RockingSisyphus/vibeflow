"""Project checked graph semantics for architecture and diagram consumers."""
from __future__ import annotations

from vibeflow.core.compiler import CompiledGraph, ExecutionLockBinding
from vibeflow.core.constants import FlowKind
from vibeflow.core.flow import GraphConfig


def graph_summary(graph: GraphConfig, compiled: CompiledGraph) -> dict[str, object]:
    nodes = [node.id for node in graph.nodes]
    incoming: dict[str, set[str]] = {node: set() for node in nodes}
    outgoing: dict[str, set[str]] = {node: set() for node in nodes}
    for edge in compiled.edges:
        outgoing.setdefault(edge.source, set()).add(edge.target)
        incoming.setdefault(edge.target, set()).add(edge.source)
    threshold = max(4, len(nodes) // 2)
    degrees = [(node, len(incoming[node]) + len(outgoing[node])) for node in nodes]
    hubs = sorted((item for item in degrees if item[1] >= threshold), key=lambda item: (-item[1], item[0]))
    return {
        "summary": {
            "nodes": len(nodes),
            "nodeset_types": len(graph.nodeset_types),
            "explicit_edges": len(graph.edges),
            "schedule_edges": len(compiled.schedule_edges),
            "transfer_edges": len(compiled.transfer_edges),
            "reported_edges": len(compiled.edges),
            "contains_global_state": compiled.contains_global_state,
        },
        "entry_nodes": [node for node in nodes if not incoming[node]],
        "terminal_nodes": [node for node in nodes if not outgoing[node]],
        "god_nodes": [{"node": node, "degree": degree} for node, degree in hubs],
    }


def graph_edge_facts(graph, compiled):
    nodes = {node.id: node for node in graph.nodes}
    requirements = {name: {item.type: item for item in node.requires} for name, node in nodes.items()}
    return tuple({
        **edge.to_dict(),
        "decision_branch": compiled.flow_kinds.get(edge.source) is FlowKind.DECISION,
        "transfers": [
            {"provider": item.to_dict(), "requirement": requirements[edge.target][item.type].to_dict()}
            for item in nodes[edge.source].provides if item.type in requirements[edge.target]
        ] if edge.transfer else [],
    } for edge in compiled.edges)


def execution_lock_data(lock: ExecutionLockBinding | None, *, root_scope: str = "root",
                        declared: bool = False) -> dict[str, object] | None:
    if lock is None or (declared and lock.inherited):
        return None
    payload = {"key": lock.key, "scope": root_scope if lock.scope == "root" else lock.scope}
    if declared:
        return payload
    return {**payload, "inherited": lock.inherited}


def execution_lock_label(lock):
    if lock is None:
        return ""
    scope = lock["scope"] + (", inherited" if lock["inherited"] else "")
    return f"{lock['key']} ({scope})"
