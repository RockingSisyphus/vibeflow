"""Resolve an authored link into the existing child-block structure."""
from dataclasses import dataclass, replace

from vibeflow.core.contract_resolution import resolve_call_contracts
from vibeflow.core.contracts import CARDINALITY_ALL, PipelineInputSpec, PipelineOutputSpec
from vibeflow.core.flow import GraphConfig, GraphConfigError, NodeCallSpec, NodeMetadata, NodesetTypeSpec


@dataclass(frozen=True)
class LinkInputContract:
    """Keys and value cardinalities for inputs supplied to a linked block."""

    keys: tuple[str, ...]
    multiple: tuple[str, ...]

    @classmethod
    def from_ports(cls, inputs, single_node_requirements=()):
        return cls(
            tuple(port.key for port in inputs),
            tuple(port.type for port in single_node_requirements if port.cardinality == CARDINALITY_ALL),
        )


def bind_call_links(graph, nodes):
    bodies = (graph, *(item.graph for item in graph.nodeset_types.values()))
    definitions = dict(graph.nodeset_types)
    for body in bodies:
        for call in body.nodes:
            link = call.link
            if link is None:
                continue
            if call.definition_id in graph.nodeset_types:
                _invalid(call, "a direct Nodeset invocation already has a child")
            if link.kind == "nodeset":
                if link.ref not in graph.nodeset_types:
                    _invalid(call, f"unknown Nodeset '{link.ref}'")
                continue
            descriptor = nodes.get(link.ref)
            if descriptor is None:
                _invalid(call, f"unknown Node '{link.ref}'")
            if descriptor.flow_kind.compiler.bind_composite is not None:
                _invalid(call, f"Node '{link.ref}' requires its own link; place the configured call inside a Nodeset")
            if link.block_key in graph.nodeset_types:
                _invalid(call, f"reserved child block key '{link.block_key}'")
            if link.block_key not in definitions:
                definitions[link.block_key] = _node_block(graph, definitions, link, descriptor)
    def bind(body):
        return replace(body, nodes=tuple(_bind_call(call, nodes, definitions) for call in body.nodes),
                       nodeset_types=definitions)

    for key, definition in graph.nodeset_types.items():
        definitions[key] = replace(definition, graph=bind(definition.graph))
    return bind(graph)


def _bind_call(call, nodes, definitions):
    descriptor = nodes.get(call.definition_id)
    kind = descriptor.flow_kind if descriptor is not None else None
    compiler = kind.compiler if kind is not None else None
    if call.link is not None and descriptor is not None and call.status != "planned":
        if not descriptor.link_adapter or not descriptor.implementations:
            _invalid(call, f"Node '{descriptor.id}' must declare a link adapter with link_inputs and link_outputs")
    if compiler is not None and compiler.bind_composite is not None:
        if call.link is None:
            _invalid(call, f"FlowKind '{kind.id}' requires a link")
        child = definitions[call.link.block_key]
        def implementation_contract(key):
            implementation = nodes.get(key)
            return implementation.contract if implementation is not None else None

        effective = replace(child.graph, nodes=resolve_call_contracts(child.graph.nodes, definitions, implementation_contract))
        binding = compiler.bind_composite(call, replace(child, graph=effective), descriptor)
        return replace(call, composite_options=binding.options, long_lived_endpoint=binding.long_lived_endpoint,
                       linked_relations=binding.relations)
    return call


def _node_block(graph, definitions, link, descriptor):
    label = descriptor.display_name or link.ref
    description = descriptor.description or label
    contract = descriptor.contract
    call = NodeCallSpec("body", link.ref, contract.requires, contract.provides,
                        metadata=NodeMetadata(label, description))
    body = GraphConfig(
        nodes=(call,), nodeset_types=definitions, single_call=call.id,
        project_root=graph.project_root, root_id=graph.root_id, root_path=graph.root_path,
        inputs=tuple(PipelineInputSpec(item.type, item.type, item.display_name,
                     required=item.cardinality == "exactly_one") for item in contract.requires),
        outputs=tuple(PipelineOutputSpec(item.type, "exactly_one", item.display_name, item.key)
                      for item in contract.provides),
    )
    return NodesetTypeSpec(link.block_key, label, description, contract.requires, contract.provides,
                           body, root_id=graph.root_id, root_path=graph.root_path)


def _invalid(call, detail):
    raise GraphConfigError(f"node '{call.id}'.link: {detail}", "CONFIG.LINK.INVALID")
