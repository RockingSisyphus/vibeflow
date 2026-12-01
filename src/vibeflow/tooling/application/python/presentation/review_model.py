from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Mapping

from vibeflow.core.flow_kinds import FlowKindDescriptor
from vibeflow.core.nodeset_dependencies import nodeset_call_target
from vibeflow.core.compiler import CompiledGraph
from vibeflow.core.flow import GraphConfig, NodeCallSpec, NodesetTypeSpec, STATUS_PLANNED

if TYPE_CHECKING:
    from vibeflow.targets.python.project.registry import NodeRegistry


def nodeset_for_node(graph: GraphConfig, node: NodeCallSpec) -> NodesetTypeSpec | None:
    return graph.nodeset_types.get(nodeset_call_target(node))


def node_flow_kind(node: NodeCallSpec, compiled: CompiledGraph) -> FlowKindDescriptor | None:
    return compiled.flow_kinds.get(node.id)


def node_review_effect_scope(graph: GraphConfig, node: NodeCallSpec, registry: NodeRegistry | None, *, compiled: CompiledGraph | None = None) -> str:
    """Report selected rule constraints separately from native execution identity."""

    nodeset = nodeset_for_node(graph, node)
    if node.status == STATUS_PLANNED or nodeset is not None and nodeset.status == STATUS_PLANNED:
        return "unavailable"
    if compiled is not None and node.id in compiled.effect_scopes:
        return compiled.effect_scopes[node.id]
    if nodeset is not None:
        return "unconstrained"
    if registry is not None and node.definition_id in registry.available():
        return registry.effect_scope(node.definition_id)
    return "unconstrained"


def node_review_metadata(graph: GraphConfig, node: NodeCallSpec, registry: NodeRegistry | None) -> dict[str, object]:
    return {
        "display_name": node.metadata.display_name,
        "description": node.metadata.description,
        "description_source": "call",
    }


def resources_payload(resources: object | None) -> Mapping[str, object]:
    if resources is None:
        return {}
    if hasattr(resources, "to_dict") and callable(getattr(resources, "to_dict")):
        payload = resources.to_dict()
    else:
        payload = resources
    return payload if isinstance(payload, Mapping) else {}


def display_source_path(source_path: str, root_path: str) -> str:
    if not source_path:
        return ""
    if not root_path:
        return Path(source_path).as_posix() if not Path(source_path).is_absolute() else ""
    try:
        return Path(source_path).resolve().relative_to(Path(root_path).resolve()).as_posix()
    except (OSError, ValueError):
        return ""


def source_reference(root_id: object = "", root_path: object = "", source_path: object = "") -> dict[str, str]:
    root_id_text = str(root_id or "").strip()
    root_path_text = str(root_path or "").strip()
    source_path_text = str(source_path or "").strip()
    payload: dict[str, str] = {}
    if root_id_text:
        payload["root_id"] = root_id_text
    relative = display_source_path(source_path_text, root_path_text)
    if relative:
        payload["path"] = relative
    return payload
