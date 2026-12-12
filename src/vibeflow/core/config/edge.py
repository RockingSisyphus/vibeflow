from __future__ import annotations

from collections.abc import Mapping

from vibeflow.core.flow import EdgeSpec, GraphConfigError, GraphConfigErrors


def parse_edge(value, *, field: str) -> EdgeSpec:
    if isinstance(value, (list, tuple)):
        raise GraphConfigError(f"{field} must be an object with from, to and edge_type",
                               "CONFIG.SCHEMA.EDGE_PAIR", field=field)
    if not isinstance(value, Mapping):
        raise GraphConfigError(f"{field} must be an edge object", "CONFIG.SCHEMA.EDGE_OBJECT", field=field)

    errors = []
    for key, code in (("from", "FROM"), ("to", "TO"), ("edge_type", "TYPE")):
        item = value.get(key)
        if not isinstance(item, str) or not item.strip():
            path = f"{field}.{key}"
            errors.append(GraphConfigError(f"{path} must be a non-empty string",
                                           f"CONFIG.SCHEMA.EDGE_{code}", field=path))
    config = value.get("config", {})
    if not isinstance(config, Mapping):
        path = f"{field}.config"
        errors.append(GraphConfigError(f"{path} must be an object", "CONFIG.SCHEMA.EDGE_CONFIG", field=path))
    for key in sorted(set(value) - {"from", "to", "edge_type", "config"}):
        path = f"{field}.{key}"
        errors.append(GraphConfigError(f"{path} is not an edge field", "CONFIG.SCHEMA.EDGE_FIELD", field=path))
    GraphConfigErrors.raise_if_any(errors)
    return EdgeSpec(value["from"].strip(), value["to"].strip(), value["edge_type"].strip(), declared_config=config)
