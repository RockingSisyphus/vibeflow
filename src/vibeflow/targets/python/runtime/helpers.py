from __future__ import annotations

import time

from vibeflow.core.flow import GraphConfig, STATUS_PLANNED
from vibeflow.core.nodeset_dependencies import nodeset_call_target, referenced_nodeset_keys
from vibeflow.core.planned import (
    PLANNED_BEHAVIOR_PYTHON_STUB,
    effective_planned_behavior,
)
from vibeflow.core.findings import HealthFinding
from vibeflow.targets.python.runtime.errors import PlannedExecutionError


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


def require_executable_planned_calls(workflow, *, allow_stub: bool) -> None:
    """Apply Python's planned-call policy to the blocks in the executable plan."""
    planned = [
        {"id": ".".join((*block.path, call.id)), "definition_id": call.definition_id,
         "behavior": call.planned_behavior}
        for block in workflow.blocks for call in block.nodes if call.status == STATUS_PLANNED
    ]
    blocked = [call for call in planned if not allow_stub or call["behavior"] != PLANNED_BEHAVIOR_PYTHON_STUB]
    if not blocked:
        return
    reason = ("only planned python_stub nodes/nodeset_types can run with allow_planned_stub"
              if allow_stub else "planned nodes/nodeset_types cannot run")
    names = ", ".join(f"{call['id']} ({call['definition_id']})" for call in blocked)
    raise PlannedExecutionError(HealthFinding(
        code="GRAPH.PLANNED.NODE_IN_RUN", severity="error", object_type="pipeline", object_id="pipeline",
        failure_layer="topology", message=f"{reason}: {names}", suggested_fix_type="implement_node",
        details={"planned": planned, "allow_planned_stub": allow_stub},
    ))
