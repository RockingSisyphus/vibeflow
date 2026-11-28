from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass, field, replace
from functools import cached_property

from vibeflow.core.algorithms import strongly_connected_components
from vibeflow.core.constants import (
    FlowKind,
    TARGET_FEATURE_EXECUTION_LOCKS,
    TARGET_FEATURE_GLOBAL_STATE,
)
from vibeflow.core.contracts import provider_keys
from vibeflow.core.contract_resolution import EffectiveGraphs
from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow import (
    LOOP_DEFINITION_IDS,
    STATUS_PLANNED,
    EdgeSpec,
    ExecutionLockSpec,
    ResolvedEdge,
    GraphConfig,
    NodeCallSpec,
    NodesetTypeSpec,
)
from vibeflow.core.edge_roles import resolve_edges
from vibeflow.core.nodeset_dependencies import nodeset_call_target
from vibeflow.core.readiness import mixed_dependency_cycles
from vibeflow.core.models import (
    CoreCompilation,
    CoreCompileRequest,
    ImplementationFact,
    ImplementationFacts,
    TargetFeatureSet,
    ValidatedWorkflow,
)
from vibeflow.core.workflows.entries import CompiledEntry, entry_memberships, project_entry_config


@dataclass(frozen=True)
class ExecutionLockBinding:
    key: str
    scope: str
    inherited: bool = False


def inherit_execution_lock(
    declared: ExecutionLockBinding | None, enclosing: ExecutionLockBinding | None,
) -> ExecutionLockBinding | None:
    if declared is not None and not declared.inherited:
        return declared
    if enclosing is not None and not enclosing.inherited:
        return replace(enclosing, inherited=True)
    return enclosing


@dataclass(frozen=True)
class ExecutionDomains:
    """Checked locks and ambient-state calls, indexed by invocation path."""

    block_locks: Mapping[tuple[str, ...], ExecutionLockBinding] = field(default_factory=dict)
    call_locks: Mapping[tuple[str, ...], ExecutionLockBinding] = field(default_factory=dict)
    global_state_paths: tuple[tuple[str, ...], ...] = ()

    @cached_property
    def global_state_scopes(self) -> frozenset[tuple[str, ...]]:
        return frozenset(path[:length] for path in self.global_state_paths for length in range(len(path) + 1))

    def select(self, active: Set[str]) -> ExecutionDomains:
        return ExecutionDomains(
            block_locks={path: lock for path, lock in self.block_locks.items() if not path or path[0] in active},
            call_locks={path: lock for path, lock in self.call_locks.items() if path[0] in active},
            global_state_paths=tuple(path for path in self.global_state_paths if path[0] in active),
        )

    def local_block_lock(self, enclosing: ExecutionLockBinding | None, *, nested: bool) -> ExecutionLockBinding | None:
        declared = self.block_locks.get(())
        if declared is not None and nested:
            declared = replace(declared, scope="block")
        return inherit_execution_lock(declared, enclosing)

    def local_call_lock(self, name: str, enclosing: ExecutionLockBinding | None) -> ExecutionLockBinding | None:
        return inherit_execution_lock(self.call_locks.get((name,)), enclosing)


