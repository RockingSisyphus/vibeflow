"""Project checked graph semantics for architecture and diagram consumers."""
from __future__ import annotations

from json import dumps

from vibeflow.core.compiler import CompiledGraph, ExecutionLockBinding
from vibeflow.core.constants import TARGET_FEATURE_GLOBAL_STATE
from vibeflow.core.flow import GraphConfig
from vibeflow.core.dispatch import analyze_dispatches
from vibeflow.core.flow import JOIN_POLICY_ALL
from .edge_presentation import resolve_edge_presentation


def contains_global_state(compiled, path=()):
    if compiled.declaration_only:
        return None
    return compiled.execution_domains.feature_state(TARGET_FEATURE_GLOBAL_STATE, path)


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
            "nodeset_types": sum(not item.graph.single_call for item in graph.nodeset_types.values()),
            "explicit_edges": len(graph.edges),
            "schedule_edges": len(compiled.schedule_edges),
            "transfer_edges": len(compiled.transfer_edges),
            "reported_edges": len(compiled.edges),
            "contains_global_state": contains_global_state(compiled),
        },
        "entry_nodes": [node for node in nodes if node in compiled.flow_topology.entries],
        "terminal_nodes": [node for node in nodes if node in compiled.flow_topology.exits],
        "god_nodes": [{"node": node, "degree": degree} for node, degree in hubs],
    }


def graph_edge_facts(graph, compiled, *, active=None):
    nodes = {node.id: node for node in graph.nodes}
    edges = compiled.edges if active is None else tuple(
        edge for edge in compiled.edges if edge.source in active and edge.target in active)
    schedules = tuple(edge for edge in edges if edge.schedule)
    dispatches = compiled.dispatches if active is None else analyze_dispatches(schedules)
    incoming = {}
    for edge in schedules:
        incoming.setdefault(edge.target, set()).add(edge.source)
    records, outlets = [], {}
    for index, edge in enumerate(edges):
        source, target = nodes[edge.source], nodes[edge.target]
        dispatch = dispatches.get(edge.source)
        classification = dispatch.edge_kinds.get(edge) if dispatch else None
        join = edge.schedule and target.join_policy == JOIN_POLICY_ALL and len(incoming[edge.target]) > 1
        needs = {port.type: port for port in target.requires}
        matched = [(port, needs[port.type]) for port in source.provides
                   if port.type in needs and edge.transfers_output(port.key)]
        facts = {
            "conditional": edge.condition is not None, "dispatch": classification, "join": join,
            "condition": edge.condition.to_dict() if edge.condition is not None else None,
        }
        style = resolve_edge_presentation(edge.resolved_type, facts)
        outlet = style.pop("shared_outlet", None)
        label_style = style.pop("condition_label", None)
        condition_line = _condition_line(edge.condition_text) if style.pop("show_condition", False) else ""
        data_lines = _data_lines(matched, style.pop("data_limit", 0))
        lines = list(style.pop("lines", ()))
        branch_lines = ([style["label"]] if style.pop("branch_label", False) else []) + lines + data_lines
        if style.pop("show_label", False):
            lines.insert(0, style["label"])
        if condition_line:
            lines.append(condition_line)
            if label_style is not None:
                style["label_style"] = label_style
        records.append({**edge.to_dict(), "id": index, "dispatch": classification,
            "transfers": [{"provider": port.key, "requirement": need.type} for port, need in matched],
            "presentation": {**style, "lines": [*lines, *data_lines], "branch_lines": branch_lines}})
        if outlet and all(facts.get(name) == value for name, value in outlet.get("match", {}).items()):
            selected = [facts[name] for name in outlet.get("group_by", ())]
            key = (edge.source, dumps(selected, sort_keys=True), dumps(outlet, sort_keys=True))
            outlets.setdefault(key, (outlet, []))[1].append((index, condition_line))
    groups = _edge_groups(records, outlets)
    indices = {edge: index for index, edge in enumerate(edges)}
    pairs = [
        [indices[left], indices[right], relation]
        for dispatch in dispatches.values()
        for left, right, relation in dispatch.pairs
    ]
    return {"edges": records, "edge_groups": groups, "dispatch_pairs": pairs}


def _condition_line(text):
    return f"条件：{text}" if text else ""


def _data_lines(matched, limit):
    lines = [f"{port.display_name or port.key} → {need.display_name or need.type} [{port.type}]"
             for port, need in matched[:limit]]
    if limit and len(matched) > limit:
        lines.append(f"另有 {len(matched) - limit} 项数据契约")
    return lines


def _edge_groups(records, outlets):
    groups = []
    for (source, _, _), (style, members) in outlets.items():
        indices = [index for index, _ in members]
        if len({records[index]["to"] for index in indices}) < 2:
            continue
        first = records[indices[0]]
        common = all(records[index].get("condition") == first.get("condition") for index in indices)
        text = first["condition_text"] if common and style.get("show_condition") else ""
        line = _condition_line(text)
        for index, condition_line in members:
            presentation = records[index]["presentation"]
            if condition_line and not line:
                presentation["branch_lines"].insert(0, condition_line)
                if "label_style" in presentation:
                    presentation["branch_label_style"] = presentation["label_style"]
        groups.append({"from": source, "members": indices, "condition_text": text,
                       "presentation": {"label": style["label"], "line": style["line"],
                                        "label_style": style.get("condition_label", {}), "junction": style["junction"],
                                        "lines": [line] if line else [style["label"]]}})
    return groups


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
