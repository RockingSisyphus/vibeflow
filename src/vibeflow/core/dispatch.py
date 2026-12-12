"""Classify mutually exclusive and concurrent scheduling routes."""

from dataclasses import dataclass
from functools import cached_property
from itertools import combinations

from vibeflow.core.conditions import EXCLUSIVE, PARALLEL, POSSIBLE, condition_overlap
from vibeflow.core.flow import EdgeSpec


_EDGE_PRIORITY = {EXCLUSIVE: 0, POSSIBLE: 1, PARALLEL: 2}


@dataclass(frozen=True)
class Dispatch:
    pairs: tuple[tuple[EdgeSpec, EdgeSpec, str], ...]

    @cached_property
    def edge_kinds(self) -> dict[EdgeSpec, str]:
        kinds = {}
        for left, right, kind in self.pairs:
            for edge in (left, right):
                if edge not in kinds or _EDGE_PRIORITY[kind] > _EDGE_PRIORITY[kinds[edge]]:
                    kinds[edge] = kind
        return kinds

    @property
    def exclusive(self) -> bool:
        return all(kind == EXCLUSIVE for _, _, kind in self.pairs)


def analyze_dispatches(schedule_edges: tuple[EdgeSpec, ...]) -> dict[str, Dispatch]:
    groups = {}
    for edge in schedule_edges:
        groups.setdefault(edge.source, []).append(edge)

    dispatches = {}
    for source, routes in groups.items():
        pairs = tuple((left, right, _overlap(left, right))
                      for left, right in combinations(routes, 2) if left.target != right.target)
        if pairs:
            dispatches[source] = Dispatch(pairs)
    return dispatches


def _overlap(left, right):
    kind = condition_overlap(left.condition, right.condition)
    return POSSIBLE if kind == PARALLEL and (left.optional_trigger or right.optional_trigger) else kind
