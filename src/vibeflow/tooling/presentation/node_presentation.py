"""One presentation cascade for both Targets and architecture documents."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from vibeflow.core.workflows.operations import node_operations
from vibeflow.tooling.presentation.style import SYSTEM_STYLE_COLORS, WORKFLOW_OPERATION_STYLES


@dataclass(frozen=True)
class EffectivePresentation:
    values: Mapping[str, str]
    sources: Mapping[str, str]
    planned: bool = False

    @property
    def shape(self) -> str:
        return self.values["shape"]

    def to_dict(self) -> dict[str, object]:
        return {"values": dict(self.values), "sources": dict(self.sources),
                "modifiers": {"planned": self.planned}}


def resolve_presentation(
    descriptor: object | None,
    *,
    native_class: str = "",
    status_class: str = "",
    call_style: object | None = None,
    resource_kind: str = "node",
    node: object | None = None,
    compiled: object | None = None,
) -> EffectivePresentation:
    """Apply the declared type, graph and operation facts, and explicit styles."""
    native_class = native_class or ("externalDependency" if _get(descriptor, "external", False) else "defaultNode")
    native = SYSTEM_STYLE_COLORS[native_class]
    native_shape = {"loopNode": "trap-b", "nodesetNode": "fr-rect"}.get(native_class, "rect")
    values = {"fill": native.fill, "stroke": native.stroke, "text": native.text, "shape": native_shape}
    sources = dict.fromkeys(values, "native")
    operations = {item["operation"] for item in node_operations(node, descriptor)}
    primary_operations = operations - {"wait"}
    visible_operations = primary_operations or operations
    operation = next(iter(visible_operations)) if len(visible_operations) == 1 else "multiple" if operations else ""
    if operation in WORKFLOW_OPERATION_STYLES:
        values.update(WORKFLOW_OPERATION_STYLES[operation])
        sources.update(dict.fromkeys(WORKFLOW_OPERATION_STYLES[operation], "workflow 操作 · " + operation))

    def apply(presentation: object, origin: str) -> None:
        if hasattr(presentation, "to_dict"):
            presentation = presentation.to_dict()
        if isinstance(presentation, Mapping):
            for key, value in presentation.items():
                if value:
                    values[str(key)] = str(value)
                    sources[str(key)] = origin

    if resource_kind != "node":
        values["shape"] = "fr-rect" if resource_kind == "base_lib" else "hex"
    if resource_kind == "node" and native_class not in {"loopNode", "nodesetNode"}:
        node_type = getattr(node, "resolved_type", None) or getattr(descriptor, "type_descriptor", None)
        if node_type is not None:
            type_style = dict(node_type.presentation)
            parallel_shape = type_style.pop("parallel_shape", None)
            apply(type_style, "node_type")
            if parallel_shape and _parallel_call(node, compiled):
                apply({"shape": parallel_shape}, "node_type.parallel_shape")
    apply(_get(descriptor, "presentation", {}) if not getattr(node, "resolved_type", None) else {}, resource_kind)
    if status_class in SYSTEM_STYLE_COLORS:
        status = SYSTEM_STYLE_COLORS[status_class]
        apply({"fill": status.fill, "stroke": status.stroke, "text": status.text}, "status")
    apply(call_style, "call")
    return EffectivePresentation(MappingProxyType(values), MappingProxyType(sources), status_class == "plannedNode")


def _parallel_call(node: object | None, compiled: object | None) -> bool:
    """A visual role derived solely from ordinary resolved scheduling edges."""
    if node is None or compiled is None:
        return False
    name = _get(node, "id", "")
    edges = compiled.schedule_edges
    outgoing = {edge.target for edge in edges if edge.source == name}
    incoming = {edge.source for edge in edges if edge.target == name}
    return len(outgoing) > 1 or (_get(node, "join_policy", "") == "all" and len(incoming) > 1)


def registry_descriptor(registry: object | None, definition_id: str) -> object | None:
    method = getattr(registry, "descriptor", None)
    if callable(method):
        try:
            return method(definition_id)
        except (KeyError, ValueError):
            return None
    return None


def _get(value: object, key: str, default: object) -> object:
    return value.get(key, default) if isinstance(value, Mapping) else getattr(value, key, default)
