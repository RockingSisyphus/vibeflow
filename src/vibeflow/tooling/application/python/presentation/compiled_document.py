"""Serialize checked compilation facts without loading a graph renderer."""
from typing import Mapping

from vibeflow.core.compiler import CompiledGraph, ExecutionLockBinding
from vibeflow.core.contracts import providers_to_dicts, requirements_to_dicts
from vibeflow.core.flow import GraphConfig, STATUS_PLANNED
from vibeflow.targets.python.runtime.helpers import planned_items
from vibeflow.core.rules.models import plain
from vibeflow.tooling.architecture.graph_facts import execution_lock_data
from .review_model import node_flow_kind
from vibeflow.core.flow_kinds import flow_kind_id
from vibeflow.core.constants import TARGET_FEATURE_GLOBAL_STATE
from .review_model import node_review_effect_scope, resources_payload


def compiled_graph_payload(graph: GraphConfig, compiled: CompiledGraph, *, resources: object | None = None,
                           planned=None) -> dict[str, object]:
    domains = compiled.execution_domains
    if planned is None:
        planned = planned_items(graph)
    payload: dict[str, object] = {
        "nodes": [
            {
                "id": node.id,
                "definition_id": node.definition_id,
                "requires": requirements_to_dicts(node.requires),
                "provides": providers_to_dicts(node.provides),
                "status": node.status,
                "planned_behavior": node.planned_behavior.to_dict(),
                "flow_kind": flow_kind_id(node_flow_kind(node, compiled)),
                "effect_scope": node_review_effect_scope(graph, node, None, compiled=compiled),

                "execution_lock": _declared_lock_key(domains.call_locks.get((node.id,))),
                "effective_execution_lock": execution_lock_data(domains.call_locks.get((node.id,)))
                    if domains.execution_checked((node.id,)) else None,
                **({"execution_checked": False} if not domains.execution_checked((node.id,)) else {}),
                "metadata": node.metadata.to_dict(),
                "style": node.style.to_dict(),
                "similar_to": node.similar_to.to_dict(),
                "root_id": graph.root_id,
                "root_path": graph.root_path,
                "source_path": graph.source_path,
            }
            for node in graph.nodes
        ],
        "edges": [edge.to_dict() for edge in compiled.edges],
        "providers": dict(compiled.providers),
        "entry_providers": {name: dict(providers) for name, providers in compiled.entry_providers.items()},
        "consumers": {key: list(values) for key, values in compiled.consumers.items()},
        "nodeset_types": sorted(graph.nodeset_types),
        "nodeset_sources": [
            {
                "type_key": nodeset.type_key,
                "root_id": nodeset.root_id,
                "root_path": nodeset.root_path,
                "source_path": nodeset.source_path,
            }
            for nodeset in sorted(graph.nodeset_types.values(), key=lambda item: item.type_key)
        ],
        "planned": list(planned),
        "production_ready": not planned,
        "execution_lock": _declared_lock_key(domains.block_locks.get(())),
        "contains_global_state": domains.feature_state(TARGET_FEATURE_GLOBAL_STATE),
    }
    if graph.root_id or graph.root_path or graph.source_path:
        payload["graph_source"] = {"root_id": graph.root_id, "root_path": graph.root_path, "source_path": graph.source_path}
    resource_payload = resources_payload(resources)
    if _resource_payload_has_planned(resource_payload):
        payload["production_ready"] = False
    if resource_payload:
        payload["resources"] = resource_payload
    return payload


def _declared_lock_key(lock: ExecutionLockBinding | None) -> dict[str, str] | None:
    return {"key": lock.key} if lock is not None and not lock.inherited else None


def _resource_payload_has_planned(
    payload: Mapping[str, object],
) -> bool:
    groups: list[object] = [
        payload.get("plugins", ()),

    ]
    base_lib = payload.get("base_lib", {})
    if isinstance(base_lib, Mapping):
        groups.append(base_lib.get("modules", ()))
    return any(
        isinstance(item, Mapping)
        and str(item.get("status", "implemented")) == STATUS_PLANNED
        for group in groups
        if isinstance(group, (list, tuple))
        for item in group
    )
