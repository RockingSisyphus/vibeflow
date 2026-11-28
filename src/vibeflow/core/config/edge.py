from __future__ import annotations

from collections.abc import Mapping

from vibeflow.core.flow import EdgeSpec, GraphConfigError


def edge_shape_issues(value, prefix):
    """Share the authoring contract between the diagnostic and parsing entry points."""
    def issue(code, field, message):
        path = f"{prefix}.{field}" if field else prefix
        return code, path, f"{path} {message}"

    if isinstance(value, (list, tuple)):
        if len(value) != 2 or not all(isinstance(item, str) and item.strip() for item in value):
            yield issue("CONFIG.SCHEMA.EDGE_PAIR", "", "must be [from, to] with non-empty strings")
        return
    if not isinstance(value, Mapping):
        yield issue("CONFIG.SCHEMA.EDGE_OBJECT", "", "must be [from, to] or an object")
        return
    deprecated = {
        "source": ("CONFIG.SCHEMA.EDGE_ENDPOINT_REMOVED", "use from"),
        "target": ("CONFIG.SCHEMA.EDGE_ENDPOINT_REMOVED", "use to"),
        "max": ("CONFIG.LOOP_LIMITS.REMOVED", "use pipeline.max_steps"),
        "max_executions": ("CONFIG.LOOP_LIMITS.REMOVED", "use pipeline.max_steps"),
        "loop": ("CONFIG.LOOPS.REMOVED", "use vibeflow.loop.while nodes"),
    }
    for field in sorted(set(value).intersection(deprecated)):
        code, replacement = deprecated[field]
        yield issue(code, field, f"is removed; {replacement}")
    for field, alias in (("from", "source"), ("to", "target")):
        endpoint = value.get(field)
        if alias not in value and not (isinstance(endpoint, str) and endpoint.strip()):
            yield issue(f"CONFIG.SCHEMA.EDGE_{field.upper()}", field, "must be a non-empty string")
    for field, expected in (("when", str), ("schedule", bool), ("transfer", bool)):
        if field in value and not isinstance(value[field], expected):
            description = "a string" if expected is str else "a boolean"
            yield issue(f"CONFIG.SCHEMA.EDGE_{field.upper()}", field, f"must be {description}")
    if value.get("schedule") is False and value.get("transfer") is False:
        yield issue("CONFIG.SCHEMA.EDGE_ROLES", "", "must schedule, transfer, or both")
    fields = {"from", "to", "when", "schedule", "transfer", *deprecated}
    for field in sorted(set(value) - fields):
        yield issue("CONFIG.SCHEMA.EDGE_FIELD", field, "is not an edge field")


def parse_edge(item, *, index: int) -> EdgeSpec:
    prefix = f"pipeline.edges[{index}]"
    for code, _, message in edge_shape_issues(item, prefix):
        raise GraphConfigError(message, code)
    if isinstance(item, (list, tuple)):
        return EdgeSpec(item[0].strip(), item[1].strip())
    try:
        return EdgeSpec(item["from"].strip(), item["to"].strip(), when=item.get("when", ""),
            schedule=item.get("schedule"), transfer=item.get("transfer"))
    except ValueError as error:
        raise GraphConfigError(f"{prefix}.when {error}", "CONFIG.SCHEMA.EDGE_WHEN") from error


__all__ = ["edge_shape_issues", "parse_edge"]