@dataclass(frozen=True)
class CompiledGraph:
    order: tuple[str, ...]
    edges: tuple[ResolvedEdge, ...]
    providers: dict[str, str]
    consumers: dict[str, tuple[str, ...]]
    flow_kinds: dict[str, FlowKind]
    effect_scopes: dict[str, str] = field(default_factory=dict)
    execution_domains: ExecutionDomains = field(default_factory=ExecutionDomains)
    entries: dict[str, CompiledEntry] = field(default_factory=dict)

    @property
    def entry_providers(self) -> dict[str, dict[str, str]]:
        return {name: entry.topology.providers for name, entry in self.entries.items()}

    def with_effect_scopes(self, scopes: dict[str, str]) -> CompiledGraph:
        if scopes == self.effect_scopes:
            return self
        entries = {name: replace(entry, topology=replace(entry.topology,
            effect_scopes={key: scopes[key] for key in entry.topology.order if key in scopes}))
            for name, entry in self.entries.items()}
        return replace(self, effect_scopes=scopes, entries=entries)

    def to_dict(self) -> dict[str, object]:
        """The finite compilation facts exposed to plugins and workers."""
        return {
            "order": list(self.order),
            "edges": [edge.to_dict() for edge in self.edges],
            "providers": dict(self.providers),
            "consumers": {key: list(nodes) for key, nodes in self.consumers.items()},
            "flow_kinds": {key: kind.value for key, kind in self.flow_kinds.items()},
            "effect_scopes": dict(self.effect_scopes),
            "global_state_paths": [list(path) for path in self.global_state_paths],
            "entry_providers": {name: dict(providers) for name, providers in self.entry_providers.items()},
        }

    @property
    def global_state_paths(self) -> tuple[tuple[str, ...], ...]:
        return self.execution_domains.global_state_paths

    @property
    def contains_global_state(self) -> bool:
        return bool(self.global_state_paths)

    @cached_property
    def schedule_edges(self) -> tuple[ResolvedEdge, ...]:
        return tuple(edge for edge in self.edges if edge.schedule)

    @cached_property
    def transfer_edges(self) -> tuple[ResolvedEdge, ...]:
        return tuple(edge for edge in self.edges if edge.transfer)


@dataclass
class GraphCompileError(ValueError):
    detail: str
    rule_id: str = "GRAPH.COMPILE"
    details: dict[str, object] | None = None

    def __str__(self) -> str:
        return f"{self.rule_id}: Graph compile error: {self.detail}"


class GraphCompiler:
    def compile(
        self,
        graph: GraphConfig,
        *,
        implementation_facts: ImplementationFacts | None = None,
        target_features: TargetFeatureSet | None = None,
        known_nodeset_types: set[str] | None = None,
        owner: str = "pipeline",
    ) -> CompiledGraph:
        return compile_core(
            CoreCompileRequest(
                graph=graph,
                implementation_facts=implementation_facts or ImplementationFacts(),
                target_features=target_features or TargetFeatureSet(),
                known_nodeset_types=frozenset(
                    known_nodeset_types if known_nodeset_types is not None else graph.nodeset_types
                ),
                owner=owner,
            )
        ).compiled_graph


class CoreCompilations:
    """Share definition contracts and reuse equivalent topology within one operation."""

    def __init__(self):
        self._effective_graphs = EffectiveGraphs()
        self._compiled = {}

    def compile(self, request: CoreCompileRequest) -> CoreCompilation:
        key = (id(request.graph), request.owner, request.target_features, request.known_nodeset_types, request.declaration_only)
        variants = self._compiled.setdefault(key, [])
        facts = request.implementation_facts
        for previous, compilation in variants:
            previous_facts = previous.implementation_facts
            if previous_facts is facts or (previous_facts == facts and previous_facts.to_dict() == facts.to_dict()):
                return compilation
        compilation = _compile_graph(request, self._effective_graphs.bind(request.graph, facts))
        variants.append((request, compilation))
        return compilation


def compile_core(request: CoreCompileRequest) -> CoreCompilation:
    """Compile an in-memory workflow without Target or Tooling side effects."""

    return _compile_graph(request, EffectiveGraphs().bind(request.graph, request.implementation_facts))


