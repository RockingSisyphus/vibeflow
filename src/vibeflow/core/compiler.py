from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass, field, replace
from functools import cached_property

from vibeflow.core.algorithms import strongly_connected_components
from vibeflow.core.constants import TARGET_FEATURE_EXECUTION_LOCKS
from vibeflow.core.contracts import provider_keys
from vibeflow.core.dispatch import analyze_dispatches
from vibeflow.core.contract_resolution import EffectiveGraphs
from vibeflow.core.flow import (
    STATUS_PLANNED,
    EdgeSpec,
    ExecutionLockSpec,
    GraphConfig,
    NodeCallSpec,
    NodesetTypeSpec,
)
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
from vibeflow.core.flow_kinds import BoundFlowExecution, FlowExecution, FlowExecutionContext, FlowGraphContext, FlowKindDescriptor, FlowTopology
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
    """Checked locks and flow execution requests, indexed by invocation path."""

    block_locks: Mapping[tuple[str, ...], ExecutionLockBinding] = field(default_factory=dict)
    call_locks: Mapping[tuple[str, ...], ExecutionLockBinding] = field(default_factory=dict)
    flow_executions: Mapping[tuple[str, ...], BoundFlowExecution] = field(default_factory=dict)
    unchecked_calls: frozenset[tuple[str, ...]] = frozenset()

    def feature_paths(self, feature):
        return tuple(path for path, execution in self.flow_executions.items() if feature in execution.required_features)

    def execution_checked(self, path=()):
        return all(not (_within(path, call) or _within(call, path)) for call in self.unchecked_calls)

    def feature_state(self, feature, path=()):
        if feature in self.scope_features.get(path, ()):
            return True
        return False if self.execution_checked(path) else None

    @cached_property
    def scope_features(self):
        scopes = {}
        for path, execution in self.flow_executions.items():
            for length in range(len(path) + 1):
                scopes.setdefault(path[:length], set()).update(execution.required_features)
        return {path: tuple(sorted(features)) for path, features in scopes.items()}

    @property
    def findings(self):
        return tuple(finding for execution in self.flow_executions.values() for finding in execution.findings)

    def select(self, active: Set[str]) -> ExecutionDomains:
        return ExecutionDomains(
            block_locks={path: lock for path, lock in self.block_locks.items() if not path or path[0] in active},
            call_locks={path: lock for path, lock in self.call_locks.items() if path[0] in active},
            flow_executions={path: value for path, value in self.flow_executions.items() if path[0] in active},
            unchecked_calls=frozenset(path for path in self.unchecked_calls if not path or path[0] in active),
        )

    def for_block(self, prefix: tuple[str, ...]) -> ExecutionDomains:
        """Project the root's checked execution facts to one active block."""
        size = len(prefix)

        def project(values, *, include_block=False):
            return {path[size:]: value for path, value in values.items()
                    if path[:size] == prefix and (include_block or len(path) > size)}

        unchecked = frozenset(path[size:] for path in self.unchecked_calls if _within(path, prefix))
        if any(_within(prefix, path) for path in self.unchecked_calls):
            unchecked = frozenset({()})
        return ExecutionDomains(project(self.block_locks, include_block=True),
                                project(self.call_locks), project(self.flow_executions), unchecked)

    def local_block_lock(self, enclosing: ExecutionLockBinding | None, *, nested: bool) -> ExecutionLockBinding | None:
        declared = self.block_locks.get(())
        if declared is not None and nested:
            declared = replace(declared, scope="block")
        return inherit_execution_lock(declared, enclosing)

    def local_call_lock(self, name: str, enclosing: ExecutionLockBinding | None) -> ExecutionLockBinding | None:
        return inherit_execution_lock(self.call_locks.get((name,)), enclosing)


def _within(path, prefix):
    return path[:len(prefix)] == prefix


