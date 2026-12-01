"""Relocated deployable artifacts through normal application APIs."""
import json
from pathlib import Path
import shutil
import sys

from .support import ROOT, command, example, write


def test_relocated_development_bundle_runs_its_planned_stub(tmp_path):
    source = example(tmp_path / "source", "python/integration")
    bundle = tmp_path / "bundle"
    builder = write(tmp_path / "build.py", '''from pathlib import Path
import sys
from vibeflow.tooling.application.python import PythonBuildRequest, build_python_aot

root = Path(sys.argv[1])
build_python_aot(PythonBuildRequest(
    workspace=root / "vibeflow_config.jsonc",
    config=root / "project/configs/pass_planned_python_stub_arithmetic.jsonc",
    out_dir=sys.argv[2],
    runtime_options={"allow_planned_stub": True},
))
''')
    command(sys.executable, "-B", builder, source, bundle, cwd=tmp_path)
    relocated = bundle.rename(tmp_path / "relocated")
    shutil.rmtree(source)
    request = write(tmp_path / "request.json", {"initial": {"calc.a": 2, "calc.b": 5}})
    result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py", "bundle", relocated,
        request, tmp_path / "runs", cwd=tmp_path, env={"PYTHONPATH": None})
    payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["outputs"] == {"calc.sum": 7, "calc.scaled": 30, "calc.branch": 30, "calc.final": 36}
    trace = Path(payload["run_dir"]) / "runtime_trace.jsonl"
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert any(event["kind"] == "planned_stub" and
        Path(event["details"]["stub_path"]).is_relative_to(relocated) for event in events)

    write(request, {"initial": {"calc.a": 2, "calc.b": 5}, "runtime_options": {"allow_planned_stub": False}})
    refused = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py", "bundle", relocated,
        request, tmp_path / "refused", cwd=tmp_path, env={"PYTHONPATH": None}, success=False)
    assert refused.returncode == 1 and "planned_scale" in refused.stdout and "cannot run" in refused.stdout