def _compile_graph(request: CoreCompileRequest, graph: GraphConfig) -> CoreCompilation:
    implementations = request.implementation_facts
    nodeset_types = set(request.known_nodeset_types or graph.nodeset_types)
    nodes_by_name = {node.id: node for node in graph.nodes}
    _validate_node_definitions(
        tuple(graph.nodes),
        implementations=implementations,
        nodeset_types=nodeset_types,
    )
    providers = _collect_providers(
        graph,
        input_keys=set() if graph.entries else set(provider_keys(graph.inputs)),
        allow_exclusive=bool(graph.entries),
    )
    consumers = _collect_consumers(graph)
    flow_kinds = _node_flow_kinds(
        nodes_by_name,
        implementations=implementations,
        nodeset_types=nodeset_types,
    )
    effect_scopes = _node_effect_scopes(
        nodes_by_name,
        implementations=implementations,
        nodeset_types=nodeset_types,
    )
    domains, execution_lock_paths = _resolve_execution_domains(
        graph,
        implementations=implementations,
        known_nodeset_types=nodeset_types,
        flow_kinds=flow_kinds,
        declaration_only=request.declaration_only,
    )
    if not request.declaration_only:
        _validate_target_features(
            target_features=request.target_features,
            domains=domains,
            implemented_execution_lock_nodes=execution_lock_paths,
        )
    edges = resolve_edges(graph.edges, flow_kinds)
    _validate_effective_edge_roles(edges)
    compiled = CompiledGraph(
        order=tuple(node.id for node in graph.nodes),
        edges=edges,
        providers=providers,
        consumers=consumers,
        flow_kinds=flow_kinds,
        effect_scopes=effect_scopes,
        execution_domains=domains,
    )
    _validate_no_explicit_cycles(nodes_by_name, compiled.schedule_edges, owner=request.owner, role="schedule")
    _validate_no_explicit_cycles(nodes_by_name, compiled.transfer_edges, owner=request.owner, role="transfer")
    _validate_routing_edge_conditions(graph.edges, flow_kinds=flow_kinds)
    if graph.entries:
        compiled = replace(compiled, entries=_compile_entries(graph, compiled, owner=request.owner))
    else:
        _validate_joint_readiness(graph, compiled, owner=request.owner)
    return CoreCompilation(
        workflow=ValidatedWorkflow(
            graph=graph,
            implementation_facts=implementations,
            target_features=request.target_features,
        ),
        compiled_graph=compiled,
        findings=_uncoordinated_global_state_findings(
            domains,
            owner=request.owner,
        ),
    )


def _compile_entries(graph: GraphConfig, compiled: CompiledGraph, *, owner: str) -> dict[str, CompiledEntry]:
    try:
        memberships = tuple(entry_memberships(graph.entries, compiled))
    except ValueError as error:
        raise GraphCompileError(str(error), "GRAPH.ENTRY.INVALID") from error
    entries = {}
    for name, active in memberships:
        selected = project_entry_config(graph, name, active)
        topology = replace(compiled,
            order=tuple(node for node in compiled.order if node in active),
            edges=tuple(edge for edge in compiled.edges if edge.source in active and edge.target in active),
            providers=_collect_providers(selected, input_keys=set(provider_keys(selected.inputs))),
            consumers={key: tuple(node for node in nodes if node in active) for key, nodes in compiled.consumers.items()},
            flow_kinds={key: value for key, value in compiled.flow_kinds.items() if key in active},
            effect_scopes={key: value for key, value in compiled.effect_scopes.items() if key in active},
            execution_domains=compiled.execution_domains.select(active))
        _validate_joint_readiness(selected, topology, owner=owner)
        entries[name] = CompiledEntry(selected.nodes, selected.edges, selected.inputs, selected.outputs,
            topology, _uncoordinated_global_state_findings(topology.execution_domains, owner=owner))
    return entries


def _validate_target_features(
    *,
    target_features: TargetFeatureSet,
    domains: ExecutionDomains,
    implemented_execution_lock_nodes: set[str],
) -> None:
    if (
        domains.global_state_paths
        and not target_features.supports(TARGET_FEATURE_GLOBAL_STATE)
    ):
        raise GraphCompileError(
            (
                f"target '{target_features.target}' does not support feature "
                f"'{TARGET_FEATURE_GLOBAL_STATE}' required by implemented "
                "global_state nodes"
            ),
            "TARGET.FEATURE.UNSUPPORTED",
            details={
                "target": target_features.target,
                "feature": TARGET_FEATURE_GLOBAL_STATE,
                "nodes": sorted({".".join(path) for path in domains.global_state_paths}),
            },
        )
    if (
        (() in domains.block_locks or implemented_execution_lock_nodes)
        and not target_features.supports(TARGET_FEATURE_EXECUTION_LOCKS)
    ):
        raise GraphCompileError(
            (
                f"target '{target_features.target}' does not support feature "
                f"'{TARGET_FEATURE_EXECUTION_LOCKS}' required by execution_lock"
            ),
            "TARGET.FEATURE.UNSUPPORTED",
            details={
                "target": target_features.target,
                "feature": TARGET_FEATURE_EXECUTION_LOCKS,
                "root": () in domains.block_locks,
                "nodes": sorted(implemented_execution_lock_nodes),
            },
        )


