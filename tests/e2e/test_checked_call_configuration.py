"""Invalid call configuration through the CLI, saved preview and AOT SDK."""
import json
import sys

import pytest

from sandbox.python.runtime_observation.project import write_project
from .cooperation import prepare
from .support import ROOT, cli, command, findings, write, route


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_workflow_call_error_reaches_all_checks(tmp_path, language, toolchain, browser_runtime):
    prepare(ROOT / f"sandbox/{language}/workflow_cooperation_math", tmp_path, language, toolchain)
    workspace = tmp_path / "vibeflow_config.jsonc"
    config = tmp_path / "project/configs/a.jsonc"
    data = json.loads(config.read_text(encoding="utf-8"))
    call = next(node for node in data["pipeline"]["nodes"] if node["id"] == "call")
    call["config"]["launch"] = {}
    if language == "python":
        graph = data["pipeline"]
        graph["entries"]["local"] = {"start": "local_only", "inputs": [], "outputs": []}
        graph["nodes"].append({**graph["nodes"][0], "id": "local_only"})
        graph["edges"].append(route("local_only", "end", transfer=False))
    write(config, data)
    options = ["--workspace", workspace, "--config", config]
    target = ["--target", "node", "--profile", "single-esm"] if language == "javascript" else []
    bundle = tmp_path / "artifacts/invalid"
    invocations = [
        ["validate", *options, "--json"],
        ["export-architecture", *options],
        ["build", *options, *target, "--out-dir", bundle],
        ["quality-check", "--workspace", workspace, "--json"],
    ]
    if language == "python":
        invocations.append(["run", *options, "--entry", "calculate", "--run-root", tmp_path / "runs"])
    for invocation in invocations:
        outcome = cli(tmp_path, *invocation, success=False)
        assert outcome.returncode == 1 and "Traceback" not in outcome.stderr, outcome.stdout + outcome.stderr
        assert any(row["code"] == "NODE.WORKFLOW.OPERATION_CONFIG" and row["severity"] == "error"
                   and row["details"]["call_path"] == ["call"] and "launch.kind" in row["message"]
                   for row in findings(outcome)), outcome.stdout
    assert not bundle.exists()

    if language == "python":
        cli(tmp_path, "run", *options, "--entry", "local", "--run-root", tmp_path / "runs", "--run-id", "local")
        report = json.loads((tmp_path / "runs/local/health_report.json").read_text(encoding="utf-8"))
        assert report["info"]["entry"] == "local" and not report["errors"]
        cli(tmp_path, "preview", "--workspace", workspace)
        ui = write(tmp_path / "read-overview.cjs", '''const {createRequire} = require('node:module');
const {pathToFileURL} = require('node:url');
const puppeteer = createRequire(process.argv[2])('puppeteer');
(async () => {
    const browser = await puppeteer.launch({headless: true, args: ['--no-sandbox']});
    try {
        const page = await browser.newPage();
        await page.goto(pathToFileURL(process.argv[3]).href);
        await page.click('#project-overview > summary');
        await page.click('#project-content details > summary');
        const entries = await page.$$eval('#project-content article', cards => cards.map(card => card.innerText));
        console.log(JSON.stringify(entries));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
''')
        result = command("node", ui, browser_runtime / "package.json", tmp_path / "vibeflow-preview.html", cwd=tmp_path)
        assert any("configs/a.jsonc" in entry and "call · launch.kind" in entry for entry in json.loads(result.stdout))

    call["config"]["launch"] = {"kind": "in_process"}
    write(config, data)
    cli(tmp_path, "validate", *options, "--json")


def test_leaf_node_config_overrides_are_refused(tmp_path):
    project = tmp_path / "project"
    write_project(project, "integer", 1)
    config = project / "workflow.jsonc"
    data = json.loads(config.read_text(encoding="utf-8"))
    data["pipeline"]["nodes"][1]["node_configs"] = {"missing_child": {"cleanup_record_roots": 9}}
    write(config, data)
    options = ["--workspace", tmp_path / "vibeflow_config.jsonc", "--config", config]
    for invocation in (["validate", *options, "--json"], ["run", *options, "--run-root", tmp_path / "runs"]):
        outcome = cli(tmp_path, *invocation, success=False)
        assert outcome.returncode == 1
        assert any(row["code"] == "NODESET.CONFIG.INVALID_PATH" and row["severity"] == "error"
                   and row["details"]["call_path"] == ["inspect"] for row in findings(outcome)), outcome.stdout


