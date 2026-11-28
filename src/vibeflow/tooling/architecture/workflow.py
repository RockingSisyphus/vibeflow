"""One architecture projection for both checked Target representations."""
from dataclasses import dataclass, field
from collections.abc import Callable, Mapping
from vibeflow.core.contracts import providers_to_dicts, requirements_to_dicts
from vibeflow.core.flow import LOOP_DEFINITION_IDS, STATUS_PLANNED
from vibeflow.core.nodeset_dependencies import nodeset_call_target, reachable_nodeset_types
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.core.rules.models import plain
from vibeflow.core.rules.selection import resolve_node_selection, selection_data
from vibeflow.tooling.presentation.node_presentation import resolve_presentation
from .entries import entry_facts, workflow_operation_facts
from .graph_facts import execution_lock_data, graph_edge_facts, graph_summary


@dataclass(frozen=True)
class ArchitectureInputs:
    graph: object
    compiled: object
    target: str
    descriptor: Callable
    compile_graph: Callable
    node_definitions: Mapping
    node_types: Mapping
    resources: Mapping
    global_config: Mapping = field(default_factory=dict)
    health_classes: Mapping = field(default_factory=dict)
    extras: Mapping = field(default_factory=dict)
    operations: Mapping = field(default_factory=dict)
    edge_facts: Callable = graph_edge_facts


def configuration(values, source):
    return {"values": plain(values), "source": dict(source)}


def source_reference(graph):
    from pathlib import Path
    path = Path(graph.source_path) if graph.source_path else None
    if path is not None and path.is_absolute() and graph.root_path:
        path = path.relative_to(graph.root_path)
    return {"root_id": graph.root_id, "path": path.as_posix() if path else ""}


def graph_document(graph, compiled, *, descriptor, health_classes=None,
                   graph_lock_scope="root", source=None, edge_facts=graph_edge_facts):
    source = dict(source) if source is not None else source_reference(graph)
    records = []
    domains = compiled.execution_domains
    for node in graph.nodes:
        definition = descriptor(node.definition_id)
        target = nodeset_call_target(node)
        nodeset = graph.nodeset_types.get(target)
        planned = node.status == STATUS_PLANNED or getattr(nodeset, "status", "") == STATUS_PLANNED
        flow_kind = compiled.flow_kinds.get(node.id)
        node_type = node.resolved_type or getattr(definition, "type_descriptor", None)
        choice = resolve_node_selection(definition, node) if node_type is not None and nodeset is None else None
        invocation = ({"kind": "loop_body" if node.definition_id in LOOP_DEFINITION_IDS else "nodeset",
                       "target": target, "target_status": nodeset.status} if nodeset else None)
        native = ("loopNode" if node.definition_id in LOOP_DEFINITION_IDS else "nodesetNode") if nodeset else ""
        path = (node.id,)
        lock = domains.call_locks.get(path)
        records.append({
            "id": node.id, "definition_id": node.definition_id, "source": source,
            "role": {**node.metadata.to_dict(), "description_source": "call"},
            "flow_kind": flow_kind.value if flow_kind is not None else None,
            "node_type": node_type.id if node_type is not None and nodeset is None else None,
            "node_type_label": (node_type.display_name or node_type.id) if node_type is not None and nodeset is None else None,
            **({"rule_selection": choice.to_dict()} if choice is not None else {}),
            **({"rulesets": selection_data(nodeset.graph.rulesets)} if nodeset is not None else {}),
            "tags": list(getattr(definition, "tags", ())), "metadata": plain(getattr(definition, "metadata", {})),
            "presentation": resolve_presentation(definition, native_class=native,
                status_class="plannedNode" if planned else (health_classes or {}).get((id(graph), node.id), ""),
                call_style=node.style, node=node, compiled=compiled).to_dict(),
            "effect_scope": "unavailable" if planned else compiled.effect_scopes.get(node.id, "unconstrained"),
            "execution_lock": execution_lock_data(lock, root_scope=graph_lock_scope, declared=True),
            "effective_execution_lock": execution_lock_data(lock, root_scope=graph_lock_scope),
            "contains_global_state": path in domains.global_state_scopes, "status": node.status,
            "planned_behavior": effective_planned_behavior(node, nodeset).to_dict() if planned else None,
            "requires": requirements_to_dicts(node.requires), "provides": providers_to_dicts(node.provides),
            "contract_source": "planned_config" if node.status == STATUS_PLANNED else "system_config" if node.definition_id in LOOP_DEFINITION_IDS else "nodeset" if nodeset else "node_definition",
            "join_policy": node.join_policy, "loop": node.loop.to_dict() or None, "invokes": invocation,
            "config": {"call": configuration(node.params, source), "node_configs": configuration(node.node_config_overrides, source), "allow_config_override": node.allow_config_override},
        })
    return {"source": source, "rulesets": selection_data(graph.rulesets),
        "inputs": providers_to_dicts(graph.inputs), "outputs": requirements_to_dicts(graph.outputs),
        "max_steps": graph.max_steps, "entry_mode": graph.entry_mode,
        "execution_lock": execution_lock_data(domains.block_locks.get(()), root_scope=graph_lock_scope, declared=True),
        "contains_global_state": compiled.contains_global_state,
        **graph_summary(graph, compiled),
        "nodes": records, "edges": list(edge_facts(graph, compiled))}


def build_workflow_architecture(inputs):
    graph = inputs.graph
    def body(current, compiled, scope):
        return graph_document(current, compiled, descriptor=inputs.descriptor,
            health_classes=inputs.health_classes, graph_lock_scope=scope, edge_facts=inputs.edge_facts)
    workflow = {**entry_facts(graph, inputs.compiled), **body(graph, inputs.compiled, "root")}
    workflow["global_config"] = configuration(inputs.global_config, workflow["source"])
    definitions = {}
    reachable = reachable_nodeset_types(graph)
    for key, definition in sorted(graph.nodeset_types.items()):
        source = source_reference(definition)
        child = None
        if definition.graph.nodes:
            current, compiled = inputs.compile_graph(definition.graph)
            child = body(current, compiled, "block")
        definitions[key] = {"type_key": key, "source": source,
            "display_name": definition.display_name, "description": definition.description,
            "status": definition.status, "planned_behavior": definition.planned_behavior.to_dict() if definition.status == STATUS_PLANNED else None,
            "expand": definition.expand,
            "effect_scope": "unavailable" if definition.status == STATUS_PLANNED else "unconstrained",
            "rulesets": selection_data(definition.graph.rulesets), "reachable_from_workflow": key in reachable,
            "requires": requirements_to_dicts(definition.requires), "provides": providers_to_dicts(definition.provides),
            "global_config": configuration(definition.global_config, source), "body": child}
    operations = {path: {"actions": [{key: value for key, value in action.items() if key != "launch"}
                                    for action in actions]} for path, actions in inputs.operations.items()}
    for row in workflow["nodes"]:
        row["operations"] = operations.get((row["id"],), {}).get("actions", [])
    return {"project_target": inputs.target, "workflow": workflow, "nodeset_types": definitions,
        "node_definitions": plain(inputs.node_definitions), "node_types": plain(inputs.node_types),
        "resources": plain(inputs.resources), "workflow_operations": workflow_operation_facts(operations), **plain(inputs.extras)}
