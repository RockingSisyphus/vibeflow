"""Shared NodeType declarations and their application in a Workflow scope."""

from dataclasses import dataclass, field, fields, replace
from typing import Mapping

from vibeflow.core.constants import FlowKind
from vibeflow.core.descriptors.models import DescriptorModelError, NodeDescriptor, _required_text
from vibeflow.core.descriptors.presentation import normalize_presentation
from vibeflow.core.descriptors.json_values import thaw_json
from vibeflow.core.rules.selection import selection_refs, selection_data


@dataclass(frozen=True)
class NodeTypeDescriptor:
    id: str
    display_name: str = ""
    description: str = ""
    flow_kind: FlowKind = FlowKind.PROCESS
    rulesets: tuple = ()
    presentation: Mapping = field(default_factory=dict)

    def __post_init__(self):
        _required_text(self.id, field_name="node_type.id")
        if not isinstance(self.flow_kind, FlowKind):
            raise DescriptorModelError("node_type.flow_kind must be a FlowKind")
        object.__setattr__(self, "rulesets", selection_refs(self.rulesets, field_name="node_type.rulesets"))
        object.__setattr__(self, "presentation", normalize_presentation(self.presentation,
            field_name="node_type.presentation", allow_parallel_shape=True))

    def to_dict(self):
        return {"kind": "node_type", "id": self.id, "display_name": self.display_name,
                "description": self.description, "flow_kind": self.flow_kind.value,
                "rulesets": selection_data(self.rulesets),
                "presentation": thaw_json(self.presentation)}


@dataclass(frozen=True)
class ResolvedNodeDescriptor(NodeDescriptor):
    """Business definition with its type from the selected resource scope."""

    type_descriptor: NodeTypeDescriptor = field(kw_only=True)

    def __post_init__(self):
        super().__post_init__()
        if self.type_descriptor.id != self.node_type:
            raise DescriptorModelError(f"Node {self.id!r}: resolved NodeType must match node_type")
        validate_node_type(self, self.type_descriptor)

    @property
    def flow_kind(self) -> FlowKind:
        return self.type_descriptor.flow_kind


def resolve_node_type(node, node_types):
    node_type = node_types.get(node.node_type)
    if node_type is None:
        raise DescriptorModelError(f"Node '{node.id}' requires missing NodeType '{node.node_type}'")
    values = {item.name: getattr(node, item.name) for item in fields(NodeDescriptor)}
    return ResolvedNodeDescriptor(**values, type_descriptor=node_type)


def validate_node_type(node, node_type):
    from vibeflow.core.workflows.operations import require_workflow_operations

    try:
        require_workflow_operations(node_type.flow_kind, node.workflow_operations)
    except ValueError as exc:
        raise DescriptorModelError(f"Node {node.id!r}: {exc}") from exc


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
            return replace(node, resolved_type=node_type)
        except GraphConfigError as error:
            error.location = {"path": source, "field": "workflow_operations"}
            raise

    definitions = {}

    def bind_graph(current):
        return replace(current, nodes=tuple(bind(node, current.source_path) for node in current.nodes),
                       nodeset_types=definitions)

    for key, definition in graph.nodeset_types.items():
        definitions[key] = replace(definition, graph=bind_graph(definition.graph))
    return bind_graph(graph)