@dataclass(frozen=True)
class CompiledGraph:
    order: tuple[str, ...]
    edges: tuple[EdgeSpec, ...]
    providers: dict[str, str]
    consumers: dict[str, tuple[str, ...]]
    flow_kinds: dict[str, FlowKindDescriptor]
    flow_topology: FlowTopology = field(default_factory=FlowTopology)
    effect_scopes: dict[str, str] = field(default_factory=dict)
    execution_domains: ExecutionDomains = field(default_factory=ExecutionDomains)
    entries: dict[str, CompiledEntry] = field(default_factory=dict)
    execution_entry: str | None = None
    declaration_only: bool = False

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
            "flow_kinds": {key: kind.id for key, kind in self.flow_kinds.items()},
            "flow_topology": {
                "entries": sorted(self.flow_topology.entries),
                "exits": sorted(self.flow_topology.exits),
            },
            "effect_scopes": dict(self.effect_scopes),
            "flow_requirements": {".".join(path): list(item.required_features)
                                  for path, item in self.execution_domains.flow_executions.items()},
            "entry_providers": {name: dict(providers) for name, providers in self.entry_providers.items()},
        }

    @cached_property
    def schedule_edges(self) -> tuple[EdgeSpec, ...]:
        return tuple(edge for edge in self.edges if edge.schedule)

    @cached_property
    def dispatches(self):
        return analyze_dispatches(self.schedule_edges)

    @cached_property
    def transfer_edges(self) -> tuple[EdgeSpec, ...]:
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
        self._flow_topologies = {}
        self._compiled = {}

    def _flow_topology(self, graph, kinds, edges=None):
        bindings = tuple((name, kind.id, id(kind.compiler.analyze_graph)) for name, kind in kinds.items()
                         if kind.compiler.analyze_graph is not None)
        key = (id(graph), bindings)
        if key not in self._flow_topologies:
            if edges is None:
                edges = tuple(dict.fromkeys(graph.edges))
            topology = _analyze_flow_topology(graph, kinds, edges)
            # Keep the graph and analyzer bindings alive for the identity-based key.
            self._flow_topologies[key] = (graph, kinds, topology)
        return self._flow_topologies[key][2]

    def _compile_request(self, request):
        graph = self._effective_graphs.bind(request.graph, request.implementation_facts)
        return _compile_graph(request, graph, self._flow_topology)

    def compile(self, request: CoreCompileRequest) -> CoreCompilation:
        key = (id(request.graph), request.owner, request.target_features, request.known_nodeset_types,
               request.declaration_only, id(request.checked_execution), request.execution_entry)
        variants = self._compiled.setdefault(key, [])
        facts = request.implementation_facts
        for previous, compilation in variants:
            previous_facts = previous.implementation_facts
            if previous_facts is facts or (previous_facts == facts and previous_facts.to_dict() == facts.to_dict()):
                return compilation
        compilation = self._compile_request(request)
        variants.append((request, compilation))
        return compilation


def compile_core(request: CoreCompileRequest) -> CoreCompilation:
    """Compile an in-memory workflow without Target or Tooling side effects."""

    return CoreCompilations()._compile_request(request)


def _compile_graph(request: CoreCompileRequest, graph: GraphConfig, flow_topology) -> CoreCompilation:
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
    edges = tuple(dict.fromkeys(graph.edges))
    compiled = CompiledGraph(
        order=tuple(node.id for node in graph.nodes),
        edges=edges,
        providers=providers,
        consumers=consumers,
        flow_kinds=flow_kinds,
        effect_scopes=effect_scopes,
        execution_entry=request.execution_entry,
        declaration_only=request.declaration_only,
    )
    _validate_no_explicit_cycles(nodes_by_name, compiled.schedule_edges, owner=request.owner, role="schedule")
    _validate_no_explicit_cycles(nodes_by_name, compiled.transfer_edges, owner=request.owner, role="transfer")
    compiled = replace(compiled, flow_topology=flow_topology(graph, flow_kinds, edges))
    try:
        memberships = dict(entry_memberships(graph.entries, compiled))
        active_calls = memberships[request.execution_entry] if request.execution_entry is not None else None
    except (ValueError, KeyError) as error:
        raise GraphCompileError(str(error), "GRAPH.ENTRY.INVALID") from error
    domains = request.checked_execution
    if domains is None:
        domains, execution_lock_paths = _resolve_execution_domains(
            graph, implementations=implementations, known_nodeset_types=nodeset_types,
            flow_kinds=flow_kinds, declaration_only=request.declaration_only, owner=request.owner,
            active_calls=active_calls, flow_topology=flow_topology,
        )
        if not request.declaration_only:
            _validate_target_features(
                target_features=request.target_features,
                domains=domains,
                implemented_execution_lock_nodes=execution_lock_paths,
            )
    compiled = replace(compiled, execution_domains=domains)
    if graph.entries:
        compiled = replace(compiled, entries=_compile_entries(
            graph, compiled, memberships, owner=request.owner, execution_entry=request.execution_entry))
    else:
        _validate_joint_readiness(graph, compiled, owner=request.owner)
    return CoreCompilation(
        workflow=ValidatedWorkflow(
            graph=graph,
            implementation_facts=implementations,
            target_features=request.target_features,
        ),
        compiled_graph=compiled,
        findings=domains.findings,
    )


