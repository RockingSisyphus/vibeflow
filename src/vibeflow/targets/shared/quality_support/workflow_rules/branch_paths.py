"""Prove exclusivity of deliveries from their complete scheduling paths.

Conditions belong to an emitting node and output key, not to a key globally.
Unknown expressions, cycles and oversized path sets never prove exclusivity.
"""
from collections import defaultdict, deque
from itertools import product

from vibeflow.core.conditions import EXCLUSIVE, condition_overlap
from vibeflow.core.contracts import CARDINALITY_EXACTLY_ONE
from vibeflow.core.flow import JOIN_POLICY_ALL
from vibeflow.core.readiness import initial_input_nodes

class BranchPaths:
    _MAX_PATHS = 128

    def __init__(self, graph, compiled):
        nodes = {node.id: node for node in graph.nodes}
        self.incoming = {name: [] for name in nodes}
        outgoing = {name: [] for name in nodes}
        self.transfers = tuple(compiled.transfer_edges)
        for edge in compiled.schedule_edges:
            self.incoming[edge.target].append(edge)
            outgoing[edge.source].append(edge.target)
        input_limits = self._single_delivery_sources(graph, compiled, nodes)
        pending = {name: len(edges) for name, edges in self.incoming.items()}
        ready = deque(name for name, count in pending.items() if not count)
        self.paths = {}
        self.once = set()
        while ready:
            name = ready.popleft()
            sources = {edge.source for edge in self.incoming[name]}
            if (not sources or (len(sources) == 1 and sources <= self.once)
                or (nodes[name].join_policy == JOIN_POLICY_ALL and sources & self.once)
                or input_limits[name] & self.once):
                self.once.add(name)
            self.paths[name] = self._paths(name, all_predecessors=nodes[name].join_policy == JOIN_POLICY_ALL)
            for target in outgoing[name]:
                pending[target] -= 1
                if not pending[target]:
                    ready.append(target)
        # Cycles and descendants of cycles stay unknown. Never combine facts
        # from different executions of a node into an exclusivity proof.

    def _single_delivery_sources(self, graph, compiled, nodes):
        providers = defaultdict(set)
        for edge in self.transfers:
            for output in nodes[edge.source].provides:
                if edge.transfers_output(output.key):
                    providers[edge.target, output.type].add(edge.source)
        seeds = initial_input_nodes(graph, compiled)
        public_types = {item.type for item in graph.inputs}
        limits = {}
        # Admission clears the input mailbox. A required type that has only
        # one delivery source bounds the call whenever that source runs once.
        for name, node in nodes.items():
            limits[name] = set()
            for item in node.requires:
                if item.cardinality != CARDINALITY_EXACTLY_ONE or (name in seeds and item.type in public_types):
                    continue
                sources = providers[name, item.type]
                if len(sources) == 1:
                    limits[name].update(sources)
        return limits

    def _paths(self, name, *, all_predecessors):
        incoming = self.incoming[name]
        if not incoming:
            return ((),)
        arrivals = defaultdict(dict)
        for edge in incoming:
            alternatives = self.deliveries(edge)
            if alternatives is None:
                return None
            paths = arrivals[edge.source if all_predecessors else None]
            for path in alternatives:
                paths[frozenset(path)] = path
                if len(paths) > self._MAX_PATHS:
                    return None

        # Edges from a single predecessor are alternatives. An all-join
        # requires one such arrival from each distinct predecessor.
        combined = ((),)
        for alternatives in arrivals.values():
            paths = {}
            for left, right in product(combined, alternatives.values()):
                merged = tuple(dict.fromkeys((*left, *right)))
                paths[frozenset(merged)] = merged
                if len(paths) > self._MAX_PATHS:
                    return None
            combined = tuple(paths.values())
        return combined

    def deliveries(self, edge):
        paths = self.paths.get(edge.source)
        if paths is None:
            return None
        if edge.condition is None:
            return paths
        return tuple((*path, edge) for path in paths)

    def _conflict(self, left, right):
        return next(((first, second) for first, second in product(left, right)
                     if first.source == second.source and first.source in self.once
                     and condition_overlap(first.condition, second.condition) == EXCLUSIVE), None)

    def exclusive(self, left_edge, right_edge):
        return bool(self.exclusion((left_edge,), (right_edge,)))

    def exclusion(self, left_routes, right_routes):
        """Prove two required arrivals exclusive across every alternate route."""
        left = [self.deliveries(edge) for edge in left_routes]
        right = [self.deliveries(edge) for edge in right_routes]
        if not left or not right or not all((*left, *right)):
            return ()
        witnesses = {}
        for left_paths, right_paths in product(left, right):
            for first, second in product(left_paths, right_paths):
                conflict = self._conflict(first, second)
                if conflict is None:
                    return ()
                witnesses[conflict] = None
        return tuple(witnesses)

    def sources_exclusive(self, target, sources):
        if len(sources) != len(set(sources)) or "pipeline.input" in sources:
            return False
        arrivals = {source: [edge for edge in self.transfers
                             if edge.source == source and edge.target == target] for source in sources}
        return all(arrivals[source] for source in sources) and all(
            self.exclusive(left, right)
            for index, source in enumerate(sources)
            for other in sources[index + 1:]
            for left in arrivals[source] for right in arrivals[other]
        )
