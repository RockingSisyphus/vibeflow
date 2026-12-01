"""Resolve definition contracts independently of compiling any one graph."""

from dataclasses import dataclass, field, replace

from vibeflow.core.flow import STATUS_PLANNED, GraphConfig, NodesetTypeSpec
from vibeflow.core.models import ImplementationFacts


@dataclass
class _ResolvedDefinitions:
    definitions: dict[str, NodesetTypeSpec] = field(default_factory=dict)
    bodies: dict[int, GraphConfig] = field(default_factory=dict)


class EffectiveGraphs:
    """Share a resolved Nodeset table within one operation and contract scope."""

    def __init__(self) -> None:
        self._sources = {}
        self._resolved = {}

    def bind(self, graph: GraphConfig, facts: ImplementationFacts) -> GraphConfig:
        implementations = {fact.definition_id: fact for fact in facts.nodes}
        source = graph.nodeset_types
        if not source:
            return _bind_graph(graph, source, implementations)

        source_id = id(source)
        if source_id not in self._sources:
            self._sources[source_id] = source, _implementation_ids(source)
        _, ids = self._sources[source_id]
        # Contracts include display labels, which port equality intentionally ignores.
        # Completion, effect scope and source location are topology/Target facts.
        signature = tuple((key, _port_values(implementations[key].requires),
                           _port_values(implementations[key].provides))
                          for key in ids if key in implementations)
        key = source_id, signature
        if key not in self._resolved:
            resolved = _ResolvedDefinitions()
            for name, definition in source.items():
                body = _bind_graph(definition.graph, resolved.definitions, implementations,
                                   declarations=source)
                resolved.definitions[name] = replace(definition, graph=body)
                resolved.bodies[id(definition.graph)] = body
                resolved.bodies[id(body)] = body
            self._resolved[key] = resolved
            # Compiling a body of the resolved table must reuse the same objects.
            self._sources[id(resolved.definitions)] = resolved.definitions, ids
            self._resolved[id(resolved.definitions), signature] = resolved
        table = self._resolved[key]
        if id(graph) in table.bodies:
            return table.bodies[id(graph)]
        return _bind_graph(graph, table.definitions, implementations)


def _implementation_ids(definitions):
    return tuple(sorted({node.definition_id for definition in definitions.values()
        for node in definition.graph.nodes if node.status != STATUS_PLANNED
        and node.definition_id not in definitions}))


def _port_values(ports):
    return tuple(tuple(port.to_dict().items()) for port in ports)


def _bind_graph(graph, definitions, implementations, *, declarations=None):
    declarations = definitions if declarations is None else declarations
    nodes = resolve_call_contracts(graph.nodes, declarations, implementations.get)
    return replace(graph, nodes=nodes, nodeset_types=definitions)


def resolve_call_contracts(nodes, declarations, implementation_contract):
    """Read actual ports from a Nodeset declaration or a business Node contract."""
    resolved = []
    for node in nodes:
        if node.status != STATUS_PLANNED:
            contract = declarations.get(node.definition_id) or implementation_contract(node.definition_id)
            if contract is not None:
                node = replace(node, requires=tuple(contract.requires), provides=tuple(contract.provides))
        resolved.append(node)
    return tuple(resolved)
