"""Pure composition of normalized workflow findings into a health report."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from vibeflow.core.findings import Finding, HealthFinding, HealthReport


@dataclass(frozen=True)
class WorkflowQualityRequest:
    findings: tuple[Finding, ...] = ()
    skipped: tuple[Finding, ...] = ()
    info: Mapping[str, object] = field(default_factory=dict)
    effective_policy: Mapping[str, object] = field(default_factory=dict)


WorkflowHealthReport = HealthReport


def validate_workflow_quality(
    request: WorkflowQualityRequest,
) -> WorkflowHealthReport:
    """Build the workflow report from ordinary, already-normalized facts."""

    normalized = tuple(HealthFinding.from_finding(item) for item in request.findings)
    skipped = tuple(HealthFinding.from_finding(item) for item in request.skipped)
    errors = tuple(item for item in normalized if item.severity == "error")
    warnings = tuple(item for item in normalized if item.severity == "warning")
    if errors:
        status = "ERROR" if any(item.failure_layer == "plugin" for item in errors) else "FAIL"
    else:
        status = "CONCERNS" if warnings else "PASS"
    return HealthReport(
        status=status,
        errors=errors,
        warnings=warnings,
        skipped=skipped,
        info=dict(request.info),
        effective_policy=dict(request.effective_policy),
    )


__all__ = [
    "WorkflowHealthReport",
    "WorkflowQualityRequest",
    "validate_workflow_quality",
]
