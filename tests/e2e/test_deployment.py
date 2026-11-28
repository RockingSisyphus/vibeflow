"""Relocated deployable artifacts through normal application APIs."""
import json
from pathlib import Path
import shutil
import sys
import pytest
from .support import ROOT,cli,command,example,write


@pytest.mark.parametrize("execution", ["plan", "block", "compiled"])
def test_relocated_nodeset_bundle(tmp_path, execution):
    source = example(tmp_path / "source", "python/minimal")
    built = tmp_path / "built"
    cli(source, "build", "--workspace", source / "vibeflow_config.jsonc", "--config",
        source / "project/configs/config_with_imports.jsonc", "--out-dir", built)
    relocated = tmp_path / "relocated"
    built.rename(relocated)
    shutil.rmtree(source)
    application = write(tmp_path / "application.py", '''import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "_framework"))
from vibeflow.tooling.application.python import load_bundle
bundle = load_bundle(sys.argv[1])
result = bundle.run({}, run_root=sys.argv[3], runtime_options={"execution":sys.argv[2]})
print(json.dumps(result.public_outputs))
''')
    result = command(sys.executable, "-B", application, relocated, execution,
        tmp_path / "runs", cwd=tmp_path, env={"PYTHONPATH":None})
    assert json.loads(result.stdout) == {"value.out":5}, result.stdout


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

