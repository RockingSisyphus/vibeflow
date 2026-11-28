from __future__ import annotations

from typing import Any, Mapping

from vibeflow.tooling.project.schema_common import _validate_rule_selection, _error, _non_empty_string, _validate_node_configs, _validate_execution_lock, _validate_provider_list, _validate_requirement_list, _warning
from vibeflow.core.config.node_shape import node_shape_issues, node_style_issues, parse_join_policy
from vibeflow.core.flow import GraphConfigError, SIMILAR_TO_RELATIONSHIPS
from vibeflow.core.findings import HealthFinding
from vibeflow.core.config.loop import parse_call_loop
from vibeflow.core.planned import PlannedBehaviorError, parse_planned_behavior

def _validate_node(
    value: Any, prefix: str, findings: list[HealthFinding], *, nodeset_types: set[str],
) -> None:
    issues = tuple(node_shape_issues(value, prefix, nodeset_types=nodeset_types))
    findings.extend(_error(code, message, path) for code, path, message in issues)
    if not isinstance(value, Mapping) or any(code == "GRAPH.IO.MIGRATION" for code, _, _ in issues):
        return
    if "rulesets" in value:
        _validate_rule_selection(value["rulesets"], f"{prefix}.rulesets", findings)
    status = str(value.get("status", "implemented")).strip()
    _validate_planned_behavior(value, prefix, findings, status=status)
    if "requires" in value:
        _validate_requirement_list(value["requires"], f"{prefix}.requires", findings, "CONFIG.SCHEMA.NODE_REQUIRES_LIST")
    if "provides" in value:
        _validate_provider_list(value["provides"], f"{prefix}.provides", findings, "CONFIG.SCHEMA.NODE_PROVIDES_LIST")
    _validate_node_config_fields(value, prefix, findings)
    if "style" in value:
        findings.extend(_error(code, message, path) for code, path, message in
                        node_style_issues(value["style"], f"{prefix}.style"))
    _validate_node_similarity(value, prefix, findings)
    _validate_node_join_policy(value, prefix, findings)
    _validate_node_loop(value, prefix, findings)
    if "execution_lock" in value:
        _validate_execution_lock(
            value["execution_lock"],
            f"{prefix}.execution_lock",
            findings,
        )

def _validate_node_config_fields(value: Mapping[str, Any], prefix: str, findings: list[HealthFinding]) -> None:
    from vibeflow.core.config.graph import parse_call_params
    from vibeflow.core.flow import GraphConfigError

    try:
        parse_call_params(value, field=prefix)
    except GraphConfigError as error:
        findings.append(_error(error.rule_id, str(error), prefix))
    if "node_configs" in value:
        _validate_node_configs(value["node_configs"], f"{prefix}.node_configs", findings)
    field = "allow_config_override"
    if field in value and not isinstance(value[field], bool):
        findings.append(_error("CONFIG.SCHEMA.CONFIG_OVERRIDE_FLAG", f"{prefix}.{field} must be a boolean", f"{prefix}.{field}"))


def _validate_node_similarity(value: Mapping[str, Any], prefix: str, findings: list[HealthFinding]) -> None:
    if "similar_to" not in value:
        return
    similar_to = value["similar_to"]
    if not isinstance(similar_to, Mapping):
        findings.append(_error("CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", f"{prefix}.similar_to must be an object", f"{prefix}.similar_to"))
        return
    unknown = sorted(set(str(key) for key in similar_to) - {"node", "relationship", "reason"})
    if unknown:
        findings.append(_error("CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", f"{prefix}.similar_to contains unknown keys: {unknown}", f"{prefix}.similar_to"))
    target = similar_to.get("node")
    relationship = similar_to.get("relationship")
    reason = similar_to.get("reason")
    if not _non_empty_string(target):
        findings.append(_error("CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", f"{prefix}.similar_to.node must be a non-empty string", f"{prefix}.similar_to.node"))
    if relationship not in SIMILAR_TO_RELATIONSHIPS:
        findings.append(_error("CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", f"{prefix}.similar_to.relationship must be variant or copy", f"{prefix}.similar_to.relationship"))
    if not _non_empty_string(reason):
        findings.append(_error("CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", f"{prefix}.similar_to.reason must be a non-empty string", f"{prefix}.similar_to.reason"))

def _validate_node_similarity_targets(nodes: list[Any], prefix: str, findings: list[HealthFinding]) -> None:
    ids = {str(node.get("id", "")).strip() for node in nodes if isinstance(node, Mapping) and _non_empty_string(node.get("id"))}
    for index, node in enumerate(nodes):
        if not isinstance(node, Mapping):
            continue
        similar_to = node.get("similar_to")
        if not isinstance(similar_to, Mapping):
            continue
        node_id = str(node.get("id", "")).strip()
        target = str(similar_to.get("node", "")).strip()
        if not node_id or not target:
            continue
        if target == node_id:
            findings.append(_error("CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", f"{prefix}[{index}].similar_to.node cannot reference itself", f"{prefix}[{index}].similar_to.node"))
        elif target not in ids:
            findings.append(_error("CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", f"{prefix}[{index}].similar_to.node references unknown node: {target}", f"{prefix}[{index}].similar_to.node"))

def _validate_node_join_policy(value: Mapping[str, Any], prefix: str, findings: list[HealthFinding]) -> None:
    if "join_policy" in value:
        try:
            parse_join_policy(value["join_policy"], field=f"{prefix}.join_policy")
        except GraphConfigError as error:
            findings.append(_error(error.rule_id, error.detail, f"{prefix}.join_policy"))


def _validate_node_loop(value: Mapping[str, Any], prefix: str, findings: list[HealthFinding]) -> None:
    field = f"{prefix}.loop"
    try:
        loop = parse_call_loop(value, definition_id=str(value.get("definition_id", "")).strip(),
                               provides=(), field=field)
    except GraphConfigError as error:
        findings.append(_error("CONFIG.SCHEMA.NODE_LOOP_INVALID", error.detail, field))
        return
    if not loop.body:
        return
    if loop.max_iterations is None and not loop.stop_after and not loop.stop_when.source:
        findings.append(_warning("CONFIG.LOOP.PERMANENT",
                                 f"{field} explicitly declares an unbounded loop without a stop condition", field))
    if loop.max_iterations is not None and loop.stop_after > loop.max_iterations:
        findings.append(_warning("CONFIG.LOOP.STOP_AFTER_UNREACHABLE",
                                 f"{field}.stop_after is greater than max_iterations and cannot be reached",
                                 f"{field}.stop_after"))


def _validate_planned_behavior(value: Mapping[str, Any], prefix: str, findings: list[HealthFinding], *, status: str) -> None:
    try:
        parse_planned_behavior(value, field=f"{prefix}.planned_behavior", status=status)
    except PlannedBehaviorError as exc:
        findings.append(_error(exc.code, str(exc), exc.field))
