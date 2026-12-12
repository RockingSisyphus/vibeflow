from __future__ import annotations

from pathlib import Path
import json


def handle_export_architecture(args) -> int:
    from vibeflow.core.findings import HealthFinding, HealthReport
    from vibeflow.targets.python.project.compiler import GraphCompileError
    from vibeflow.targets.python.project.policy import default_effective_policy
    from vibeflow.tooling.application.python.cli.config import config_workspace
    from vibeflow.tooling.application.python.reports import fail_report
    from vibeflow.tooling.application.python.workspace_service import load_workspace_presentation
    from vibeflow.tooling.architecture.documents import (
        architecture_finding_status,
        check_architecture_document,
        render_architecture_payload,
    )

    workspace = config_workspace(args)
    if isinstance(workspace, HealthReport):
        print(workspace.to_json())
        return 1
    presentation, health = load_workspace_presentation(Path(args.config), workspace=workspace)
    if presentation is None:
        print(health.to_json())
        return 1

    try:
        payload = presentation.preview_data() if args.preview_data else presentation.architecture()
    except GraphCompileError as exc:
        report = fail_report(
            exc.rule_id,
            str(exc),
            "nodeset",
            "architecture",
            "topology",
            effective_policy=default_effective_policy().to_dict(),
        )
        print(report.to_json())
        return 1
    text = json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n" if args.preview_data else render_architecture_payload(payload)
    output_value = str(getattr(args, "output", "") or "").strip()
    if bool(getattr(args, "check", False)):
        if not output_value:
            finding = HealthFinding(
                code="ARCHITECTURE.DOCUMENT.READ",
                severity="error",
                object_type="architecture_document",
                object_id="--output",
                failure_layer="source",
                message="export-architecture --check requires --output to name the registered architecture document",
                suggested_fix_type="regenerate_architecture",
                details={"required_argument": "--output"},
            )
            print(HealthReport(status="ERROR", errors=(finding,)).to_json())
            return 1
        finding = check_architecture_document(
            Path(output_value),
            expected_payload=payload,
            workflow_path=Path(args.config),
            workspace_path=Path(args.workspace) if getattr(args, "workspace", None) else None,
        )
        if finding is None:
            return 0
        print(HealthReport(status=architecture_finding_status(finding), errors=(finding,)).to_json())
        return 1
    if output_value:
        output_path = Path(output_value)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        from vibeflow.tooling.file_io import atomic_write
        atomic_write(output_path, text)
    else:
        print(text, end="")
    return 0
