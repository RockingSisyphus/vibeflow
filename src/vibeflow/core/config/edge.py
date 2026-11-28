from __future__ import annotations

from collections.abc import Mapping

from vibeflow.core.flow import EdgeSpec, GraphConfigError


def edge_shape_issues(value, prefix):
    """Share the authoring contract between the diagnostic and parsing entry points."""
    def issue(code, field, message):
        path = f"{prefix}.{field}" if field else prefix
        return code, path, f"{path} {message}"

    if isinstance(value, (list, tuple)):
        yield issue("CONFIG.SCHEMA.EDGE_PAIR", "", "must be an object with from, to, schedule and transfer")
        return
    if not isinstance(value, Mapping):
        yield issue("CONFIG.SCHEMA.EDGE_OBJECT", "", "must be an edge object")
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
    if "when" in value and not isinstance(value["when"], str):
        yield issue("CONFIG.SCHEMA.EDGE_WHEN", "when", "must be a string")
    for field in ("schedule", "transfer"):
        if not isinstance(value.get(field), bool):
            yield issue(f"CONFIG.SCHEMA.EDGE_{field.upper()}", field, "must be explicitly set to true or false")
    if value.get("schedule") is False and value.get("transfer") is False:
        yield issue("CONFIG.SCHEMA.EDGE_ROLES", "", "must schedule, transfer, or both")
    fields = {"from", "to", "when", "schedule", "transfer", *deprecated}
    for field in sorted(set(value) - fields):
        yield issue("CONFIG.SCHEMA.EDGE_FIELD", field, "is not an edge field")


def parse_edge(item, *, index: int) -> EdgeSpec:
    prefix = f"pipeline.edges[{index}]"
    for code, _, message in edge_shape_issues(item, prefix):
        raise GraphConfigError(message, code)
    try:
        return EdgeSpec(item["from"].strip(), item["to"].strip(), when=item.get("when", ""),
            schedule=item["schedule"], transfer=item["transfer"])
    except ValueError as error:
        raise GraphConfigError(f"{prefix}.when {error}", "CONFIG.SCHEMA.EDGE_WHEN") from error


__all__ = ["edge_shape_issues", "parse_edge"]
