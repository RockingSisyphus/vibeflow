"""Versioned JSON for the authored configuration needed by a Python bundle."""
from __future__ import annotations

from vibeflow.core.contracts import (
    DataProvider, DataRequirement, PipelineInputSpec, PipelineOutputSpec,
    pipeline_inputs_to_dicts, pipeline_outputs_to_dicts, providers_to_dicts, requirements_to_dicts,
)
from vibeflow.core.descriptors.json_values import thaw_json
from vibeflow.core.flow import (
    EdgeSpec, ExecutionLockSpec, GraphConfig, LoopCarrySpec, LoopCollectSpec, LoopOutputSpec,
    LoopSpec, LoopStopWhenSpec, NodeCallSpec, NodeMetadata, NodeSimilarity, NodeStyle, NodesetTypeSpec,
)
from vibeflow.core.planned import PlannedBehavior
from vibeflow.core.rules.selection import selection_data
from vibeflow.core.workflows.entries import EntrySpec

def encode_native_graph(graph: GraphConfig, *, relocate):
    """Write the root and one copy of each authored Nodeset definition."""
    node_types = {}

    def node_record(node):
        resolved_type = node.resolved_type
        if resolved_type is not None and resolved_type.id not in node_types:
            node_types[resolved_type.id] = resolved_type.to_dict()
        return {
            "id": node.id, "definition": node.definition_id,
            "requires": requirements_to_dicts(node.requires), "provides": providers_to_dicts(node.provides),
            "config": thaw_json(node.params), "node_configs": thaw_json(node.node_config_overrides),
            "allow_config_override": node.allow_config_override,
            "metadata": node.metadata.to_dict(), "style": node.style.to_dict(), "similar_to": node.similar_to.to_dict(),
            "join_policy": node.join_policy, "loop": node.loop.to_dict(), "status": node.status,
            "node_type": node.node_type, "resolved_type": resolved_type.id if resolved_type is not None else None,
            "planned_behavior": node.planned_behavior.to_dict(),
            "workflow_operations": thaw_json(node.workflow_operations),
            "execution_lock": node.execution_lock.key if node.execution_lock is not None else None,
            "rulesets": selection_data(node.rulesets),
        }

    def graph_record(current):
        return {
            "nodes": [node_record(node) for node in current.nodes],
            "edges": [{"from": edge.source, "to": edge.target, "when": edge.when,
                       "schedule": edge.schedule, "transfer": edge.transfer} for edge in current.edges],
            "inputs": pipeline_inputs_to_dicts(current.inputs), "outputs": pipeline_outputs_to_dicts(current.outputs),
            "max_steps": current.max_steps, "entry_mode": current.entry_mode,
            "project_root": relocate(current.project_root),
            "root_id": current.root_id, "root_path": relocate(current.root_path),
            "source_path": relocate(current.source_path),
            "execution_lock": current.execution_lock.key if current.execution_lock is not None else None,
            "rulesets": selection_data(current.rulesets),
        }

    root = graph_record(graph)
    root["entries"] = {name: spec.to_dict() for name, spec in graph.entries.items()}
    root["default_entry"] = graph.default_entry
    definitions = {
        name: {
            "display_name": spec.display_name, "description": spec.description,
            "requires": requirements_to_dicts(spec.requires), "provides": providers_to_dicts(spec.provides),
            "pipeline": graph_record(spec.graph), "global_config": thaw_json(spec.global_config),
            "status": spec.status, "planned_behavior": spec.planned_behavior.to_dict(), "expand": spec.expand,
            "root_id": spec.root_id, "root_path": relocate(spec.root_path), "source_path": relocate(spec.source_path),
        }
        for name, spec in graph.nodeset_types.items()
    }
    return {"root": root, "nodeset_types": definitions}, node_types


def decode_native_graph(snapshot, *, relocate, node_types) -> GraphConfig:
    """Restore typed config for runtime rebinding with one shared definition table."""
    definitions: dict[str, NodesetTypeSpec] = {}

    def node_from_record(data):
        return NodeCallSpec(
            id=data["id"], definition_id=data["definition"],
            requires=tuple(DataRequirement(**item) for item in data["requires"]),
            provides=tuple(DataProvider(**item) for item in data["provides"]),
            params=data["config"], node_config_overrides=data["node_configs"],
            allow_config_override=data["allow_config_override"],
            metadata=NodeMetadata(**data["metadata"]), style=NodeStyle(**data["style"]),
            similar_to=NodeSimilarity(**data["similar_to"]), join_policy=data["join_policy"],
            loop=_loop(data["loop"]), status=data["status"], node_type=data["node_type"],
            resolved_type=node_types[data["resolved_type"]] if data["resolved_type"] is not None else None,
            planned_behavior=PlannedBehavior(**data["planned_behavior"]),
            workflow_operations=data["workflow_operations"], execution_lock=_lock(data["execution_lock"]),
            rulesets=data["rulesets"],
        )

    def graph_from_record(data, *, root=False):
        entries = {
            name: EntrySpec(item["start"], _inputs(item["inputs"]) if "inputs" in item else None,
                            _outputs(item["outputs"]) if "outputs" in item else None)
            for name, item in data["entries"].items()
        } if root else {}
        return GraphConfig(
            nodes=tuple(node_from_record(item) for item in data["nodes"]),
            edges=tuple(EdgeSpec(item["from"], item["to"], item["when"], schedule=item["schedule"], transfer=item["transfer"])
                        for item in data["edges"]),
            nodeset_types=definitions, inputs=_inputs(data["inputs"]), outputs=_outputs(data["outputs"]),
            max_steps=data["max_steps"], entry_mode=data["entry_mode"], project_root=relocate(data["project_root"]),
            root_id=data["root_id"], root_path=relocate(data["root_path"]), source_path=relocate(data["source_path"]),
            execution_lock=_lock(data["execution_lock"]), rulesets=data["rulesets"],
            entries=entries, default_entry=data["default_entry"] if root else "",
        )

    for name, data in snapshot["nodeset_types"].items():
        definitions[name] = NodesetTypeSpec(
            type_key=name, display_name=data["display_name"], description=data["description"],
            requires=tuple(DataRequirement(**item) for item in data["requires"]),
            provides=tuple(DataProvider(**item) for item in data["provides"]),
            graph=graph_from_record(data["pipeline"]), global_config=data["global_config"],
            status=data["status"], planned_behavior=PlannedBehavior(**data["planned_behavior"]),
            root_id=data["root_id"], root_path=relocate(data["root_path"]), source_path=relocate(data["source_path"]),
            expand=data["expand"],
        )
    return graph_from_record(snapshot["root"], root=True)


def _inputs(values):
    return tuple(PipelineInputSpec(**item) for item in values)


def _outputs(values):
    return tuple(PipelineOutputSpec(item["type"], item["cardinality"], item.get("display_name", ""), item.get("as", ""))
                 for item in values)


def _lock(key):
    return ExecutionLockSpec(key) if key is not None else None


def _loop(data):
    if not data:
        return LoopSpec()
    stop = data.get("stop_when", {})
    return LoopSpec(
        body=data["body"], max_iterations=data["max_iterations"], stop_after=data.get("stop_after", 0),
        stop_when=LoopStopWhenSpec(stop.get("from", ""), stop.get("equals", True)),
        carry=tuple(LoopCarrySpec(row["from"], row["as"], row["update"]) for row in data.get("carry", ())),
        collect=tuple(LoopCollectSpec(row["from"], row["as"], row.get("mode", "all")) for row in data.get("collect", ())),
        outputs=tuple(LoopOutputSpec(row["from"], row["as"]) for row in data.get("outputs", ())),
    )