def _validate_node_definitions(
    nodes: tuple[NodeCallSpec, ...],
    *,
    implementations: ImplementationFacts,
    nodeset_types: set[str],
) -> None:
    if implementations.strict:
        for type_key in nodeset_types:
            if implementations.get(type_key) is None:
                continue
            raise GraphCompileError(
                f"definition_id '{type_key}' is defined by both a business Node and a NodesetType",
                "NODE.DEFINITION.CONFLICT",
                details={"definition_id": type_key, "sources": ["node", "nodeset_type"]},
            )
    if not implementations.strict:
        return
    for node in nodes:
        if node.status == STATUS_PLANNED:
            continue
        if node.definition_id in LOOP_DEFINITION_IDS:
            continue
        if node.definition_id in nodeset_types:
            continue
        if implementations.get(node.definition_id) is None:
            raise GraphCompileError(
                f"node '{node.id}' has unknown definition_id '{node.definition_id}'",
                "NODE.DEFINITION.UNKNOWN",
                details={"node": node.id, "definition_id": node.definition_id},
            )


def _collect_providers(
    graph: GraphConfig,
    *,
    input_keys: set[str] | None = None,
    allow_exclusive: bool = False,
) -> dict[str, str]:
    input_keys = input_keys or set()
    providers: dict[str, str] = {}
    ambiguous = set()
    for node in graph.nodes:
        if not _node_is_executable(node, graph.nodeset_types):
            continue
        for provider_spec in node.provides:
            key = provider_spec.key
            if key in input_keys:
                raise GraphCompileError(f"key '{key}' is declared by pipeline.inputs and provided by node '{node.id}'")
            if key in providers:
                if allow_exclusive:
                    ambiguous.add(key)
                    providers.pop(key)
                    continue
                raise GraphCompileError(f"key '{key}' provided by both '{providers[key]}' and '{node.id}'")
            if key not in ambiguous:
                providers[key] = node.id
    return providers


def _collect_consumers(graph: GraphConfig) -> dict[str, tuple[str, ...]]:
    consumers: dict[str, list[str]] = {}
    for node in graph.nodes:
        if not _node_is_executable(node, graph.nodeset_types):
            continue
        for requirement in node.requires:
            consumers.setdefault(requirement.type, []).append(node.id)
    return {key: tuple(values) for key, values in consumers.items()}


def _validate_effective_edge_roles(edges: tuple[ResolvedEdge, ...]) -> None:
    for edge in edges:
        if edge.schedule or edge.transfer:
            continue
        raise GraphCompileError(
            (
                f"edge {edge.source}->{edge.target} must schedule, transfer, "
                "or both after role inference"
            ),
            "GRAPH.EDGE.NO_ROLE",
            details={
                "source": edge.source,
                "target": edge.target,
                "schedule": False,
                "transfer": False,
            },
        )


def _validate_joint_readiness(graph: GraphConfig, compiled: CompiledGraph, *, owner: str) -> None:
    cycles = mixed_dependency_cycles(graph, compiled)
    if cycles:
        entry = f" entry '{graph.selected_entry}'" if graph.selected_entry else ""
        raise GraphCompileError(
            f"{owner}{entry} has calls waiting on each other through scheduling and required inputs: "
            + ", ".join(cycles[0]["members"]),
            "GRAPH.READINESS.DEADLOCK",
            details={"owner": owner, "entry": graph.selected_entry, "cycles": list(cycles)},
        )


