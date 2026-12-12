"""The Python boundary for an edge plugin's runtime decision."""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from vibeflow.core.edge_facts import TARGET_INPUT, TARGET_TRIGGER
from .errors import PipelineRuntimeError


@dataclass(frozen=True)
class EdgeRuntimeContext:
    source: str
    target: str
    available: tuple[str, ...]
    values: Mapping[str, object]
    config: Mapping[str, object]


def edge_decision(route, handler, values, outputs, providers, requirements):
    facts = {item.fact: item for item in route.produces}
    available = tuple(port.key for port in providers if port.key in outputs
                      and port.type in requirements and route.transfers_output(port.key))
    context = EdgeRuntimeContext(route.source, route.target, available, MappingProxyType(values),
                                 MappingProxyType(route.config.to_value()))
    try:
        result = handler(context)
        if not isinstance(result, Mapping) or set(result) - {"trigger", "outputs", "events"}:
            if hasattr(result, "close") and not isinstance(result, Mapping):
                result.close()
            raise ValueError("return an immediate decision containing trigger, outputs or events")
        trigger, delivered, events = result.get("trigger", False), result.get("outputs", ()), result.get("events", ())
        if not isinstance(trigger, bool):
            raise ValueError("trigger must be a boolean")
        if trigger and TARGET_TRIGGER not in facts:
            raise ValueError("trigger was not declared in produces")
        if not trigger and TARGET_TRIGGER in facts and not facts[TARGET_TRIGGER].optional:
            raise ValueError("the declared trigger may only be omitted when optional")
        if not isinstance(delivered, (list, tuple)) or any(key not in available for key in delivered):
            raise ValueError("outputs must name available outputs declared by the edge")
        if available and not facts[TARGET_INPUT].optional and set(delivered) != set(available):
            raise ValueError("the declared output delivery may only be omitted when optional")
        if not isinstance(events, (list, tuple)) or any(not isinstance(name, str) or f"event.{name}" not in facts for name in events):
            raise ValueError("events must be declared in produces")
    except Exception as cause:
        raise PipelineRuntimeError(f"edge '{route.source} -> {route.target}' handler failed: {cause}") from cause
    return trigger, delivered, events
