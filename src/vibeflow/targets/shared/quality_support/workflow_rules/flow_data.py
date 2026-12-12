from __future__ import annotations

from dataclasses import replace

from vibeflow.core.algorithms import reachable_nodes
from vibeflow.core.contracts import (
    CARDINALITY_EXACTLY_ONE,
    CARDINALITY_OPTIONAL_ONE,
)
from vibeflow.core.flow import STATUS_PLANNED
from vibeflow.core.readiness import initial_input_nodes
from vibeflow.targets.shared.quality_support.workflow_rules.helpers import _data_finding, _provider_source_details

def append_data_contract_warnings(
    graph,
    compiled,
    state,
    *,
    paths,
    owner: str = "pipeline",
) -> None:
    nodes_by_name = {node.id: node for node in graph.nodes}
    incoming = {node.id: [] for node in graph.nodes}
    outgoing = {node.id: [] for node in graph.nodes}
    for edge in compiled.transfer_edges:
        incoming.setdefault(edge.target, []).append(edge)
        outgoing.setdefault(edge.source, []).append(edge)
    condition_keys_by_source: dict[str, set[str]] = {node.id: set() for node in graph.nodes}
    for edge in compiled.edges:
        if edge.condition is not None:
            condition_keys_by_source.setdefault(edge.source, set()).add(edge.condition.key)
    initial = initial_input_nodes(graph, compiled)
    for node in graph.nodes:
        if node.status == STATUS_PLANNED:
            continue
        _append_input_findings(node, graph, compiled, nodes_by_name, incoming, state, initial, paths, owner=owner)
        _append_unconsumed_provider_warnings(node, graph, compiled, nodes_by_name, outgoing,
                                             condition_keys_by_source, state, owner=owner)
    _append_empty_transfer_warnings(compiled, nodes_by_name, state, owner=owner)


def _append_input_findings(node, graph, compiled, nodes_by_name, incoming, state, initial, paths, *, owner: str) -> None:
    routes = incoming.get(node.id, ())
    direct = [nodes_by_name[name] for name in sorted({edge.source for edge in routes}) if name in nodes_by_name]
    input_types = {item.type for item in graph.inputs} if node.id in initial else set()
    direct_source_details = _provider_source_details(direct)
    selected = {(parent.id, provider) for parent in direct for provider in parent.provides
                if any(edge.source == parent.id and edge.transfers_output(provider.key) for edge in routes)}
    direct_provider_types = sorted({provider.type for _, provider in selected})
    for requirement in node.requires:
        matches = sorted((source for source, provider in selected if provider.type == requirement.type))
        if requirement.type in input_types:
            matches.append("pipeline.input")
        base_details = {
            "owner": owner,
            "required_type": requirement.type,
            "required_cardinality": requirement.cardinality,
            "direct_sources": [source["node"] for source in direct_source_details],
            "direct_source_providers": direct_source_details,
            "available_provider_types": direct_provider_types,
            "entry_input_types": sorted(input_types),
        }
        if not matches:
            if requirement.cardinality == CARDINALITY_EXACTLY_ONE:
                state.errors.append(_data_finding(
                    "GRAPH.DATA.MISSING_DIRECT_PROVIDER", requirement.type,
                    f"node '{node.id}' requires type '{requirement.type}' but no incoming transfer or workflow input can deliver it",
                    node=node.id, severity="error", details={**base_details,
                        "transfer_incoming": [edge.to_dict() for edge in routes]},
                ))
            continue
        if requirement.cardinality in {CARDINALITY_EXACTLY_ONE, CARDINALITY_OPTIONAL_ONE} and len(matches) > 1:
            matched_sources = matches
            if paths.sources_exclusive(node.id, matched_sources):
                continue
            finding = _data_finding(
                "GRAPH.DATA.TYPE_CARDINALITY_AMBIGUOUS",
                requirement.type,
                f"node '{node.id}' requires type '{requirement.type}' with {requirement.cardinality} but {len(matches)} direct sources may provide it",
                node=node.id,
                details={**base_details, "matched_sources": matched_sources},
            )
            if _sources_are_cyclic_alternatives(node.id, matched_sources, compiled):
                state.warnings.append(finding)
            elif routes and all(edge.condition is None and not edge.optional_transfer for edge in routes):
                state.errors.append(replace(finding, severity="error"))
            else:
                state.warnings.append(finding)

def _append_unconsumed_provider_warnings(node, graph, compiled, nodes_by_name, outgoing, condition_keys_by_source, state, *, owner: str) -> None:
    routes = outgoing.get(node.id, ())
    downstream = [nodes_by_name[name] for name in sorted({edge.target for edge in routes}) if name in nodes_by_name]
    is_end = node.id in compiled.flow_topology.exits
    if is_end:
        return
    downstream_required_types = {
        child.id: sorted({requirement.type for requirement in child.requires})
        for child in downstream
    }
    exported_types = {output.type for output in graph.outputs}
    for provider in node.provides:
        if provider.key in condition_keys_by_source.get(node.id, set()):
            continue
        if provider.type in exported_types:
            continue
        if not any(edge.transfers_output(provider.key) and provider.type in downstream_required_types.get(edge.target, ())
                   for edge in routes):
            state.warnings.append(
                _data_finding(
                    "GRAPH.DATA.UNCONSUMED_PROVIDER",
                    provider.key,
                    f"node '{node.id}' provides key '{provider.key}' type '{provider.type}' but no direct downstream flow successor requires that type",
                    node=node.id,
                    details={
                        "owner": owner,
                        "provider_key": provider.key,
                        "provider_type": provider.type,
                        "downstream_nodes": sorted(downstream_required_types),
                        "downstream_required_types": downstream_required_types,
                        "pipeline_output_types": sorted(exported_types),
                    },
                )
            )

def _append_empty_transfer_warnings(compiled, nodes_by_name, state, *, owner):
    for edge in compiled.transfer_edges:
        if len(edge.produces) != 1:
            continue
        source, target = nodes_by_name.get(edge.source), nodes_by_name.get(edge.target)
        if source is None or target is None:
            continue
        deliverable = {port.type for port in source.provides if edge.transfers_output(port.key)}
        required = {port.type for port in target.requires}
        if deliverable.isdisjoint(required):
            state.warnings.append(_data_finding(
                "GRAPH.DATA.NO_PAYLOAD_BYPASS", f"{edge.source}->{edge.target}",
                f"transfer-only edge {edge.source}->{edge.target} cannot deliver any payload to its target",
                node=edge.target, details={"owner": owner, "source": edge.source, "target": edge.target,
                    "edge": edge.to_dict(), "source_provider_types": sorted(deliverable),
                    "target_required_types": sorted(required)},
            ))


def _sources_are_cyclic_alternatives(node_name: str, sources: list[str], compiled) -> bool:
    source_set = {source for source in sources if source != "pipeline.input"}
    if not source_set:
        return False
    outgoing: dict[str, list[str]] = {}
    for edge in compiled.edges:
        if edge.schedule or edge.transfer:
            outgoing.setdefault(edge.source, []).append(edge.target)
    reachable_from_node = reachable_nodes({node_name}, outgoing)
    return any(source in reachable_from_node and node_name in reachable_nodes({source}, outgoing) for source in source_set)


__all__ = ["append_data_contract_warnings"]
