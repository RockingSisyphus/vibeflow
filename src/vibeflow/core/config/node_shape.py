"""Grammar shared by the graph parser and configuration diagnostics."""
from __future__ import annotations

from typing import Any, Mapping

from vibeflow.core.flow import (
    CallLink, JOIN_POLICIES, ExecutionLockSpec, GraphConfigError, NodeStyle,
    STATUSES, STATUS_IMPLEMENTED, STATUS_PLANNED,
)
from vibeflow.core.style import (
    NODE_PRESENTATION_FIELDS, NODE_SHAPES, NODE_STYLE_FIELDS,
    is_hex_color, is_reserved_system_color, normalize_hex_color,
)


def node_shape_issues(value: Any, prefix: str, *, nodeset_types: set[str]):
    """Report issues with Call identity and the location of its declarations."""
    if not isinstance(value, Mapping):
        yield "CONFIG.SCHEMA.NODE_OBJECT", prefix, f"{prefix} must be an object"
        return
    if "io" in value or value.get("definition_id") == "vibeflow.io":
        yield "GRAPH.IO.MIGRATION", prefix, "use ordinary SDK nodes with explicit contracts; add terminal boundaries"
        return

    for field, code, guidance in (
        ("expand", "CONFIG.SCHEMA.NODESET_EXPAND_LOCATION", "belongs on the Nodeset definition"),
        ("name", "CONFIG.SCHEMA.NODE_LEGACY_NAME", f"is removed; use {prefix}.id"),
        ("type", "CONFIG.SCHEMA.NODE_LEGACY_TYPE", f"is removed; use {prefix}.definition_id"),
        ("registry_key", "CONFIG.SCHEMA.NODE_LEGACY_TYPE", f"is removed; use {prefix}.definition_id"),
        ("flow_kind", "CONFIG.SCHEMA.NODE_FLOW_KIND_REMOVED", "is removed; planned leaf nodes use node_type"),
    ):
        if field in value:
            yield code, f"{prefix}.{field}", f"{prefix}.{field} {guidance}"

    if not _non_empty_string(value.get("id")):
        yield "CONFIG.SCHEMA.NODE_MISSING_ID", f"{prefix}.id", f"{prefix}.id must be a non-empty string"
    status = str(value.get("status", STATUS_IMPLEMENTED)).strip()
    if status not in STATUSES:
        yield "GRAPH.PLANNED.STATUS_INVALID", f"{prefix}.status", f"{prefix}.status must be planned or implemented"
    definition = str(value.get("definition_id", "")).strip()
    if definition.startswith("nodeset."):
        yield ("CONFIG.SCHEMA.NODE_LEGACY_NODESET_TYPE", f"{prefix}.definition_id",
               f"{prefix}.definition_id must use the nodeset type_key directly, not nodeset.<name>")
    planned = status == STATUS_PLANNED
    if not planned and not _non_empty_string(value.get("definition_id")):
        yield ("CONFIG.SCHEMA.NODE_MISSING_TYPE", f"{prefix}.definition_id",
               f"{prefix} must define non-empty string field 'definition_id'")
    planned_leaf = planned and definition not in nodeset_types
    if planned_leaf and not _non_empty_string(value.get("node_type")):
        yield ("CONFIG.SCHEMA.PLANNED_NODE_TYPE", f"{prefix}.node_type",
               f"{prefix}.node_type must be a non-empty string on a planned leaf node")
    elif not planned_leaf and "node_type" in value:
        yield ("CONFIG.SCHEMA.PLANNED_NODE_TYPE", f"{prefix}.node_type",
               f"{prefix}.node_type is only allowed for planned leaf nodes")

    for field in ("category", "version", "purity"):
        if field in value:
            yield ("CONFIG.SCHEMA.NODE_METADATA_REMOVED", f"{prefix}.{field}",
                   f"{prefix}.{field} is removed; use display_name and description")
    for field in ("display_name", "description"):
        if not _non_empty_string(value.get(field)):
            yield ("CONFIG.SCHEMA.NODE_METADATA_REQUIRED", f"{prefix}.{field}",
                   f"{prefix}.{field} must be a non-empty string describing this call instance")

    if "async" in value or "result_key" in value:
        yield ("GRAPH.ASYNC.MIGRATION", prefix,
               "async/result_key/detached calls were removed; declare ordinary nodes with explicit fork/join edges")
    if "task_targets" in value:
        yield "GRAPH.TASK.MIGRATION", prefix, "declare normal nodes and explicit edges"
    if not planned and "workflow_operations" in value:
        yield ("CONFIG.SCHEMA.NODE_WORKFLOW_OPERATIONS", f"{prefix}.workflow_operations",
               "workflow_operations for implemented nodes belongs on the Node definition")

    if "link" in value:
        try:
            parse_call_link(value["link"], field=f"{prefix}.link")
        except GraphConfigError as error:
            yield error.rule_id, f"{prefix}.link", error.detail
    for field in ("requires", "provides"):
        if planned and field not in value:
            yield ("CONFIG.SCHEMA.NODE_CONTRACT_REQUIRED", f"{prefix}.{field}",
                   f"{prefix}.{field} must be declared for planned nodes")
        elif not planned and field in value:
            yield ("CONFIG.SCHEMA.NODE_CONTRACT_DUPLICATE", f"{prefix}.{field}",
                   f"{prefix}.{field} is derived from the implemented node type and must not be declared")


