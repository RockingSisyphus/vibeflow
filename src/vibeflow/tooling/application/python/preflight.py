"""Publish source-run check results and preview artifacts."""
from __future__ import annotations

from pathlib import Path

from vibeflow.core.findings import HealthReport
from vibeflow.tooling.application.python.execution import _write_json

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