def explicit_flow_cycles(nodes_by_name: dict[str, NodeCallSpec], edges: tuple[ResolvedEdge, ...], *, owner: str = "pipeline") -> tuple[dict[str, object], ...]:
    adjacency: dict[str, list[str]] = {name: [] for name in nodes_by_name}
    for edge in edges:
        if edge.source in nodes_by_name and edge.target in nodes_by_name:
            adjacency.setdefault(edge.source, []).append(edge.target)
    cycles: list[dict[str, object]] = []
    for component in strongly_connected_components(adjacency):
        if len(component) == 1:
            node = component[0]
            if node not in adjacency.get(node, ()):
                continue
        members = sorted(component)
        member_set = set(component)
        cycle_edges = sorted(f"{edge.source}->{edge.target}" for edge in edges if edge.source in member_set and edge.target in member_set)
        cycles.append({"owner": owner, "members": members, "edges": cycle_edges})
    return tuple(cycles)


def _validate_no_explicit_cycles(
    nodes_by_name: dict[str, NodeCallSpec],
    edges: tuple[EdgeSpec, ...],
    *,
    owner: str,
    role: str,
) -> None:
    cycles = explicit_flow_cycles(nodes_by_name, edges, owner=owner)
    if not cycles:
        return
    first = cycles[0]
    members = [str(item) for item in first.get("members", ())]
    if role == "transfer":
        message = (
            "explicit data transfer cycle is forbidden in ordinary graph: "
            + " -> ".join(members)
            + "; use vibeflow.loop.while carry for iterative data"
        )
        rule_id = "GRAPH.DATA.CYCLE.FORBIDDEN"
    else:
        message = (
            "explicit flow cycle is forbidden in ordinary graph: "
            + " -> ".join(members)
            + "; use vibeflow.loop.while for loops"
        )
        rule_id = "GRAPH.CYCLE.FORBIDDEN"
    raise GraphCompileError(
        message,
        rule_id,
        details={
            "owner": owner,
            "edge_role": role,
            "members": list(first.get("members", ())),
            "edges": list(first.get("edges", ())),
            "cycles": list(cycles),
            "suggestion": (
                "Replace ordinary data cycles with vibeflow.loop.while carry."
                if role == "transfer"
                else "Replace ordinary edge cycles with a vibeflow.loop.while node whose body is a nodeset."
            ),
        },
    )


def _validate_routing_edge_conditions(edges: tuple[EdgeSpec, ...], *, flow_kinds: dict[str, FlowKind]) -> None:
    if not flow_kinds:
        return
    for edge in edges:
        if flow_kinds.get(edge.source) == FlowKind.DECISION and not edge.when:
            raise GraphCompileError(
                f"edge {edge.source}->{edge.target} from routing node must declare when",
                "GRAPH.DECISION.MISSING_EDGE_CONDITION",
            )


def _node_flow_kinds(
    nodes_by_name: dict[str, NodeCallSpec],
    *,
    implementations: ImplementationFacts,
    nodeset_types: set[str],
) -> dict[str, FlowKind]:
    kinds = {}
    for name, spec in nodes_by_name.items():
        if spec.definition_id in LOOP_DEFINITION_IDS or spec.definition_id in nodeset_types:
            continue
        implementation = implementations.get(spec.definition_id)
        kind = spec.flow_kind if spec.status == STATUS_PLANNED else implementation.flow_kind if implementation else None
        if kind is not None:
            kinds[name] = kind
    return kinds


def _node_effect_scopes(
    nodes_by_name: dict[str, NodeCallSpec],
    *,
    implementations: ImplementationFacts,
    nodeset_types: set[str],
) -> dict[str, str]:
    scopes: dict[str, str] = {}
    for node_id, spec in nodes_by_name.items():
        fallback = "unavailable" if spec.status == STATUS_PLANNED else "unconstrained"
        if (
            spec.status == STATUS_PLANNED
            or spec.definition_id in LOOP_DEFINITION_IDS

            or spec.definition_id in nodeset_types
        ):
            scopes[node_id] = fallback
            continue
        implementation = implementations.get(spec.definition_id)
        scopes[node_id] = (
            implementation.effect_scope
            if implementation is not None and implementation.effect_scope
            else fallback
        )
    return scopes