def _non_empty_string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_call_link(value, *, field):
    if not isinstance(value, Mapping) or set(value) != {"kind", "ref"}:
        raise GraphConfigError(f"{field} must contain kind and ref", "CONFIG.LINK.INVALID")
    if value["kind"] not in ("node", "nodeset") or not _non_empty_string(value["ref"]):
        raise GraphConfigError(f"{field} needs kind 'node' or 'nodeset' and a resource ID",
                               "CONFIG.LINK.INVALID")
    return CallLink(value["kind"], value["ref"].strip())


def node_style_issues(value, field):
    if not isinstance(value, Mapping):
        yield "CONFIG.SCHEMA.NODE_STYLE_OBJECT", field, f"{field} must be an object"
        return
    unknown = sorted(set(str(key) for key in value) - set(NODE_PRESENTATION_FIELDS))
    if unknown:
        yield "CONFIG.SCHEMA.NODE_STYLE_FIELD", field, f"{field} contains unknown keys: {unknown}"
    for key in ("shape", "icon"):
        if key in value and (not _non_empty_string(value[key]) or (key == "shape" and value[key] not in NODE_SHAPES)):
            yield "CONFIG.SCHEMA.NODE_STYLE_FIELD", f"{field}.{key}", f"{field}.{key} is invalid"
    for key in NODE_STYLE_FIELDS:
        if key not in value:
            continue
        color = value[key]
        if not is_hex_color(color):
            yield "CONFIG.SCHEMA.NODE_STYLE_COLOR", f"{field}.{key}", f"{field}.{key} must be a #RRGGBB color"
        elif is_reserved_system_color(normalize_hex_color(color)):
            yield ("CONFIG.SCHEMA.NODE_STYLE_RESERVED_COLOR", f"{field}.{key}",
                   f"{field}.{key} uses reserved VibeFlow system color: {normalize_hex_color(color)}")


def parse_node_style(value, *, field):
    issue = next(node_style_issues(value, field), None)
    if issue is not None:
        code, _, message = issue
        raise GraphConfigError(message, code)
    return NodeStyle(**{key: normalize_hex_color(item) if key in NODE_STYLE_FIELDS else item
                        for key, item in value.items()})


def execution_lock_issues(value, field):
    if not isinstance(value, Mapping):
        yield "CONFIG.SCHEMA.EXECUTION_LOCK_OBJECT", field, f"{field} must be an object"
        return
    unknown = sorted(set(str(key) for key in value) - {"key"})
    if unknown:
        yield "CONFIG.SCHEMA.EXECUTION_LOCK_FIELD", field, f"{field} contains unsupported keys: {unknown}"
    key = value.get("key")
    if not _non_empty_string(key):
        yield "CONFIG.SCHEMA.EXECUTION_LOCK_KEY", f"{field}.key", f"{field}.key must be a non-empty string"
    elif key.strip().startswith("vibeflow."):
        yield "CONFIG.SCHEMA.EXECUTION_LOCK_RESERVED", f"{field}.key", f"{field}.key uses reserved prefix 'vibeflow.'"


def parse_execution_lock(config, *, field):
    if "execution_lock" not in config:
        return None
    value = config["execution_lock"]
    issue = next(execution_lock_issues(value, field), None)
    if issue is not None:
        code, _, message = issue
        raise GraphConfigError(message, code)
    return ExecutionLockSpec(value["key"].strip())


def parse_join_policy(value, *, field):
    if not isinstance(value, str) or value not in JOIN_POLICIES:
        raise GraphConfigError(f"{field} must be one of {sorted(JOIN_POLICIES)}", "CONFIG.SCHEMA.NODE_JOIN_POLICY")
    return value
