from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence


def reachable_nodes(starts: Iterable[str], adjacency: Mapping[str, Iterable[str]]) -> set[str]:
    """Return the starting nodes and every node reachable through their successors."""
    pending = list(starts)
    seen = set(pending)
    while pending:
        node = pending.pop()
        for target in adjacency.get(node, ()):
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return seen


def strongly_connected_components(adjacency: Mapping[str, Sequence[str]]) -> list[tuple[str, ...]]:
    """Tarjan traversal with explicit DFS frames, including target-only vertices."""
    stack: list[str] = []
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    on_stack: set[str] = set()
    components: list[tuple[str, ...]] = []
    frames: list[tuple[str, Iterator[str]]] = []

    def enter(node: str) -> None:
        indices[node] = lowlinks[node] = len(indices)
        stack.append(node)
        on_stack.add(node)
        frames.append((node, iter(adjacency.get(node, ()))))

    for root in sorted(adjacency):
        if root in indices:
            continue
        enter(root)
        while frames:
            node, successors = frames[-1]
            for target in successors:
                if target not in indices:
                    enter(target)
                    break
                if target in on_stack:
                    lowlinks[node] = min(lowlinks[node], indices[target])
            else:
                # Resume the parent only after all descendants have returned.
                frames.pop()
                if frames:
                    parent = frames[-1][0]
                    lowlinks[parent] = min(lowlinks[parent], lowlinks[node])
                if lowlinks[node] == indices[node]:
                    component = []
                    while True:
                        item = stack.pop()
                        on_stack.remove(item)
                        component.append(item)
                        if item == node:
                            break
                    components.append(tuple(component))
    return components