def _compile_entries(graph: GraphConfig, compiled: CompiledGraph, memberships, *, owner: str,
                     execution_entry: str | None) -> dict[str, CompiledEntry]:
    entries = {}
    for name, active in memberships.items():
        selected = project_entry_config(graph, name, active)
        topology = replace(compiled,
            order=tuple(node for node in compiled.order if node in active),
            edges=tuple(edge for edge in compiled.edges if edge.source in active and edge.target in active),
            providers=_collect_providers(selected, input_keys=set(provider_keys(selected.inputs))),
            consumers={key: tuple(node for node in nodes if node in active) for key, nodes in compiled.consumers.items()},
            flow_kinds={key: value for key, value in compiled.flow_kinds.items() if key in active},
            flow_topology=compiled.flow_topology.select(active),
            effect_scopes={key: value for key, value in compiled.effect_scopes.items() if key in active},
            execution_domains=compiled.execution_domains.select(active))
        if execution_entry is None or name == execution_entry:
            _validate_joint_readiness(selected, topology, owner=owner)
        entries[name] = CompiledEntry(selected.nodes, selected.edges, selected.inputs, selected.outputs,
            topology, topology.execution_domains.findings)
    return entries


def _validate_target_features(
    *,
    target_features: TargetFeatureSet,
    domains: ExecutionDomains,
    implemented_execution_lock_nodes: set[str],
) -> None:
    required = sorted({feature for item in domains.flow_executions.values() for feature in item.required_features})
    for feature in required:
        if not target_features.supports(feature):
            raise GraphCompileError(
                f"target '{target_features.target}' does not support feature '{feature}' required by implemented nodes",
                "TARGET.FEATURE.UNSUPPORTED",
                details={"target": target_features.target, "feature": feature,
                         "nodes": sorted(".".join(path) for path in domains.feature_paths(feature))},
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
        for type_key in sorted(nodeset_types):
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


def explicit_flow_cycles(nodes_by_name: dict[str, NodeCallSpec], edges: tuple[EdgeSpec, ...], *, owner: str = "pipeline") -> tuple[dict[str, object], ...]:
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
            + "; use a linked iterative call for iterative data"
        )
        rule_id = "GRAPH.DATA.CYCLE.FORBIDDEN"
    else:
        message = (
            "explicit flow cycle is forbidden in ordinary graph: "
            + " -> ".join(members)
            + "; use a linked iterative call"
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
                "Replace ordinary data cycles with state passed through a linked iterative call."
                if role == "transfer"
                else "Replace ordinary edge cycles with a linked iterative call."
            ),
        },
    )