def test_python_aot_reports_retired_scope_and_ambiguous_override(tmp_path):
    project = tmp_path / "project"
    write_project(project, "integer", 1)
    config = project / "workflow.jsonc"
    data = json.loads(config.read_text(encoding="utf-8"))
    body = data["pipeline"]
    start, inspect, end = body["nodes"]
    write(project / "configs/nodeset_types/phase.jsonc", {
        "type_key": "probe.phase", "display_name": "Phase", "description": "Inspect the nested value",
        "rulesets": [], "requires": [],
        "provides": [{"key": "inspection", "type": "probe.inspection", "display_name": "Nested result"}],
        "pipeline": body,
    })
    write(project / "nodes/outside.py", '''from vibeflow.targets.python.sdk import node

@node(id="probe.outside", node_type="vibeflow.type.process", rulesets=[], contract={
    "params_schema": {"cleanup_record_roots": {"type": "integer"}},
    "params_defaults": {"cleanup_record_roots": 1},
    "provides": [{"key": "result", "type": "probe.outside_result", "display_name": "Outer result"}],
    "output_semantics": {"result": ["Outer parameter value"]},
})
class Outside:
    def run_pure(self, inputs, params):
        return {"result": params["cleanup_record_roots"]}
''')
    source = project / "plugins/schemas/plugin.py"
    source.write_text(source.read_text(encoding="utf-8").replace("resources=[inspection]",
        'resources=[inspection, data_schema(type_key="probe.outside_result", schema={"type":"integer"})]'), encoding="utf-8")
    data.update(rulesets=[], nodeset_imports=[{"path": "configs/nodeset_types/phase.jsonc"}], pipeline={
        "nodes": [start, {"id": "phase", "definition_id": "probe.phase", "display_name": "Phase",
            "description": "Invoke the nested graph", "node_configs": {"inspect": {"cleanup_record_roots": 5}}},
            {**inspect, "id": "phase.inspect", "definition_id": "probe.outside"}, end],
        "edges": [route("start", "phase"), route("phase", "phase.inspect"), route("phase.inspect", "end")],
        "outputs": [body["outputs"][0], {"type": "probe.outside_result", "as": "outside",
            "display_name": "Outer result", "cardinality": "exactly_one"}],
    })
    write(config, data)
    bundle = tmp_path / "bundle"
    cli(tmp_path, "build", "--workspace", tmp_path / "vibeflow_config.jsonc", "--config", config, "--out-dir", bundle)
    application = write(tmp_path / "run_bundle.py", '''import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
sys.path.insert(0, str(root / "_framework"))
from vibeflow.tooling.application.python import load_bundle

bundle = load_bundle(root)
results = {}
cases = {
    "default": {},
    "flat": {"global_config": {"cleanup_record_roots": 8}},
    "canonical": {"global_config": {"config": {"cleanup_record_roots": 9}}},
    "retired": {"global_config": {"values": {"cleanup_record_roots": 10}}},
    "ambiguous": {"node_config_overrides": {"phase.inspect": {"cleanup_record_roots": 12}}},
}
for name, options in cases.items():
    try:
        result = bundle.create_runtime(run_dir=root.parent / name, **options).run({})
        results[name] = [result.get("inspection")["value"]["value"], result.get("outside")["value"]]
    except ValueError as error:
        results[name] = str(error)
print(json.dumps(results))
''')
    outcome = command(sys.executable, "-B", application, bundle, cwd=tmp_path, env={"PYTHONPATH": None})
    results = json.loads(outcome.stdout)
    assert results["default"] == [5, 1]
    assert results["flat"] == [5, 8] and results["canonical"] == [5, 9]
    assert "global_config.values is removed; use global_config.config" in results["retired"]
    assert "matches more than one call: phase.inspect" in results["ambiguous"]


def test_mainline_warning_is_reported_once(tmp_path):
    project = tmp_path / "project"
    write_project(project, "integer", 1)
    config = project / "workflow.jsonc"
    data = json.loads(config.read_text(encoding="utf-8"))
    graph = data["pipeline"]
    graph["nodes"].append({**graph["nodes"][-1], "id": "side"})
    graph["edges"].append(route("start", "side"))
    write(config, data)
    outcome = cli(tmp_path, "validate", "--workspace", tmp_path / "vibeflow_config.jsonc", "--config", config, "--json")
    report = json.loads(outcome.stdout)
    warnings = [row for row in report["warnings"] if row["code"] == "GRAPH.MAINLINE.UNDECLARED_SYNC_FANOUT"]
    assert report["status"] == "CONCERNS" and not report["errors"]
    assert [(row["object_type"], row["object_id"]) for row in warnings] == [("edge", "start->inspect")]
    assert warnings[0]["details"]["mainline_path"] == ["start", "inspect", "end"]
    assert "mainline_variant" not in warnings[0]["details"]
