"""Build real JS workflows and exercise execution locks from a host application."""

import json
from pathlib import Path

import pytest

from .host_projects import javascript_project
from .support import ROOT, cli, command, example, route, serve, write


NODES = '''
import {defineNode} from "@vibeflow/plugin";

export const boundary = defineNode({
  id: "lock.boundary", node_type: "vibeflow.type.terminal", rulesets: [], contract: {}, run() { return {}; },
});
export const holder = defineNode({
  id: "lock.holder", node_type: "vibeflow.type.global_state", completion: "suspend", contract: {},
  async run() {
    const probe = globalThis.vibeFlowLockProbe;
    probe.value = "held";
    try {
      await probe.body;
    } finally {
      probe.cleaning();
      await probe.cleanup;
      probe.value = "free";
      probe.events.push("cleaned");
    }
    return {};
  },
});
export const contender = defineNode({
  id: "lock.contender", node_type: "vibeflow.type.global_state", contract: {},
  run() {
    const probe = globalThis.vibeFlowLockProbe;
    if (probe.value !== "free") throw new Error("overlapping access to shared state");
    probe.events.push("contender ran");
    return {};
  },
});
'''
WORKFLOW_PLUGIN = '''
import {definePlugin} from "@vibeflow/plugin";
export const plugin = definePlugin({id: "lock.example", resources: []});
'''

WARNING = "GRAPH.EXECUTION_LOCK.GLOBAL_STATE_UNCOORDINATED"
LOCK = {"key": "example.shared-state"}


def _pipeline(definition, *, entry_mode="sync", lock=None, node_lock=None):
    nodes = [
        {"id": name, "definition_id": kind, "display_name": name, "description": f"Run {name}"}
        for name, kind in (("start", "lock.boundary"), ("work", definition), ("end", "lock.boundary"))
    ]
    if node_lock:
        nodes[1]["execution_lock"] = node_lock
    return {
        "entry_mode": entry_mode,
        "nodes": nodes,
        "edges": [route("start", "work"), route("work", "end")],
        **({"execution_lock": lock} if lock else {}),
    }