def _analyze_flow_topology(graph, kinds, edges):
    groups = {}
    for node in graph.nodes:
        kind = kinds.get(node.id)
        if kind is not None and kind.compiler.analyze_graph is not None:
            groups.setdefault(kind.id, (kind.compiler.analyze_graph, []))[1].append(node)
    explicit_boundary = {graph.single_call} if graph.single_call else set()
    entries, exits = set(explicit_boundary), set(explicit_boundary)
    schedule_edges = tuple(edge for edge in edges if edge.schedule)
    incoming = {edge.target for edge in schedule_edges}
    outgoing = {edge.source for edge in schedule_edges}
    for kind_id, (analyze, nodes) in groups.items():
        facts = analyze(FlowGraphContext(tuple(nodes), edges, schedule_edges))
        if not isinstance(facts, FlowTopology):
            raise GraphCompileError(f"FlowKind '{kind_id}' graph analyzer must return FlowTopology")
        declared = facts.entries | facts.exits
        if not declared <= {node.id for node in nodes}:
            raise GraphCompileError(f"FlowKind '{kind_id}' returned topology for calls of another kind")
        if facts.entries & incoming or facts.exits & outgoing:
            raise GraphCompileError(f"FlowKind '{kind_id}' returned a boundary with a connecting schedule edge")
        entries.update(facts.entries)
        exits.update(facts.exits)
    return FlowTopology(frozenset(entries), frozenset(exits))


def _node_flow_kinds(
    nodes_by_name: dict[str, NodeCallSpec],
    *,
    implementations: ImplementationFacts,
    nodeset_types: set[str],
) -> dict[str, FlowKindDescriptor]:
    kinds = {}
    for name, spec in nodes_by_name.items():
        if spec.definition_id in nodeset_types:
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




def _resolve_execution_domains(
    graph: GraphConfig,
    *,
    implementations: ImplementationFacts,
    known_nodeset_types: set[str],
    flow_kinds: dict[str, FlowKindDescriptor],
    declaration_only: bool,
    owner: str,
    active_calls: set[str] | None,
    flow_topology,
) -> tuple[ExecutionDomains, set[str]]:
    """Resolve per-call locks, validating only the paths that will execute."""
    block_locks = {}
    call_locks = {}
    flow_executions = {}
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
            enabled = active_calls is None or bool(path) or node.id in active_calls
            runs = not declaration_only and enabled and _node_is_executable(node, registry)
            node_path = (*path, node.id)
            scope = "block" if child is not None else "node"
            lock = bind(node.execution_lock, block_lock, node_path, scope, graph_lock=False, executable=runs)
            if lock is not None:
                call_locks[node_path] = lock
            descends = runs and child is not None and target not in active
            if descends:
                available = {**registry, **child.graph.nodeset_types}
                available_types = known_nodeset_types | available.keys()
                child_kinds = _node_flow_kinds(
                    {spec.id: spec for spec in child.graph.nodes},
                    implementations=implementations,
                    nodeset_types=available_types,
                )
            kind = kinds.get(node.id)
            if runs and kind is not None:
                compiler = kind.compiler
                composite = compiler.composite_runtime if child is not None else None
                if compiler.plan_execution is not None or composite is not None:
                    execution = FlowExecution()
                    if compiler.plan_execution is not None:
                        topology = None
                        if descends and node.link is not None:
                            executable = {spec.id for spec in child.graph.nodes if _node_is_executable(spec, available)}
                            topology = flow_topology(child.graph, child_kinds).select(executable)
                        context = FlowExecutionContext(node_path, lock.key if lock is not None else None,
                                                       owner, graph.entry_mode, topology)
                        execution = compiler.plan_execution(context)
                    if not isinstance(execution, FlowExecution):
                        raise GraphCompileError(f"FlowKind '{kind.id}' execution planner must return FlowExecution")
                    flow_executions[node_path] = BoundFlowExecution(
                        required_features=execution.required_features,
                        runtime=execution.runtime,
                        findings=execution.findings,
                        composite_runtime=composite,
                    )
            if descends:
                visit(child.graph, available, child_kinds, node_path, lock, active | {target})

    visit(graph, graph.nodeset_types, flow_kinds, (), None, frozenset())
    unchecked_calls = frozenset((node.id,) for node in graph.nodes
                                if active_calls is not None and node.id not in active_calls)
    return ExecutionDomains(block_locks, call_locks, flow_executions, unchecked_calls), implemented_lock_paths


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
