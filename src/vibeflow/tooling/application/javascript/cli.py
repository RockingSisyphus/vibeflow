from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys
from typing import Mapping, Sequence

from vibeflow.tooling.application.result_scope import add_result_scope, format_result_scope
from vibeflow.targets.javascript.build.driver_session import check_scope


def build_parser() -> argparse.ArgumentParser:
    """Create the JavaScript application parser without loading Python."""

    parser = argparse.ArgumentParser(prog="vibeflow")
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_build_parser(subparsers)
    add_audit_parsers(subparsers)
    return parser


@check_scope
def main(argv: Sequence[str] | None = None, *, workspace=None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    args._workspace = workspace
    handlers = {
        "build": handle_build,
        "validate": handle_validate,
        "inspect-config": handle_inspect_config,
        "export-architecture": handle_export_architecture,
        "review": handle_review,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.error(f"unknown JavaScript command: {args.command}")
        return 2
    return handler(args)


def add_audit_parsers(subparsers: argparse._SubParsersAction) -> None:
    validate = subparsers.add_parser(
        "validate",
        help="validate a JavaScript workflow without selecting a runtime platform",
    )
    _add_audit_input(validate)
    validate.add_argument("--json", action="store_true")

    inspect = subparsers.add_parser(
        "inspect-config",
        help="inspect a target-neutral JavaScript workflow",
    )
    _add_audit_input(inspect)

    export = subparsers.add_parser("export-architecture", help="export target-neutral Architecture JSONC")
    _add_audit_input(export)
    export.add_argument("--output")
    mode = export.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--preview-data", action="store_true", help="export architecture and offline node details as JSON")

    review = subparsers.add_parser(
        "review",
        help="refresh registered Architecture and publish offline preview data",
    )
    _add_audit_input(review)
    review.add_argument("--preview-root", help="override offline preview directory")


def _add_audit_input(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--node-command", default="node", help=argparse.SUPPRESS)


def add_build_parser(subparsers: argparse._SubParsersAction) -> None:
    build = subparsers.add_parser(
        "build",
        help="compile a workflow into a standalone JavaScript/TypeScript AOT artifact",
    )
    build.add_argument(
        "--workspace",
        required=True,
        help="workspace vibeflow_config.jsonc path",
    )
    build.add_argument("--config", required=True, help="workflow JSONC path")
    build.add_argument("--also", action="append", nargs=2, metavar=("CONFIG", "OUT_DIR"), default=[],
                       help="build another workflow in the same command (repeatable)")
    build.add_argument("--target", required=True, choices=("browser", "node"))
    build.add_argument(
        "--profile",
        required=True,
        choices=("esm-module", "single-esm", "web-app"),
    )
    build.add_argument("--preview-root", help="override offline preview directory")
    build.add_argument("--out-dir", required=True, help="dedicated output directory")
    build.add_argument("--entry-name", default="", help="JavaScript entry file name")
    build.add_argument(
        "--sourcemap",
        choices=("none", "external", "inline"),
        default="external",
    )
    build.add_argument(
        "--replace",
        action="store_true",
        help="replace an existing VibeFlow-owned AOT output",
    )
    build.add_argument("--html", dest="html_template", help="web-app HTML template")
    build.add_argument(
        "--app-entry",
        help="web-app JavaScript/TypeScript application entry",
    )
    build.add_argument(
        "--workflow-id",
        default="",
        help="stable public workflow identifier",
    )
    build.add_argument("--node-command", default="node", help=argparse.SUPPRESS)


def handle_build(args: argparse.Namespace) -> int:
    from vibeflow.tooling.application.javascript.build import ProjectBuildRequest

    request = ProjectBuildRequest(
        workspace=args._workspace or Path(args.workspace),
        config=Path(args.config),
        out_dir=Path(args.out_dir),
        target=args.target,
        profile=args.profile,
        workflow_id=args.workflow_id,
        entry_name=args.entry_name,
        sourcemap=args.sourcemap,
        replace=args.replace,
        html_template=Path(args.html_template) if args.html_template else None,
        app_entry=Path(args.app_entry) if args.app_entry else None,
        node_command=args.node_command,
        preview_root=args.preview_root,
    )
    if not args.also:
        report = _build_payload(request)
    else:
        requests = [request, *(replace(request, config=Path(config), out_dir=Path(output), workflow_id="")
                               for config, output in args.also)]
        report = _batch_build_payload(requests)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(report["status"] == "ERROR")


def _batch_build_payload(requests):
    output_dirs = [Path(item.out_dir).expanduser().resolve() for item in requests]
    if len(set(output_dirs)) != len(output_dirs):
        return add_result_scope({
            "status": "ERROR", "code": "VF_BATCH_OUTPUT_DUPLICATE",
            "error": "Each workflow in a build batch must have its own output directory.", "builds": [],
        }, "vibeflow_build", checked_ids=())

    source_caches = {}
    builds = []
    status = "PASS"
    for request in requests:
        payload = _build_payload(request, source_caches=source_caches)
        builds.append({"config": str(Path(request.config).expanduser().resolve()),
                       "out_dir": str(Path(request.out_dir).expanduser().absolute()), **payload})
        if payload["status"] == "ERROR":
            status = "ERROR"
            break
        if payload["status"] == "CONCERNS":
            status = "CONCERNS"
    return add_result_scope({"status": status, "builds": builds}, "vibeflow_build",
                            checked_ids=() if status == "ERROR" else None)


def _build_payload(request, *, source_caches=None):
    from vibeflow.tooling.application.javascript.build import build_project_aot

    try:
        result = build_project_aot(request, source_caches=source_caches)
    except Exception as exc:
        payload = _error_payload(exc, default_code="VF_BUILD_FAILED")
        return add_result_scope(payload, "vibeflow_build", checked_ids=())

    payload = {
        "status": "PASS",
        "workflow_id": result.prepared.plan.workflow_id,
        "target": request.target,
        "profile": request.profile,
        "out_dir": str(result.out_dir),
        "entry": str(result.entry),
        "manifest": str(result.manifest),
        "files": list(result.files),
        "toolchain": result.build.toolchain.to_dict(),
        "rule_checks": result.prepared.rule_report.to_dict(),
    }
    warnings = tuple(getattr(result.prepared, "warnings", ()) or ())
    if warnings:
        payload["status"] = "CONCERNS"
        payload["warnings"] = [
            dict(item) for item in warnings
        ]
    return add_result_scope(payload, "vibeflow_build")


def handle_validate(args: argparse.Namespace) -> int:
    result, error = _audit(args)
    if error is not None:
        _print_error(error, as_json=bool(args.json))
        return 1
    assert result is not None
    payload = _audit_success_payload(result)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_result_scope(payload))
    return 0


def handle_inspect_config(args: argparse.Namespace) -> int:
    from vibeflow.tooling.application.javascript.audit import inspect_payload

    result, error = _audit(args)
    if error is not None:
        _print_error(error, as_json=True)
        return 1
    assert result is not None
    print(json.dumps(inspect_payload(result), ensure_ascii=False, indent=2))
    return 0


def handle_export_architecture(args: argparse.Namespace) -> int:
    from vibeflow.tooling.application.javascript.presentation.architecture import render_architecture

    result, error = _audit(args)
    if error is not None:
        _print_error(error, as_json=True)
        return 1
    assert result is not None
    if args.preview_data:
        from vibeflow.tooling.presentation.preview.node_rules import preview_data
        payload = preview_data(result.architecture, result.graph, result.catalogs.nodes.get)
        _write_or_print(json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n",
                        Path(args.output).resolve() if args.output else None)
        return 0
    text = render_architecture(result)
    output = Path(args.output).resolve() if args.output else None
    if bool(args.check):
        if output is None:
            _print_error(
                ValueError("export-architecture --check requires --output"),
                as_json=True,
                code="ARCHITECTURE.DOCUMENT.READ",
            )
            return 1
        from vibeflow.core.findings import HealthReport
        from vibeflow.tooling.architecture.documents import architecture_finding_status, check_architecture_document

        finding = check_architecture_document(
            output, expected_payload=result.architecture, workflow_path=Path(args.config),
            workspace_path=Path(args.workspace),
        )
        if finding is not None:
            print(HealthReport(status=architecture_finding_status(finding), errors=(finding,)).to_json())
            return 1
        return 0
    _write_or_print(text, output)
    return 0


def handle_review(args: argparse.Namespace) -> int:
    from vibeflow.tooling.application.javascript.presentation.architecture import render_architecture
    config_path = Path(args.config).resolve()
    output = Path(getattr(args, "preview_root", None) or Path(args.workspace).resolve().parent) / "vibeflow-preview.html"
    payload: dict[str, object] = {
        "status": "ERROR",
        "failed_stage": None,
        "config": str(config_path),
        "architecture": None,
        "validation": None,
        "output": str(output),
        "project_target": "javascript",
        "published": False,
    }

    try:
        from vibeflow.tooling.project.workspace_loader import load_workspace_config

        workspace = args._workspace or load_workspace_config(args.workspace)
        from vibeflow.tooling.project.preparation import ProjectPreparation
        root = workspace.root_for_path(config_path)
        if root is None:
            return _finish_review_failure(
                payload,
                "workspace",
                "WORKSPACE.CONFIG.OUTSIDE_ROOT",
                ValueError(f"config is not under any workspace root: {config_path}"),
            )
        spec = next(
            (
                item
                for item in root.architecture_documents
                if item.workflow_path.resolve() == config_path
            ),
            None,
        )
        if spec is None:
            return _finish_review_failure(
                payload,
                "architecture",
                "REVIEW.ARCHITECTURE.UNREGISTERED",
                ValueError(
                    f"workflow is not registered in {root.config_path} architecture.documents: {config_path}"
                ),
                status="FAIL",
            )
        architecture_path = spec.document_path.resolve()
        payload["architecture"] = str(architecture_path)
        preparation = ProjectPreparation(workspace, root=root, workflow=config_path, node_command=args.node_command)
    except Exception as exc:
        return _finish_review_failure(
            payload,
            "workspace",
            str(getattr(exc, "rule_id", "WORKSPACE.LOAD")),
            exc,
        )

    result, error = _audit(args, workspace=workspace, preparation=preparation)
    if error is not None:
        return _finish_review_failure(
            payload,
            "preflight",
            str(getattr(error, "code", getattr(error, "rule_id", "REVIEW.PREFLIGHT"))),
            error,
            status="FAIL",
        )
    assert result is not None
    architecture = render_architecture(result)
    try:
        from vibeflow.tooling.file_io import atomic_write
        atomic_write(architecture_path, architecture)
    except Exception as exc:
        return _finish_review_failure(
            payload,
            "architecture",
            "REVIEW.ARCHITECTURE.WRITE",
            exc,
        )
    from vibeflow.tooling.application.presentation_targets import publish_review_index
    payload.update(publish_review_index(preparation))

    validation = _audit_success_payload(result)
    payload["validation"] = validation
    return _publish_review_preview(result, args, payload)


def _publish_review_preview(result, args, payload):
    from vibeflow.tooling.application.javascript.presentation.preview import javascript_preview
    record = None
    try:
        record = javascript_preview(result, preview_root=getattr(args,"preview_root",None),category="review",status="passed")
        payload.update(output=str(record.root/"vibeflow-preview.html"),preview=str(record.root/"vibeflow-preview.html"),preview_id=record.metadata["id"])
    except Exception as exc:
        return _finish_review_failure(payload,"preview","REVIEW.PREVIEW.WRITE",exc,status="FAIL")
    payload.update(status="CONCERNS" if result.warnings else "PASS",failed_stage=None,published=True,
        **({"warnings":list(result.warnings)} if result.warnings else {}))
    payload=add_result_scope(payload,"vibeflow_review_artifact")
    print(json.dumps(payload,ensure_ascii=False,indent=2))
    return 0


def _diagnostic_text(finding: Mapping[str, object]) -> str:
    code = str(finding.get("code", ""))
    definition = str(finding.get("definition_id", ""))
    identity = f"{code} [{definition}]" if definition else code
    location = finding.get("source_location", {})
    position = ""
    if isinstance(location, Mapping):
        position = str(location.get("path", ""))
        for field in ("line", "column"):
            if location.get(field) is not None:
                position += f":{location[field]}"
    details = finding.get("details", {})
    owner = str(details.get("definition_id", "")) if isinstance(details, Mapping) else ""
    if not owner:
        owner = str(finding.get("object_id", ""))
    owner_text = f" (owner: {owner})" if owner else ""
    return f"  {identity}: {position}{owner_text} {finding.get('message', '')}"


def _audit(args: argparse.Namespace, *, workspace=None, preparation=None):
    from vibeflow.tooling.application.javascript.audit import (
        JavascriptAuditRequest,
        audit_javascript_project,
    )

    try:
        return (
            audit_javascript_project(
                JavascriptAuditRequest(
                    workspace=workspace or args._workspace or Path(args.workspace),
                    config=Path(args.config),
                    node_command=str(args.node_command),
                    quality_policy=getattr(args, "quality_policy", None),
                    catalogs=getattr(args, "catalogs", None),
                    preparation=preparation, governance=getattr(args, "governance", None),
                )
            ),
            None,
        )
    except Exception as exc:
        return None, exc


def _audit_success_payload(result) -> dict[str, object]:
    payload: dict[str, object] = {
        "status": "PASS",
        "project_target": "javascript",
        "workflow_id": result.plan.workflow_id,
        "config": str(result.config_path),
        "source_files": list(result.source_files),
        "rule_checks": result.rule_report.to_dict() if result.rule_report else {},
    }
    if result.warnings:
        payload["status"] = "CONCERNS"
        payload["warnings"] = list(result.warnings)
    if result.toolchain is not None:
        payload["toolchain"] = result.toolchain.to_dict()
    return add_result_scope(payload, "vibeflow_structure")


def _write_or_print(text: str, output: Path | None) -> None:
    if output is None:
        print(text, end="")
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    from vibeflow.tooling.file_io import atomic_write
    atomic_write(output, text)


def _finish_review_failure(
    payload: dict[str, object],
    stage: str,
    code: str,
    error: Exception,
    *,
    status: str = "ERROR",
) -> int:
    payload.update(_error_payload(error))
    payload.update(
        status=status,
        failed_stage=stage,
        published=False,
        code=code,
    )
    print(json.dumps(add_result_scope(payload, "vibeflow_review_artifact", checked_ids=()), ensure_ascii=False, indent=2))
    return 1


def _error_payload(error: Exception, *, config: Path | None = None,
                   default_code: str = "VF_AUDIT_FAILED") -> dict[str, object]:
    diagnostics = getattr(error, "diagnostics", ())
    payload: dict[str, object] = {
        "status": "ERROR",
        "code": str(
            getattr(error, "code", getattr(error, "rule_id", default_code))
        ),
        "error": str(getattr(error, "message", str(error))),
    }
    if config is not None:
        payload["config"] = str(config)
    if getattr(error, "path", ""):
        payload["source_location"] = {"path": str(error.path)}
    if getattr(error, "field", ""):
        payload["field"] = str(error.field)
    if getattr(error, "details", None):
        payload["details"] = dict(error.details)
    if diagnostics:
        payload["diagnostics"] = [
            dict(item) if isinstance(item, Mapping) else str(item)
            for item in diagnostics
        ]
        warnings = [item for item in diagnostics if isinstance(item, Mapping) and item.get("severity") == "warning"]
        if warnings:
            payload["warnings"] = warnings
    return payload


def _print_error(
    error: Exception,
    *,
    as_json: bool,
    code: str = "",
    validation_scope: str = "vibeflow_structure",
) -> None:
    payload = add_result_scope(
        _error_payload(error), validation_scope, checked_ids=()
    )
    if code:
        payload["code"] = code
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_result_scope(payload))
        print(f"ERROR {payload['code']}: {payload['error']}")
        for finding in payload.get("diagnostics", ()):
            if isinstance(finding, Mapping):
                print(_diagnostic_text(finding))


__all__ = [
    "add_audit_parsers",
    "add_build_parser",
    "build_parser",
    "handle_build",
    "handle_export_architecture",
    "handle_inspect_config",
    "handle_review",
    "handle_validate",
    "main",
]
