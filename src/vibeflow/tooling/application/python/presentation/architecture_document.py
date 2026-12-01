from __future__ import annotations

from vibeflow.core.rules.models import plain

from pathlib import Path
from typing import Mapping

from vibeflow.core.compiler import CompiledGraph
from vibeflow.core.contracts import providers_to_dicts, requirements_to_dicts
from vibeflow.core.flow import GraphConfig, NodeCallSpec, STATUS_PLANNED
from vibeflow.core.flow_kinds import flow_kind_id
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.tooling.presentation.node_presentation import registry_descriptor, resolve_presentation
from vibeflow.tooling.application.python.presentation.helpers import compile_for_render
from vibeflow.tooling.application.python.presentation.review_model import (
    nodeset_for_node,
    node_review_metadata,
    resources_payload,
    source_reference,
)


def build_architecture_document(
    graph: GraphConfig,
    *,
    compiled: CompiledGraph | None = None,
    registry: object | None = None,
    resources: object | None = None,
    prepared=None,
) -> dict[str, object]:
    from vibeflow.tooling.application.python.presentation.prepared import prepare_python_presentation

    prepared = prepared or prepare_python_presentation(graph, compiled=compiled, registry=registry, resources=resources)
    return prepared.architecture()


def build_architecture_facts(prepared) -> dict[str, object]:
    graph, actual_compiled = prepared.graph, prepared.compiled
    registry, resources = prepared.registry, prepared.resources
    roots = _root_paths(graph)
    from vibeflow.tooling.architecture.workflow import ArchitectureInputs, build_workflow_architecture
    payload = build_workflow_architecture(ArchitectureInputs(
        graph=graph, compiled=actual_compiled, target="python",
        descriptor=lambda key: registry_descriptor(registry, key),
        compile_graph=prepared.graph_for,
        node_definitions=_node_definitions_document(graph, registry=registry, roots=roots),
        node_types=registry.prepared_resources.catalogs.node_types.to_dict() if getattr(registry, "prepared_resources", None) else {},
        workspace_path=prepared.workspace.path if prepared.workspace is not None else None,
        global_config=resources_payload(resources).get("global_config", {}),
        operations=prepared.operations, edge_facts=prepared.edge_facts_for))
    if getattr(registry, "prepared_resources", None) is not None and prepared.source_config_available:
        from vibeflow.tooling.architecture.resources import resource_architecture
        sources = prepared.source_context
        catalogs = registry.prepared_resources.catalogs
        payload["implementation_graph"] = resource_architecture(catalogs,project_root=graph.root_path,
            source_facts=prepared.implementation_sources,resource_use=getattr(resources, "resource_use", None),
            selected_nodes={item.definition_id for item in sources.nodes},
            findings=getattr(registry,"review_findings",()),
            roots={str(root_id):str(path) for path,root_id in registry.source_root_ids.items()})
    payload["call_effect_scopes"] = [{"call_path":list(path), "effect_scope":scope} for path,scope in sorted(getattr(registry,"call_effect_scopes",{}).items())]
    from vibeflow.tooling.presentation.portable_paths import portable_paths
    known_roots = {str(root_id):str(path) for path,root_id in getattr(registry,"source_root_ids",{}).items()}
    return portable_paths(payload, roots={**roots, **known_roots}, primary_root=graph.root_path)


def render_architecture_document(
    graph: GraphConfig,
    *,
    compiled: CompiledGraph | None = None,
    registry: object | None = None,
    resources: object | None = None,
    prepared=None,
) -> str:
    payload = build_architecture_document(graph, compiled=compiled, registry=registry, resources=resources, prepared=prepared)
    return render_architecture_payload(payload)


from vibeflow.tooling.architecture.documents import render_architecture_payload


def _node_definitions_document(
    graph: GraphConfig,
    *,
    registry: object | None,
    roots: Mapping[str, str],
) -> dict[str, object]:
    occurrences = _node_definition_occurrences(graph)
    return {
        node_id: _node_definition_document(node_id, nodes, registry=registry, roots=roots)
        for node_id, nodes in sorted(occurrences.items())
    }


def _node_definition_occurrences(graph: GraphConfig) -> dict[str, list[tuple[GraphConfig, NodeCallSpec]]]:
    occurrences: dict[str, list[tuple[GraphConfig, NodeCallSpec]]] = {}
    bodies = [graph, *(nodeset.graph for _, nodeset in sorted(graph.nodeset_types.items()))]
    for body in bodies:
        for node in body.nodes:
            if node.link is None and nodeset_for_node(body, node) is not None:
                continue
            occurrences.setdefault(node.definition_id, []).append((body, node))
    return occurrences