def _uncoordinated_global_state_findings(
    domains: ExecutionDomains,
    *,
    owner: str,
) -> tuple[HealthFinding, ...]:
    return tuple(
        HealthFinding(
            rule_id="GRAPH.EXECUTION_LOCK.GLOBAL_STATE_UNCOORDINATED",
            severity="warning", object_type="node", object_id=node_path, failure_layer="topology",
            message=(
                f"global_state node '{node_path}' has no effective "
                "execution_lock and will run without coordination"
            ),
            details={
                "owner": owner,
                "node": node_path,
                "source": node_path,
                "target": "",
                "severity": "warning",
                "execution_lock": None,
                "suggested_fixes": [
                    "declare execution_lock on the node or an enclosing scope when concurrent runs may conflict"
                ],
            },
        )
        for path in domains.global_state_paths
        if path not in domains.call_locks
        for node_path in (".".join(path),)
    )


def _resolve_execution_domains(
    graph: GraphConfig,
    *,
    implementations: ImplementationFacts,
    known_nodeset_types: set[str],
    flow_kinds: dict[str, FlowKind],
    declaration_only: bool,
) -> tuple[ExecutionDomains, set[str]]:
    """Resolve per-call locks, validating only the paths that will execute."""
    block_locks = {}
    call_locks = {}
    global_state_paths = []
    implemented_lock_paths: set[str] = set()

    def bind(declaration: ExecutionLockSpec | None, enclosing: ExecutionLockBinding | None,
             path: tuple[str, ...], scope: str, *, graph_lock: bool, executable: bool):
        if declaration is not None and executable and path:
            qualified = ".".join(path)
            if enclosing is not None and declaration.key != enclosing.key:
                subject = f"{'block' if graph_lock else 'node'} '{qualified}'"
                raise GraphCompileError(
                    f"{subject} nests execution_lock key '{declaration.key}' inside "
                    f"incompatible key '{enclosing.key}'; nested locks must reuse one key",
                    "GRAPH.EXECUTION_LOCK.NESTED_KEY_CONFLICT",
                    details={"subject": subject, "parent_key": enclosing.key, "child_key": declaration.key},
                )
            implemented_lock_paths.add(qualified)
        declared = ExecutionLockBinding(declaration.key, scope) if declaration is not None else None
        return inherit_execution_lock(declared, enclosing)

    def visit(current, registry, kinds, path, enclosing, active):
        block_lock = bind(current.execution_lock, enclosing, path, "block" if path else "root",
                          graph_lock=True, executable=not declaration_only)
        if block_lock is not None:
            block_locks[path] = block_lock

        for node in current.nodes:
            target = nodeset_call_target(node)
            child = registry.get(target)
            runs = not declaration_only and _node_is_executable(node, registry)
            node_path = (*path, node.id)
            scope = "block" if child is not None or node.definition_id in LOOP_DEFINITION_IDS else "node"
            lock = bind(node.execution_lock, block_lock, node_path, scope, graph_lock=False, executable=runs)
            if lock is not None:
                call_locks[node_path] = lock
            if runs and child is None and kinds.get(node.id) == FlowKind.GLOBAL_STATE:
                global_state_paths.append(node_path)
            if not runs or child is None or target in active:
                continue
            available = {**registry, **child.graph.nodeset_types}
            child_kinds = _node_flow_kinds(
                {spec.id: spec for spec in child.graph.nodes},
                implementations=implementations,
                nodeset_types=known_nodeset_types | available.keys(),
            )
            visit(child.graph, available, child_kinds, node_path, lock, active | {target})

    visit(graph, graph.nodeset_types, flow_kinds, (), None, frozenset())
    return ExecutionDomains(block_locks, call_locks, tuple(global_state_paths)), implemented_lock_paths


def _node_is_executable(
    node: NodeCallSpec,
    nodeset_registry: dict[str, NodesetTypeSpec],
) -> bool:
    if node.status == STATUS_PLANNED:
        return False
    nodeset = nodeset_registry.get(nodeset_call_target(node))
    return nodeset is None or nodeset.status != STATUS_PLANNED


__all__ = [
    "CompiledGraph",
    "GraphCompileError",
    "GraphCompiler",
    "compile_core",
    "explicit_flow_cycles",
]
