from __future__ import annotations


def _validate_rule_selection(value, prefix, findings, code="CONFIG.SCHEMA.RULESETS"):
    from vibeflow.core.rules.selection.models import selection_refs
    try:
        selection_refs(value, field_name=prefix)
    except ValueError as exc:
        findings.append(_error(code, str(exc), prefix))

from typing import Any, Mapping

from vibeflow.core.findings import HealthFinding
from vibeflow.core.config.node_shape import execution_lock_issues
from vibeflow.core.contracts import parse_data_providers, parse_data_requirements
from vibeflow.targets.shared.quality_support.workflow_rules.schema_findings import schema_finding


def _validate_execution_lock(
    value: Any,
    prefix: str,
    findings: list[HealthFinding],
) -> None:
    findings.extend(_error(code, message, field) for code, field, message in execution_lock_issues(value, prefix))


def _validate_node_configs(value: Any, prefix: str, findings: list[HealthFinding]) -> None:
    if not isinstance(value, Mapping):
        findings.append(_error("CONFIG.SCHEMA.NODE_CONFIGS_OBJECT", f"{prefix} must be an object", prefix))
        return
    for key, item in value.items():
        if not _non_empty_string(key):
            findings.append(_error("CONFIG.SCHEMA.NODE_CONFIGS_KEY", f"{prefix} keys must be non-empty strings", prefix))
        if not isinstance(item, Mapping):
            findings.append(_error("CONFIG.SCHEMA.NODE_CONFIG_OBJECT", f"{prefix}.{key} must be an object", f"{prefix}.{key}"))
        elif "max_concurrency" in item:
            _validate_positive_int(item["max_concurrency"], f"{prefix}.{key}.max_concurrency", findings, "CONFIG.SCHEMA.MAX_CONCURRENCY")

def _validate_string_list(
    value: Any,
    object_id: str,
    findings: list[HealthFinding],
    rule_id: str,
    *,
    rule_source: str = "kernel.default_policy",
) -> None:
    if not isinstance(value, list) or any(not _non_empty_string(item) for item in value):
        findings.append(_error(rule_id, f"{object_id} must be a list of non-empty strings", object_id, rule_source=rule_source))

def _validate_provider_list(value: Any, object_id: str, findings: list[HealthFinding], rule_id: str) -> None:
    try:
        parse_data_providers(value, field=object_id, declaration=True)
    except ValueError as error:
        findings.append(_error(rule_id, str(error), object_id))


def _validate_requirement_list(value: Any, object_id: str, findings: list[HealthFinding], rule_id: str) -> None:
    try:
        parse_data_requirements(value, field=object_id, declaration=True)
    except ValueError as error:
        findings.append(_error(rule_id, str(error), object_id))


def _validate_positive_int(
    value: Any,
    object_id: str,
    findings: list[HealthFinding],
    rule_id: str,
    *,
    rule_source: str = "kernel.default_policy",
) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        findings.append(_error(rule_id, f"{object_id} must be an integer >= 1", object_id, rule_source=rule_source))

def _non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())

def _error(
    rule_id: str,
    message: str,
    object_id: str,
    *,
    rule_source: str = "kernel.default_policy",
) -> HealthFinding:
    return schema_finding(
        rule_id=rule_id,
        message=message,
        object_id=object_id,
        object_type="config",
        suggested_fix_type="fix_config",
        rule_source=rule_source,
    )


def _warning(
    rule_id: str,
    message: str,
    object_id: str,
    *,
    rule_source: str = "kernel.default_policy",
) -> HealthFinding:
    return schema_finding(
        rule_id=rule_id,
        message=message,
        object_id=object_id,
        object_type="config",
        suggested_fix_type="review_config",
        rule_source=rule_source,
        severity="warning",
    )