def _node_definition_document(
    node_id: str,
    occurrences: list[tuple[GraphConfig, NodeCallSpec]],
    *,
    registry: object | None,
    roots: Mapping[str, str],
) -> dict[str, object]:
    has_implemented_occurrence = any(node.status != STATUS_PLANNED for _, node in occurrences)
    descriptor = registry_descriptor(registry, node_id)
    if descriptor is None:
        owner, node = occurrences[0]
        metadata = node_review_metadata(owner, node, registry)
        return {
            "id": node_id,
            "source": source_reference(owner.root_id, owner.root_path, owner.source_path),
            "info": {
                "display_name": metadata["display_name"],
                "description": metadata["description"],
                "flow_kind": flow_kind_id(node.flow_kind),
                "effect_scope": "unconstrained" if has_implemented_occurrence else "unavailable",
            },
            "contract": None,
            "config": None,
        }
    return {
        "id": node_id,
        "node_type": descriptor.node_type,
        "source": _declared_python_source(registry, node_id, descriptor, roots=roots),
        "declaration": next((source_reference(root_id, root_path, registry.source_info(node_id).path)
                             for root_id, root_path in sorted(roots.items())
                             if source_reference(root_id, root_path, registry.source_info(node_id).path).get("path")), {}),
        "info": {**_node_info_document(descriptor), "effect_scope": registry.effect_scope(node_id) if has_implemented_occurrence else "unavailable"},
        "contract": _node_contract_document(descriptor.contract),
        "declared_presentation":dict(descriptor.presentation),
        "presentation": resolve_presentation(descriptor).to_dict(),
        "config": _node_config_document(registry, node_id),
    }


def _node_info_document(info: object) -> dict[str, object]:
    return {
        "display_name": str(getattr(info, "display_name", "") or ""),
        "description": str(getattr(info, "description", "") or ""),
        "version": str(getattr(info, "version", "") or ""),
        "flow_kind": flow_kind_id(getattr(info, "flow_kind", None)),
        "author": getattr(info, "author", None),
        "tags": list(getattr(info, "tags", ()) or ()),
        "external": bool(getattr(info, "external", False)),
    }


def _node_contract_document(contract: object) -> dict[str, object]:
    return {
        "requires": requirements_to_dicts(tuple(getattr(contract, "requires", ()) or ())),
        "provides": providers_to_dicts(tuple(getattr(contract, "provides", ()) or ())),
        "input_semantics": _snapshot(getattr(contract, "input_semantics", {}) or {}),
        "output_semantics": _snapshot(getattr(contract, "output_semantics", {}) or {}),
    }


def _node_config_document(registry: object, node_id: str) -> dict[str, object] | None:
    try:
        config_spec = registry.get_config_spec(node_id)
    except Exception:
        return None
    return _snapshot(config_spec.to_dict())


def _root_paths(graph: GraphConfig) -> dict[str, str]:
    roots: dict[str, str] = {}
    candidates = [(graph.root_id, graph.root_path), *((item.root_id, item.root_path) for item in graph.nodeset_types.values())]
    for root_id, root_path in candidates:
        if root_id and root_path:
            roots[str(root_id)] = str(root_path)
    return roots


def _declared_python_source(registry, node_id, descriptor, *, roots):
    location = getattr(registry, "source_locations", {}).get(node_id)
    if location is None:
        return {"implementations": [item.to_dict() for item in descriptor.implementations]}
    path, name, root_id, root = location
    context = getattr(registry, "source_context_snapshot", None)
    source = next((item for item in context.files if item.path == str(path)), None) if context else None
    symbol = context.symbol(str(path), name) if context else None
    module = source.module if source else ".".join(Path(path).relative_to(root).with_suffix("").parts).removesuffix(".__init__")
    payload = {"module": module, "class": name}
    for known_id, root_path in sorted(roots.items()):
        reference = source_reference(known_id, root_path, str(path))
        if reference.get("path"):
            payload.update(reference)
            break
    if symbol is not None:
        payload["line"] = symbol.line
    return payload


def _snapshot(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _snapshot(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_snapshot(item) for item in value]
    return value
