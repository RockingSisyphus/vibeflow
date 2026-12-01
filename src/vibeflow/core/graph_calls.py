"""Canonical call identities and configuration scopes, independent of Targets and Rules."""
from dataclasses import dataclass, field

from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow import STATUS_PLANNED
from vibeflow.core.nodeset_dependencies import nodeset_call_target
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.core.config.scope import normalize_config_scope, merge_config_scopes, child_invocation_scope


@dataclass(frozen=True)
class GraphCallSubject:
    owner: str
    graph: object
    call_path: tuple[str, ...] = ()
    call: object | None = None
    declaration_only: bool = False
    parent_path: tuple[str, ...] | None = None
    definition: object | None = None
    global_config: object | None = None
    overrides: object = field(default_factory=dict)
    available_nodeset_types: object = field(default_factory=dict)
    override_findings: tuple[HealthFinding, ...] = ()
    planned: bool = False


def graph_call_subjects(graph, *, global_config=None, node_config_overrides=None,
                        include_planned=False, include_planned_calls=False, path_graph=None):
    found = []

    def walk(current, inherited, prefix, active, config, authored, inherited_overrides,
             *, call=None, definition=None, planned=False):
        definitions = graph.nodeset_types if graph.selected_entry else {**inherited, **current.nodeset_types}
        path_context = current if prefix or path_graph is None else path_graph
        resolved, findings = _resolve_overrides(authored, path_context, definitions, prefix)
        for path, values in inherited_overrides.items():
            resolved[path] = {**resolved.get(path, {}), **values}
        local = {path[0]: values for path, values in resolved.items() if len(path) == 1}
        children = {}
        for path, values in resolved.items():
            if len(path) > 1:
                children.setdefault(path[0], {})[path[1:]] = values

        for node in current.nodes:
            if node.node_config_overrides and nodeset_call_target(node) not in definitions:
                findings.append(call_config_finding("NODESET.CONFIG.INVALID_PATH", (*prefix, node.id),
                    "node_configs requires a direct Nodeset call or a link to a Node or Nodeset"))
        found.append(GraphCallSubject("nodeset:" + definition.type_key if definition else "pipeline",
            current, prefix, call, parent_path=prefix[:-1] if prefix else None,
            definition=definition, global_config=config, overrides=local, available_nodeset_types=definitions,
            override_findings=tuple(findings), planned=planned))

        for node in current.nodes:
            if node.status == STATUS_PLANNED and not include_planned_calls:
                continue
            key = nodeset_call_target(node)
            child = definitions.get(key)
            if child is None or key in active:
                continue
            if not include_planned and (child.status == STATUS_PLANNED or effective_planned_behavior(node, child).kind == "python_stub"):
                continue
            child_config = merge_config_scopes(normalize_config_scope(child.global_config),
                child_invocation_scope(node, config, local.get(node.id, {})))
            walk(child.graph, definitions, (*prefix, node.id), (*active, key), child_config,
                 node.node_config_overrides, children.get(node.id, {}), call=node, definition=child,
                 planned=planned or node.status == STATUS_PLANNED or child.status == STATUS_PLANNED)

    walk(graph, {}, (), (), normalize_config_scope(global_config), node_config_overrides or {}, {})
    return tuple(found)


def _resolve_overrides(overrides, graph, definitions, prefix):
    resolved, findings = {}, []
    for spelling, values in overrides.items():
        paths = tuple(_matching_call_paths(spelling, graph, definitions))
        if len(paths) == 1:
            resolved[paths[0]] = values
        elif paths:
            findings.append(call_config_finding("NODESET.CONFIG.AMBIGUOUS_PATH", (*prefix, spelling),
                f"node_configs path matches more than one call: {spelling}",
                candidates=[list((*prefix, *path)) for path in paths]))
        else:
            findings.append(call_config_finding("NODESET.CONFIG.UNKNOWN_NODE", (*prefix, spelling),
                f"node_configs references an unknown call: {spelling}"))
    return resolved, findings


def _matching_call_paths(spelling, graph, inherited):
    definitions = {**inherited, **graph.nodeset_types}
    for node in graph.nodes:
        if spelling == node.id:
            yield (node.id,)
        elif spelling.startswith(node.id + ".") and (child := definitions.get(nodeset_call_target(node))) is not None:
            suffix = spelling[len(node.id) + 1:]
            for path in _matching_call_paths(suffix, child.graph, definitions):
                yield (node.id, *path)


def call_config_finding(code, path, message, **details):
    return HealthFinding(rule_id=code, severity="error", object_type="node", object_id=path[-1],
        failure_layer="config", message=message, suggested_fix_type="fix_config",
        details={**details, "call_path": list(path)})
