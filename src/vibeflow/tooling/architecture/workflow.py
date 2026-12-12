"""One architecture projection for both checked Target representations."""
from dataclasses import dataclass, field
from collections.abc import Callable, Mapping
from pathlib import Path
from vibeflow.core.descriptors.catalogs import DescriptorCatalogs
from vibeflow.core.rules.selection.models import selection_data
from vibeflow.core.contracts import providers_to_dicts, requirements_to_dicts
from vibeflow.core.config.scope import ConfigScope, normalize_config_scope
from vibeflow.core.flow_kinds import flow_kind_id
from vibeflow.core.flow import STATUS_PLANNED
from vibeflow.core.graph_calls import graph_call_subjects
from vibeflow.core.nodeset_dependencies import nodeset_call_target, reachable_nodeset_types
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.core.rules.models import plain
from vibeflow.tooling.presentation.node_presentation import resolve_presentation
from .entries import call_path_key, entry_facts, workflow_operation_facts
from .graph_facts import contains_global_state, execution_lock_data, graph_edge_facts, graph_summary
from .edge_presentation import project_relations, relation_record
from .documents import workflow_details_command


@dataclass(frozen=True)
class ArchitectureInputs:
    graph: object
    compiled: object
    target: str
    descriptor: Callable
    compile_graph: Callable
    node_definitions: Mapping
    node_types: Mapping
    workspace: object | None = None
    global_config: ConfigScope | None = None
    health_classes: Mapping = field(default_factory=dict)
    operations: Mapping = field(default_factory=dict)
    catalogs: DescriptorCatalogs | None = None
    edge_facts: Callable = graph_edge_facts


def configuration(scope, source):
    return {"values": plain(normalize_config_scope(scope).to_config()), "source": dict(source)}


def source_reference(graph):
    path = Path(graph.source_path) if graph.source_path else None
    if path is not None and path.is_absolute() and graph.root_path:
        path = path.relative_to(graph.root_path)
    return {"root_id": graph.root_id, "path": path.as_posix() if path else ""}


def _execution_facts(compiled, path, *, root_scope="root"):
    domains = compiled.execution_domains
    checked = domains.execution_checked(path)
    return {
        "effective_execution_lock": execution_lock_data(domains.call_locks.get(path), root_scope=root_scope)
            if checked else None,
        "contains_global_state": contains_global_state(compiled, path),
        **({"execution_checked": False} if not checked else {}),
    }


