"""Checked execution results and delivery shared by source, AOT and launchers.

This module never loads or checks workflow configuration.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping
from uuid import uuid4

from vibeflow.core.findings import HealthReport
from vibeflow.targets.python.project.registry import NodeRegistryError
from vibeflow.targets.python.runtime.summaries import summarize_value

@dataclass(frozen=True)
class CheckedRunResult:
    run_id: str
    run_dir: Path
    health: HealthReport
    context: object | None = None
    has_declared_outputs: bool = False
    public_outputs: Mapping[str, object] = field(default_factory=dict)


def checked_result(run_id, run_dir, health, context, outputs):
    public = context.public_outputs()
    _write_json(run_dir / "output_summary.json", _summarize_run_result(context))
    return CheckedRunResult(run_id, run_dir, health, context, bool(outputs), public)

@dataclass
class CheckedRunError(RuntimeError):
    message: str
    result: CheckedRunResult

    def __str__(self) -> str:
        return self.message


def _checked_run_refusal(run_id, run_dir, health):
    _write_refused_artifacts(run_dir, health, include_effective_policy=True)
    reason = health.errors[0].message if health.errors else f"health status {health.status}"
    return CheckedRunError(f"run refused: {reason}", CheckedRunResult(run_id, run_dir, health))


def _checked_run_error_payload(error):
    from vibeflow.tooling.application.result_scope import add_result_scope
    result = error.result
    return add_result_scope({"status": result.health.status, "run_id": result.run_id,
        "run_dir": str(result.run_dir), "error": str(error), "health": result.health.to_dict()},
        "vibeflow_workflow_execution", checked_ids=())


def _write_execution_report(result):
    """Describe the completed runtime without reopening its source config."""
    from vibeflow.tooling.application.result_scope import add_result_scope
    checked = ["workflow_started", "structural_runtime"]
    if result.context is not None and result.context.get("runtime.qualified_exec_order"):
        checked.append("execution_order")
    if result.has_declared_outputs:
        checked.append("declared_outputs")
    payload = add_result_scope({"status": result.health.status, "run_id": result.run_id,
        "run_dir": str(result.run_dir)}, "vibeflow_workflow_execution", checked_ids=checked)
    _write_json(result.run_dir / "workflow_execution_report.json", payload)
    return payload


def _checked_runtime_binding(factory, *, health_factory, run_dir):
    try:
        return factory()
    except NodeRegistryError as cause:
        findings = getattr(cause, "findings", ())
        if not findings:
            raise
        health = health_factory()
        failed = replace(health or HealthReport(status="ERROR"), status="ERROR",
            errors=(*(health.errors if health is not None else ()), *findings))
        _write_refused_artifacts(run_dir, failed)
        raise CheckedRunError("run refused: implementation binding failed",
            CheckedRunResult(run_dir.name, run_dir, failed)) from cause


def _write_refused_artifacts(run_dir: Path, health: HealthReport, *, include_effective_policy: bool = False) -> None:
    if include_effective_policy:
        _write_json(run_dir / "effective_policy.json", health.effective_policy)
    _write_json(run_dir / "health_report.json", health.to_dict())
    _ensure_trace_files(run_dir)


def _new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid4().hex[:8]}"


def _write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def _summarize_run_result(result: object) -> dict[str, object]:
    if not hasattr(result, "to_dict"):
        return {}
    data = result.to_dict()
    if not isinstance(data, Mapping):
        return {}
    return {key: _summarize_result_item(value) for key, value in _iter_result_summary_items(data, prefix="")}


def _iter_result_summary_items(value: object, *, prefix: str):
    if _is_data_envelope_payload(value):
        if prefix:
            yield prefix, value
        return
    if not isinstance(value, Mapping):
        if prefix:
            yield prefix, value
        return
    for key, item in value.items():
        child = f"{prefix}.{key}" if prefix else str(key)
        yield from _iter_result_summary_items(item, prefix=child)


def _summarize_result_item(value: object) -> dict[str, object]:
    if _is_data_envelope_payload(value):
        return {
            "type": "DataEnvelope",
            "key": str(value.get("key", "")),
            "data_type": str(value.get("type", "")),
            "source_node": str(value.get("source_node", "")),
            "value": summarize_value(value.get("value"), include_mapping_keys=False, mark_paths=True),
        }
    return summarize_value(value, include_mapping_keys=False, mark_paths=True)


def _is_data_envelope_payload(value: object) -> bool:
    return isinstance(value, Mapping) and {"key", "type", "value", "source_node"} <= set(value)


def _ensure_trace_files(run_dir: Path) -> None:
    for name in ("runtime_trace.jsonl",):
        path = run_dir / name
        if not path.exists():
            path.write_text("", encoding="utf-8")
