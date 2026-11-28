from __future__ import annotations

import time

from vibeflow.core.flow import GraphConfig, STATUS_PLANNED
from vibeflow.core.nodeset_dependencies import nodeset_call_target, referenced_nodeset_keys
from vibeflow.core.planned import (
    PLANNED_BEHAVIOR_PYTHON_STUB,
    effective_planned_behavior,
)
from vibeflow.targets.python.runtime.errors import PipelineRuntimeError


def planned_items(graph: GraphConfig) -> tuple[dict[str, object], ...]:
    """Inventory planned declarations in the current workflow or entry scope."""
    items: list[dict[str, object]] = []
    def add(label, object_type, behavior):
        items.append({"id": label, "object_type": object_type,
                      "behavior": behavior.kind, "stub_module": behavior.stub_module})

    def collect_nodes(current, prefix):
        for spec in current.nodes:
            if spec.status == STATUS_PLANNED:
                behavior = effective_planned_behavior(spec, current.nodeset_types.get(nodeset_call_target(spec)))
                add(f"{prefix}{spec.id}", "node", behavior)

    collect_nodes(graph, "")
    definitions = graph.nodeset_types
    names = referenced_nodeset_keys(graph) if graph.selected_entry else sorted(definitions)
    pending = list(reversed(names))
    visited = set()
    while pending:
        name = pending.pop()
        if name in visited or name not in definitions:
            continue
        visited.add(name)
        definition = definitions[name]
        label = f"nodeset.{name}"
        if definition.status == STATUS_PLANNED:
            add(label, "nodeset", definition.planned_behavior)
        else:
            collect_nodes(definition.graph, label + ".")
            if graph.selected_entry:
                pending.extend(reversed(referenced_nodeset_keys(definition.graph)))
    return tuple(items)


def elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


__all__ = [
    "elapsed_ms",
    "planned_items",
]


def assert_planned_runtime_allowed(items, *, allow_stub: bool) -> None:
    blocked = planned_run_blockers(items, allow_stub=allow_stub)
    if not blocked:
        return
    if allow_stub:
        names = ", ".join(str(item["id"]) for item in blocked)
        raise PipelineRuntimeError("only planned python_stub nodes/nodeset_types can run with allow_planned_stub: " + names)
    raise PipelineRuntimeError("planned nodes/nodeset_types cannot run")


def planned_run_blockers(items, *, allow_stub):
    return tuple(item for item in items if not allow_stub or item["behavior"] != PLANNED_BEHAVIOR_PYTHON_STUB)