def graph_document(graph, compiled, *, descriptor, entry_mode, health_classes=None,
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
        invocation_kind = node.link.kind if node.link is not None else "nodeset"
        invocation = ({"kind": invocation_kind,
                       "target": node.link.ref if node.link is not None else target, "target_status": nodeset.status} if nodeset else None)
        native = "nodesetNode" if nodeset and node.link is None else ""
        path = (node.id,)
        lock = domains.call_locks.get(path)
        records.append({
            "id": node.id, "definition_id": node.definition_id,
            "role": {**node.metadata.to_dict(), "description_source": "call"},
            "flow_kind": flow_kind_id(flow_kind),
            "node_type": node_type.id if node_type is not None else None,
            "node_type_label": (node_type.display_name or node_type.id) if node_type is not None else None,
            **({"link": node.link.to_dict()} if node.link is not None else {}),
            "tags": list(getattr(definition, "tags", ())), "metadata": plain(getattr(definition, "metadata", {})),
            "presentation": resolve_presentation(definition, native_class=native,
                status_class="plannedNode" if planned else (health_classes or {}).get((id(graph), node.id), ""),
                call_style=node.style, node=node, compiled=compiled).to_dict(),
            "effect_scope": "unavailable" if planned else compiled.effect_scopes.get(node.id, "unconstrained"),
            "execution_lock": execution_lock_data(lock, root_scope=graph_lock_scope, declared=True),
            **_execution_facts(compiled, path, root_scope=graph_lock_scope),
            "status": node.status,
            "planned_behavior": effective_planned_behavior(node, nodeset).to_dict() if planned else None,
            "requires": requirements_to_dicts(node.requires), "provides": providers_to_dicts(node.provides),
            "contract_source": "planned_config" if node.status == STATUS_PLANNED else "nodeset" if nodeset and node.link is None else "node_definition",
            "join_policy": node.join_policy, "invokes": invocation,
            "config": {"call": {"values": plain(node.params)}, "node_configs": {"values": plain(node.node_config_overrides)},
                "allow_config_override": node.allow_config_override},
        })
    return {"source": source,
        "inputs": providers_to_dicts(graph.inputs), "outputs": requirements_to_dicts(graph.outputs),
        "max_steps": graph.max_steps, "entry_mode": entry_mode,
        "execution_lock": execution_lock_data(domains.block_locks.get(()), root_scope=graph_lock_scope, declared=True),
        "contains_global_state": contains_global_state(compiled),
        **graph_summary(graph, compiled),
        "nodes": records, **edge_facts(graph, compiled)}


def build_workflow_architecture(inputs):
    graph = inputs.graph
    def body(current, compiled, scope):
        return graph_document(current, compiled, descriptor=inputs.descriptor, entry_mode=graph.entry_mode,
            health_classes=inputs.health_classes, graph_lock_scope=scope, edge_facts=inputs.edge_facts)
    workflow = {**entry_facts(graph, inputs.compiled), **body(graph, inputs.compiled, "root")}
    for entry in workflow["entries"].values():
        entry.update(graph_edge_facts(graph, inputs.compiled, active=frozenset(entry["nodes"])))
    workflow["global_config"] = configuration(inputs.global_config, workflow["source"])
    definitions, linked_nodes = {}, {}
    reachable = reachable_nodeset_types(graph)
    for key, definition in sorted(graph.nodeset_types.items()):
        if definition.graph.single_call:
            target, = definition.graph.nodes
            current, compiled = inputs.compile_graph(definition.graph)
            linked_nodes[target.definition_id] = body(current, compiled, "block")
            continue
        source = source_reference(definition)
        child = None
        if definition.graph.nodes:
            current, compiled = inputs.compile_graph(definition.graph)
            child = body(current, compiled, "block")
        definitions[key] = {"type_key": key, "source": source,
            "display_name": definition.display_name, "description": definition.description,
            "status": definition.status, "planned_behavior": definition.planned_behavior.to_dict() if definition.status == STATUS_PLANNED else None,
            "expand": definition.expand,
            "rulesets": selection_data(definition.graph.rulesets),
            "effect_scope": "unavailable" if definition.status == STATUS_PLANNED else "unconstrained",
            "reachable_from_workflow": key in reachable,
            "requires": requirements_to_dicts(definition.requires), "provides": providers_to_dicts(definition.provides),
            "global_config": configuration(definition.global_config, source), "body": child}
    operations = {path: {"actions": [{key: value for key, value in action.items() if key != "launch"}
                                    for action in actions]} for path, actions in inputs.operations.items()}
    bodies = [workflow, *linked_nodes.values(),
              *(definition["body"] for definition in definitions.values() if definition["body"] is not None)]
    used_types = {node["node_type"] for body in bodies for node in body["nodes"]}
    used_definitions = {node["definition_id"] for body in bodies for node in body["nodes"]}
    node_types = {key: {field: value for field, value in descriptor.items() if field != "rulesets"}
                  for key, descriptor in inputs.node_types.items() if key in used_types}
    payload = {"project_target": inputs.target, "workflow": workflow, "nodeset_types": definitions,
        "node_definitions": plain({key: definition for key, definition in inputs.node_definitions.items()
                                   if key in used_definitions}), "node_types": plain(node_types),
        "workflow_operations": workflow_operation_facts(operations)}
    if inputs.catalogs is not None:
        workflow_relations = project_relations(inputs.catalogs, "workflow", workflow=workflow["source"],
            operations=inputs.operations)
        if workflow_relations:
            payload["workflow_relations"] = workflow_relations
        if inputs.workspace is not None:
            workspace_relations = project_relations(inputs.catalogs, "workspace",
                roots=tuple((root.id, root.project_config) for root in inputs.workspace.roots))
            if workspace_relations:
                payload["workspace_relations"] = workspace_relations
    if linked_nodes:
        payload["linked_nodes"] = linked_nodes
    call_execution = {}
    relations = []
    for subject in graph_call_subjects(graph):
        if not subject.call_path:
            continue
        for node in subject.graph.nodes:
            path = (*subject.call_path, node.id)
            call_execution[call_path_key(path)] = _execution_facts(inputs.compiled, path)
        if subject.call is not None:
            for relation in subject.call.linked_relations:
                relations.append(relation_record(relation.edge_type, **{
                    "from": list(subject.call_path), "to": [*subject.call_path, *relation.target],
                }))
    if relations:
        payload["relations"] = relations
    if call_execution:
        payload["call_execution"] = call_execution
    if inputs.workspace is not None and graph.source_path:
        payload["details_command"] = workflow_details_command(Path(graph.source_path), inputs.workspace.path)
    return payload