@pytest.mark.parametrize("target", ["node", "browser"])
def test_javascript_flow_locks_coordinate_separate_workflow_bundles(tmp_path, toolchain, browser_runtime, target):
    project = tmp_path / "project"
    workspace, config = javascript_project(project, NODES, WORKFLOW_PLUGIN)
    (project / "nodes/steps.ts").rename(project / "nodes/steps.mjs")
    base = json.loads(config.read_text())
    base["rulesets"] = ["vibeflow.workflow"]
    args = ("--workspace", workspace)
    unlocked = write(project / "unlocked.jsonc", {**base, "pipeline": _pipeline("lock.contender")})
    report = json.loads(cli(project, "validate", *args, "--config", unlocked, "--json").stdout)
    assert [warning["object_id"] for warning in report["warnings"] if warning["code"] == WARNING] == ["work"]

    write(config, {**base, "pipeline": _pipeline("lock.holder", entry_mode="async", lock=LOCK)})
    report = json.loads(cli(project, "validate", *args, "--config", config, "--json").stdout)
    assert all(warning["code"] != WARNING for warning in report.get("warnings", ()))

    write(project / "nodeset_types/contender.jsonc", {
        "type_key": "lock.contender_body", "display_name": "Contender body", "description": "Reads the shared state.",
        "requires": [], "provides": [], "rulesets": [],
        "pipeline": _pipeline("lock.contender", lock=LOCK),
    })
    wait_config = write(project / "waiting.jsonc", {
        **base, "pipeline": _pipeline("lock.contender_body", entry_mode="async", node_lock=LOCK),
        "nodeset_imports": [{"path": "nodeset_types/contender.jsonc"}],
    })
    sync_config = write(project / "sync.jsonc", {
        **base, "pipeline": _pipeline("lock.contender", node_lock=LOCK),
    })

    entries = []
    for name, path in (("holder", config), ("waiting", wait_config), ("sync", sync_config), ("unlocked", unlocked)):
        built = cli(project, "build", *args, "--config", path, "--target", target, "--profile", "single-esm",
                    "--out-dir", tmp_path / name)
        entries.append("./" + Path(json.loads(built.stdout)["entry"]).relative_to(tmp_path).as_posix())

    runner = ROOT / "tests/e2e/applications/javascript_flow_locks.mjs"
    write(tmp_path / "scenario.mjs", runner.read_text())
    application = '''
import {runScenario} from "./scenario.mjs";
const modules = Promise.all(''' + json.dumps(entries) + '''.map(path => import(path)));
'''
    if target == "node":
        main = write(tmp_path / "main.mjs", application + "console.log(JSON.stringify(await runScenario(...await modules)));")
        result = command("node", main, cwd=tmp_path, timeout=35)
    else:
        html = '''<!doctype html><meta charset="utf-8"><button id="run">运行</button><pre id="result"></pre>
<script type="module">''' + application + '''
document.querySelector("#run").addEventListener("click", async () => {
  try { document.querySelector("#result").textContent = JSON.stringify(await runScenario(...await modules)); }
  catch (error) { document.querySelector("#result").textContent = JSON.stringify({error: String(error)}); }
});
</script>'''
        page = write(tmp_path / "index.html", html)
        with serve(page.parent) as url:
            result = command("node", ROOT / "tests/e2e/browser/application.cjs", browser_runtime / "package.json",
                             url + "/index.html", cwd=tmp_path)
    observation = json.loads(result.stdout)
    assert observation == {
        "busy": "VF_EXECUTION_LOCK_BUSY",
        "cancelledWaiter": "VF_ABORTED",
        "cancelledHolder": "VF_ABORTED",
        "events": [
            "cleaning", "cleaned", "holder released", "waiter acquired",
            "contender ran", "contender ran", "contender ran",
        ],
        "holderScope": ["global_state_enter", "global_state_exit", "global_state_may_have_changed"],
        "affected": ["work"],
        "waiterScope": [{"nodePath": "work.work", "key": LOCK["key"], "scope": "block"}],
        "failedExit": True,
        "unlockedScope": ["global_state_enter", "global_state_exit"],
    }


@pytest.mark.parametrize("variant", ["locked", "unlocked", "failure"])
def test_javascript_sandbox_global_state_reports_results_and_effects(tmp_path, toolchain, variant):
    project = example(tmp_path / "workspace", "javascript/integration", toolchain)
    config = project / f"project/configs/global_state_{variant}.jsonc"
    built = json.loads(cli(project, "build", "--workspace", project / "vibeflow_config.jsonc",
                           "--config", config, "--target", "node", "--profile", "single-esm",
                           "--out-dir", tmp_path / "bundle").stdout)
    warnings = [item for item in built.get("warnings", ()) if item["code"] == WARNING]
    assert [item["object_id"] for item in warnings] == (["state"] if variant == "unlocked" else [])
    if warnings:
        details = warnings[0]["details"]
        assert details["source"] == "state" and details["execution_lock"] is None
        assert any("execution_lock" in hint for hint in details["suggested_fixes"])
    failure = variant == "failure"
    request = write(tmp_path / "request.json", {"observe_business": True})
    run = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs", built["entry"], request,
                  cwd=tmp_path, success=not failure)
    prefix = "FAILURE " if failure else "RESULT "
    result = json.loads(next(line[len(prefix):] for line in run.stdout.splitlines() if line.startswith(prefix)))
    if failure:
        assert run.returncode == 1 and result["code"] == "VF_NODE_FAILED"
    else:
        assert result["output"] == {"count": 1}
    changes = [event for event in result["events"] if event["kind"].startswith("global_state_")]
    expected = ["global_state_enter", "global_state_exit"]
    if failure:
        expected.append("global_state_may_have_changed")
        assert changes[-1]["nodes"] == ["state"]
    assert [event["kind"] for event in changes] == expected
    assert changes[1]["failed"] is failure
    assert changes[0].get("key") == (None if variant == "unlocked" else "sandbox.global-state.serial")
