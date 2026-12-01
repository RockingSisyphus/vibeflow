"""Shared NodeType declarations and their application in a Workflow scope."""

from dataclasses import dataclass, field, fields, replace
from typing import Mapping

from vibeflow.core.flow_kinds import DEFAULT_FLOW_KIND, FlowKindDescriptor
from vibeflow.core.descriptors.models import DescriptorModelError, NodeDescriptor, _required_text
from vibeflow.core.descriptors.presentation import normalize_presentation
from vibeflow.core.descriptors.json_values import thaw_json
from vibeflow.core.rules.selection import selection_refs, selection_data


@dataclass(frozen=True)
class NodeTypeDescriptor:
    id: str
    display_name: str = ""
    description: str = ""
    flow_kind: str = DEFAULT_FLOW_KIND
    rulesets: tuple = ()
    presentation: Mapping = field(default_factory=dict)

    def __post_init__(self):
        _required_text(self.id, field_name="node_type.id")
        object.__setattr__(self, "flow_kind", _required_text(self.flow_kind, field_name="node_type.flow_kind"))
        object.__setattr__(self, "rulesets", selection_refs(self.rulesets, field_name="node_type.rulesets"))
        object.__setattr__(self, "presentation", normalize_presentation(self.presentation,
            field_name="node_type.presentation", allow_parallel_shape=True))

    def to_dict(self):
        return {"kind": "node_type", "id": self.id, "display_name": self.display_name,
                "description": self.description, "flow_kind": self.flow_kind,
                "rulesets": selection_data(self.rulesets),
                "presentation": thaw_json(self.presentation)}


@dataclass(frozen=True)
class ResolvedNodeTypeDescriptor(NodeTypeDescriptor):
    behavior: FlowKindDescriptor = field(kw_only=True)

    def __post_init__(self):
        super().__post_init__()
        if self.behavior.id != self.flow_kind:
            raise DescriptorModelError(f"NodeType '{self.id}' resolved a different flow_kind")


def resolve_flow_kind(node_type, flow_kinds):
    behavior = flow_kinds.get(node_type.flow_kind)
    if behavior is None:
        raise DescriptorModelError(
            f"NodeType '{node_type.id}' requires missing FlowKind '{node_type.flow_kind}'"
        )
    values = {item.name: getattr(node_type, item.name) for item in fields(NodeTypeDescriptor)}
    return ResolvedNodeTypeDescriptor(**values, behavior=behavior)


@dataclass(frozen=True)
class ResolvedNodeDescriptor(NodeDescriptor):
    """Business definition with its type from the selected resource scope."""

    type_descriptor: ResolvedNodeTypeDescriptor = field(kw_only=True)

    def __post_init__(self):
        super().__post_init__()
        if self.type_descriptor.id != self.node_type:
            raise DescriptorModelError(f"Node {self.id!r}: resolved NodeType must match node_type")
        validate_node_type(self, self.type_descriptor)

    @property
    def flow_kind(self) -> FlowKindDescriptor:
        return self.type_descriptor.behavior


def resolve_node_type(node, node_types):
    node_type = node_types.get(node.node_type)
    if node_type is None:
        raise DescriptorModelError(f"Node '{node.id}' requires missing NodeType '{node.node_type}'")
    values = {item.name: getattr(node, item.name) for item in fields(NodeDescriptor)}
    return ResolvedNodeDescriptor(**values, type_descriptor=node_type)


def validate_node_type(node, node_type):
    validate = node_type.behavior.compiler.validate_node
    if validate is not None:
        try:
            validate(node)
        except ValueError as exc:
            error = DescriptorModelError(f"Node {node.id!r}: {exc}")
            error.code = getattr(exc, "code", "DESCRIPTOR.INVALID")
            error.field = getattr(exc, "field", "node_type")
            raise error from exc


def resolve_planned_types(graph, node_types):
    """Bind planned leaf declarations and preserve the shared Nodeset scope."""
    from vibeflow.core.flow import GraphConfigError
    def bind(node, source):
        if not node.node_type:
            return node
        node_type = node_types.get(node.node_type)
        if node_type is None:
            error = GraphConfigError(f"Planned Node {node.id!r} requires missing NodeType '{node.node_type}'",
                                     "DESCRIPTOR.INVALID")
            error.location = {"path": source, "field": "node_type"}
            raise error
        try:
            validate_node_type(node, node_type)
            return replace(node, resolved_type=node_type)
        except DescriptorModelError as exc:
            error = GraphConfigError(str(exc), exc.code)
            error.location = {"path": source, "field": exc.field}
            raise error from exc

    definitions = {}

    def bind_graph(current):
        return replace(current, nodes=tuple(bind(node, current.source_path) for node in current.nodes),
                       nodeset_types=definitions)

    for key, definition in graph.nodeset_types.items():
        definitions[key] = replace(definition, graph=bind_graph(definition.graph))
    return bind_graph(graph)
