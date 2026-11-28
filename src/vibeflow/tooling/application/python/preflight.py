"""Shared source-run checks and preflight artifacts, separate from execution."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from vibeflow.core.findings import HealthFinding, HealthReport
from vibeflow.tooling.application.python.execution import (
    CheckedRunError, CheckedRunResult, _ensure_trace_files, _write_json,
)

def write_preflight_artifacts(run_dir: Path, presentation, health: HealthReport) -> None:
    from vibeflow.tooling.application.python.presentation.compiled_document import compiled_graph_payload
    from vibeflow.tooling.application.python.preview_run import start_run_preview
    from vibeflow.tooling.presentation.preview.diagnostics import incidental_preview

    _write_json(run_dir / "health_report.json", health.to_dict())
    _write_json(run_dir / "compiled_graph.json", compiled_graph_payload(
        presentation.graph, presentation.compiled, resources=presentation.resources,
        planned=None if health.info.get("entry") else health.info["planned"]))
    incidental_preview(start_run_preview, prepared=presentation, run_dir=run_dir,
                       health=health, error_path=run_dir / "preview.error.txt")


def refuse_planned_run(run_dir: Path, presentation, health: HealthReport, *, runtime_options) -> None:
    from vibeflow.targets.python.runtime.helpers import planned_run_blockers

    planned = health.info["planned"]
    blocked = planned_run_blockers(planned, allow_stub=runtime_options.allow_planned_stub)
    if not blocked:
        return
    reason = "planned nodes/nodeset_types cannot run"
    if runtime_options.allow_planned_stub:
        reason = "only planned python_stub nodes/nodeset_types can run with allow_planned_stub"
    error = HealthFinding(
        rule_id="GRAPH.PLANNED.NODE_IN_RUN",
        severity="error",
        object_type="pipeline",
        object_id="pipeline",
        failure_layer="topology",
        message=f"{reason}: " + ", ".join(str(item["id"]) for item in blocked),
        suggested_fix_type="implement_node",
        details={"planned": [dict(item) for item in planned], "allow_planned_stub": runtime_options.allow_planned_stub},
    )
    failed = replace(health, status="FAIL", errors=(*health.errors, error))
    write_preflight_artifacts(run_dir, presentation, failed)
    _ensure_trace_files(run_dir)
    result = CheckedRunResult(run_dir.name, run_dir, failed)
    raise CheckedRunError("run refused: planned nodes are not executable", result)
