"""Normal TypeScript/JavaScript builds and application-visible workflow results."""
import json
from pathlib import Path
import shutil

import pytest

from .host_projects import register
from .support import ROOT, cli, command, example, write, route


def test_single_esm_reports_unsupported_local_resource_without_publishing(tmp_path, toolchain):
    source = example(tmp_path / "source", "javascript/workflow_math", toolchain)
    project = source / "project"
    node = project / "nodes/loops.ts"
    node.write_text(node.read_text(encoding="utf-8") +
        '\nexport function localAsset() { return new URL("./style.css", import.meta.url); }\n',
        encoding="utf-8")
    output = tmp_path / "bundle"
    result = cli(source, "build", "--workspace", source / "vibeflow_config.jsonc",
        "--config", project / "configs/loop.jsonc", "--target", "browser", "--profile", "single-esm",
        "--out-dir", output, success=False)
    report = json.loads(result.stdout)
    assert result.returncode == 1 and report["code"] == "VF_IMPORT_POLICY", report
    assert {item["code"] for item in report["diagnostics"]} == {"VF_SINGLE_ESM_RESOURCE"}
    assert not output.exists()


ROWS=[
 {"config":"linear","initial":{"x":10,"a":8,"b":3},"expected":{"result":15}},
 {"config":"nested_override","initial":{"x":5},"expected":{"result":19,"defaultResult":11}},
 {"config":"loop","initial":{"x":4},"expected":{"result":7,"iterations":3}},
 {"config":"nested_loop","initial":{"x":4},"expected":{"result":10,"iterations":2}},
 {"config":"edge_roles","initial":{"x":10},"expected":{"result":22}},
 {"config":"nested_async","initial":{"x":7},"mode":"async","session":True,"expected":{"doubled":14}},
 {"config":"detached","initial":{"x":7},"mode":"async","session":True,"expected":{"result":7}},
 {"config":"async_storage","initial":{"x":6,"key":"held"},"mode":"async","session":True,
  "expected":{"doubled":12,"value":"released"}},
 {"config":"async_storage","initial":{"x":6,"key":"held"},"mode":"async","session":True,
  "storage_value":123,"error":"VF_OUTPUT_SCHEMA"},
 {"config":"loop_max_failure","initial":{"x":1},"error":"VF_MAX_STEPS"},
 {"config":"linear","initial":{},"error":"VF_INPUT_REQUIRED"},
 {"config":"linear","initial":{"x":"invalid"},"error":"VF_INPUT_SCHEMA"},
 {"config":"linear","initial":{"x":1,"surprise":1},"error":"VF_INPUT_UNKNOWN"},
]


def _completion_project(tmp_path, toolchain, implementation, mode, *, task_rulesets=(), task_contract=None):
    project = tmp_path / "workflow"
    workspace = register(project, "javascript")
    (project / "node_modules").symlink_to(toolchain / "node_modules", target_is_directory=True)
    write(project / "package.json", {"type": "module", "private": True})
    write(project / "nodes/steps.mjs", '''
import {defineNode} from "@vibeflow/plugin";
export const boundary = defineNode({id: "example.boundary", node_type: "vibeflow.type.terminal",
    rulesets: [], contract: {}, run() {return {};}});
export const task = defineNode({id: "example.task", node_type: "vibeflow.type.process",
    rulesets: ''' + json.dumps(task_rulesets) + ''', contract: ''' + json.dumps(task_contract or {}) + ''', ''' + implementation + '''});
''')
    nodes = [{"id": name, "definition_id": "example.task" if name == "task" else "example.boundary",
              "display_name": name, "description": f"Run {name}"} for name in ("start", "task", "end")]
    config = write(project / "workflow.jsonc", {"rulesets": [], "pipeline": {
        "entry_mode": mode, "nodes": nodes, "edges": [route("start", "task"), route("task", "end")],
    }})
    return ["--workspace", workspace, "--config", config]


def _runtime_plugin(project, implementations, source):
    resource = {
        "kind": "plugin", "id": "example.runtime", "type": "runtime", "targets": ["node", "browser"],
        "rulesets": [], "implementations": [
            {"language": "javascript", "targets": platforms, "completion": completion,
             "source": {"kind": "file", "ref": "hooks.mjs", "export": factory}}
            for platforms, completion, factory in implementations
        ],
    }
    write(project / "plugins/runtime/hooks.mjs", source)
    ref = "plugins/runtime/plugin.mjs"
    write(project / ref, '''
import {definePlugin, defineResource} from "@vibeflow/plugin";
const runtime = defineResource(''' + json.dumps(resource) + ''');
export const plugin = definePlugin({id: "example.runtime", resources: [runtime]});
''')
    return [{"source": {"kind": "file", "ref": ref}}]


def test_plugin_instance_state_and_late_stop(tmp_path, toolchain):
    args = _completion_project(tmp_path, toolchain, "run() {return {};}", "async")
    config = args[-1]
    data = json.loads(config.read_text(encoding="utf-8"))
    data["plugins"] = _runtime_plugin(config.parent, [(["node", "browser"], "suspend", "createRuntime")], '''
export function createRuntime({signal}) {
  return {
    async beforeRun() {
      this.receipt = "published";
      if (process.argv[2] === "beforeRun") await this.publish("beforeRun");
    },
    async beforeBlock() { console.log("processing block"); },
    async afterRun() { await this.publish("afterRun"); },
    async dispose() { await this.publish("dispose"); },
    async publish(phase) {
      if (process.argv[2] === phase) {
        globalThis.publication.dispatchEvent(new Event("publication-ready"));
        await new Promise(resolve => setImmediate(resolve));
      }
      console.log([phase, this.receipt, signal.aborted].join(" "));
      if (process.argv[2] === "dispose" && phase === "dispose") throw Error("archive could not close");
    },
  };
}
''')
    ref = "plugins/compiler/plugin.mjs"
    data["plugins"].append({"source": {"kind": "file", "ref": ref}})
    write(config.parent / ref, '''
import {definePlugin, defineResource} from "@vibeflow/plugin";
export const plugin = definePlugin({id: "example.compiler", resources: [defineResource({
  kind: "plugin", id: "example.compiler", type: "compiler", targets: ["node"], rulesets: [],
  implementations: [{language: "javascript", targets: ["node"], completion: "immediate",
    source: {kind: "file", ref: "hooks.mjs", export: "createPlugin"}}],
})]});
''')
    write(config.parent / "plugins/compiler/hooks.mjs", '''
export function createPlugin() {
  return {
    beforeCompile() { this.receipt = "prepared"; return null; },
    afterCompile({compiled}) {
      if (this.receipt !== "prepared") throw Error("compiler plugin lost its state");
      if (compiled.flow_kinds.start !== "terminal" || compiled.flow_kinds.task !== "process")
        throw Error("compiler plugin received different flow kinds");
      return {annotation: {compilation: this.receipt}};
    },
  };
}
''')
    write(config, data)
    build = cli(tmp_path, "build", *args, "--target", "node", "--profile", "single-esm", "--out-dir", tmp_path / "bundle")
    manifest = Path(json.loads(build.stdout)["manifest"])
    assert json.loads(manifest.read_text(encoding="utf-8"))["target_metadata"]["plugins"]["annotations"] == [
        {"plugin_id": "example.compiler", "plugin_type": "compiler", "hook": "afterCompile", "compilation": "prepared"}
    ]
    app = write(tmp_path / "publication.mjs", '''
import {runWorkflowAsync} from "./bundle/index.js";
const controller = new AbortController(), events = [];
// Reproduce a stop action from the application while its publication is in progress.
globalThis.publication = new EventTarget();
globalThis.publication.addEventListener("publication-ready", () => controller.abort("user stopped the publication"));
try {
  const outputs = await runWorkflowAsync({}, {signal:controller.signal, trace:"boundary", onTrace:event=>events.push(event.kind)});
  console.log(JSON.stringify({outputs, events}));
} catch(error) {
  console.log(JSON.stringify({code:error.code, cleanup:error.cleanupErrors?.map(item=>String(item.cause)), events}));
}
''')
    for phase in ("ordinary", "beforeRun", "afterRun", "dispose"):
        lines = command("node", app, phase, cwd=tmp_path).stdout.splitlines()
        outcome = json.loads(lines[-1])
        if phase == "ordinary":
            assert lines[:-1] == ["processing block", "afterRun published false", "dispose published false"]
            assert outcome == {"outputs": {}, "events": ["run_start", "run_end"]}
        else:
            assert "dispose published true" in lines
            assert outcome["code"] == "VF_ABORTED" and outcome["events"] == ["run_start", "run_failed"], outcome
            if phase == "beforeRun":
                assert "processing block" not in lines
            if phase == "dispose":
                assert outcome["cleanup"] == ["Error: archive could not close"], outcome


def test_platforms_must_agree_on_plugin_completion_in_validation_and_build(tmp_path, toolchain):
    args = _completion_project(tmp_path, toolchain, "run() {return {};}", "async")
    config = args[-1]
    data = json.loads(config.read_text(encoding="utf-8"))
    data["plugins"] = _runtime_plugin(config.parent, [
        (["node"], "immediate", "createNode"), (["browser"], "suspend", "createBrowser"),
    ], '''
export function createNode() {return {dispose() {}};}
export function createBrowser() {return {async dispose() {}};}
''')
    write(config, data)
    commands = [("validate", ["--json"])] + [
        ("build", ["--target", platform, "--profile", "single-esm", "--out-dir", tmp_path / platform])
        for platform in ("node", "browser")
    ]
    for action, flags in commands:
        refused = cli(tmp_path, action, *args, *flags, success=False)
        report = json.loads(refused.stdout)
        assert refused.returncode == 1, report
        assert report["code"] == "VF_AOT_CONTRACT_INVALID" and "platform-dependent completion" in report["error"]


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_host_stop_from_failure_hook_preserves_the_node_error(tmp_path, toolchain, mode):
    args = _completion_project(tmp_path, toolchain, 'run() {throw Error("order calculation failed");}', mode)
    config = args[-1]
    data = json.loads(config.read_text(encoding="utf-8"))
    data["plugins"] = _runtime_plugin(config.parent, [(["node", "browser"], "immediate", "createRuntime")], '''
export function createRuntime({signal}) {
  return {
    nodeFailed() {
      console.log("node failure signal " + signal.aborted);
      globalThis.hostEvents.dispatchEvent(new Event("workflow-node-failed"));
      throw Error("failure notification could not be saved");
    },
    dispose() { console.log("plugin disposed"); },
  };
}
''')
    write(config, data)
    cli(tmp_path, "build", *args, "--target", "node", "--profile", "single-esm", "--out-dir", tmp_path / "bundle")
    run = "runWorkflow" if mode == "sync" else "runWorkflowAsync"
    app = write(tmp_path / "app.mjs", f'import {{{run} as run}} from "./bundle/index.js";\n' + '''
const controller = new AbortController();
globalThis.hostEvents = new EventTarget();
hostEvents.addEventListener("workflow-node-failed", () => controller.abort("host acknowledged failure"));
try {
  await run({}, {signal: controller.signal});
} catch (error) {
  console.log(JSON.stringify({code: error.code, cause: error.cause?.message, node: error.nodePath,
    cleanup: error.cleanupErrors?.map(item => item.cause?.message)}));
}
''')
    lines = command("node", app, cwd=tmp_path).stdout.splitlines()
    assert json.loads(lines[-1]) == {"code": "VF_NODE_FAILED", "cause": "order calculation failed", "node": "task",
        "cleanup": ["failure notification could not be saved"]}
    assert lines[:-1] == ["node failure signal true", "plugin disposed"]


def test_async_failure_stops_dispatch_before_failure_hooks_finish(tmp_path, toolchain):
    args = _completion_project(tmp_path, toolchain, '''
completion: "suspend",
async run() {
  await new Promise(resolve => setTimeout(resolve, 12));
  throw new Error("order calculation failed");
}
''', "async")
    config = args[-1]
    declaration = config.parent / "nodes/steps.mjs"
    write(declaration, declaration.read_text(encoding="utf-8") + '''
export const quick = defineNode({id: "example.quick", node_type: "vibeflow.type.process", rulesets: [],
  completion: "suspend", contract: {}, async run() {
    await new Promise(resolve => setTimeout(resolve, 35));
    return {};
  }});
export const second = defineNode({id: "example.second", node_type: "vibeflow.type.process", rulesets: [],
  completion: "suspend", contract: {}, async run() {
    await new Promise(resolve => setTimeout(resolve, 60));
    throw new Error("another branch failed");
  }});
export const queued = defineNode({id: "example.queued", node_type: "vibeflow.type.process", rulesets: [],
  contract: {}, run() {console.log("queued business action"); return {};}});
''')
    data = json.loads(config.read_text(encoding="utf-8"))
    data["plugins"] = _runtime_plugin(config.parent, [(["node", "browser"], "suspend", "createRuntime")], '''
export function createRuntime() {
  return {
    async nodeFailed(event) {
      if (event.nodeId === "task") {
        await new Promise(resolve => setTimeout(resolve, 165));
        console.log("failure observer finished");
      }
    },
    async dispose() {throw new Error("cleanup could not finish");},
  };
}
''')
    definitions = {"start": "boundary", "task": "task", "quick": "quick", "second": "second", "queued": "queued",
                   "join": "boundary", "end": "boundary"}
    data["pipeline"]["nodes"] = [
        {"id": name, "definition_id": f"example.{definition}", "display_name": name, "description": f"Run {name}",
         **({"join_policy": "all"} if name == "join" else {}),
         **({"config": {"max_concurrency": 3}} if name == "start" else {})}
        for name, definition in definitions.items()
    ]
    workers = ("task", "quick", "second", "queued")
    data["pipeline"]["edges"] = [
        *[route("start", name) for name in workers], *[route(name, "join") for name in workers], route("join", "end"),
    ]
    write(config, data)
    cli(tmp_path, "build", *args, "--target", "node", "--profile", "single-esm", "--out-dir", tmp_path / "bundle")
    coordinator = ROOT / "src/vibeflow/targets/javascript/resources/coordination/coordinator.mjs"
    app = write(tmp_path / "app.mjs", f'import {{Coordinator}} from {json.dumps(coordinator.as_uri())};\n' + '''
import {runWorkflowAsync, workflowDescriptor} from "./bundle/index.js";
const scope = new Coordinator();
const started = [];
scope.bind(workflowDescriptor, (inputs, options) => runWorkflowAsync(inputs, {...options, trace: "full", onTrace(event) {
  if (event.kind === "node_start") started.push(event.nodeId);
}}));
try {
  console.log("RESULT " + JSON.stringify({ended: await scope.run(workflowDescriptor.workflow), started}));
} finally {await scope.close();}
''')
    result = command("node", app, cwd=tmp_path)
    payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["started"] == ["start", "task", "quick", "second"], payload
    ended = payload["ended"]
    assert ended["state"] == "failed" and "order calculation failed" in ended["error"]["cause"]["message"]
    assert ["another branch failed"] == [item["cause"]["message"].removeprefix("Error: ") for item in ended["error"]["errors"]]
    assert "cleanup could not finish" in json.dumps(ended["error"]["cleanup_errors"])
    assert "failure observer finished" in result.stdout


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_illegal_lifecycle_promise_is_reported_without_an_unhandled_rejection(tmp_path, toolchain, mode):
    args = _completion_project(tmp_path, toolchain, "run() {return {};}", mode)
    config = args[-1]
    data = json.loads(config.read_text(encoding="utf-8"))
    data["plugins"] = _runtime_plugin(config.parent, [(["node", "browser"], "immediate", "createRuntime")], '''
const publish = phase => {
  if (process.argv[2] === phase) {
    return new Promise((resolve, reject) => setTimeout(() => {
      console.log(phase + " operation settled");
      reject(Error(phase + " operation failed"));
    }, 10));
  }
};
export function createRuntime() {
  return {
    beforeRun() { return publish("beforeRun"); },
    dispose() { return publish("dispose"); },
  };
}
''')
    write(config, data)
    cli(tmp_path, "build", *args, "--target", "node", "--profile", "single-esm", "--out-dir", tmp_path / "bundle")
    app = write(tmp_path / "app.mjs", '''
import * as workflow from "./bundle/index.js";
try {
  if (workflow.runWorkflowAsync) await workflow.runWorkflowAsync({});
  else workflow.runWorkflow({});
  console.log("unexpected success");
} catch (error) {
  console.log(error.code);
  if (error.cause?.cause) console.log(error.cause.cause.message);
}
await new Promise(resolve => setTimeout(resolve, 40));
console.log("application still running");
''')
    for phase, code in (("beforeRun", "VF_RUNTIME_PLUGIN_HOOK"), ("dispose", "VF_RUNTIME_PLUGIN_DISPOSE")):
        lines = command("node", app, phase, cwd=tmp_path).stdout.splitlines()
        assert code in lines and lines[-1] == "application still running", lines
        if mode == "async":
            assert lines[:3] == [f"{phase} operation settled", code, f"{phase} operation failed"], lines


def test_platforms_must_agree_on_node_completion_in_validation_and_build(tmp_path, toolchain):
    args = _completion_project(tmp_path, toolchain, '''implementations: [
    {language: "javascript", targets: ["node"], completion: "immediate",
        source: {kind: "file", ref: "nodes/run.mjs", export: "node"}},
    {language: "javascript", targets: ["browser"], completion: "suspend",
        source: {kind: "file", ref: "nodes/run.mjs", export: "browser"}}
]''', "async")
    write(tmp_path / "workflow/nodes/run.mjs", "export function node() {return {};}\nexport async function browser() {return {};}\n")
    builds = [("build", ["--target", platform, "--profile", "single-esm", "--out-dir", tmp_path / platform])
              for platform in ("node", "browser")]
    for action, flags in [("validate", ["--json"]), *builds]:
        result = cli(tmp_path, action, *args, *flags, success=False)
        report = json.loads(result.stdout)
        assert result.returncode == 1, report
        assert report["code"] == "VF_AOT_CONTRACT_INVALID" and "different completion contracts" in report["error"]


@pytest.mark.parametrize("mode,declared,returned", [
    ("sync", "immediate", "Promise.reject(new Error('rejected work'))"),
    ("async", "immediate", "Promise.resolve({})"),
    ("async", "suspend", "{}"),
])
def test_aot_rejects_return_values_that_violate_completion(tmp_path, toolchain, mode, declared, returned):
    args = _completion_project(tmp_path, toolchain,
                               f'completion: "{declared}", run() {{return {returned};}}', mode)
    bundle = tmp_path / "bundle"
    cli(tmp_path, "build", *args, "--target", "node", "--profile", "single-esm", "--out-dir", bundle)
    request = write(tmp_path / "request.json", {"mode": mode})
    result = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs", bundle / "index.js", request,
                     cwd=tmp_path, success=False)
    payload = json.loads(next(line[8:] for line in result.stdout.splitlines() if line.startswith("FAILURE ")))
    assert result.returncode == 1 and payload["code"] == "VF_COMPLETION_MISMATCH", payload


@pytest.mark.parametrize("pending", [False, True], ids=["value", "promise"])
def test_async_lifecycle_distinguishes_number_named_then_from_promise(tmp_path, toolchain, pending):
    output = {"key": "then", "type": "example.number", "display_name": "Amount"}
    value = "Promise.resolve({then: 17})" if pending else "{then: 17}"
    args = _completion_project(
        tmp_path, toolchain, f"run() {{ return {value}; }}", "sync",
        task_rulesets=[{"rule_id": "vibeflow.async_lifecycle"}],
        task_contract={"provides": [output], "output_semantics": {"then": ["Numeric amount"]}},
    )
    config = args[-1]
    data = json.loads(config.read_text(encoding="utf-8"))
    ref = "plugins/numbers/plugin.mjs"
    data["plugins"] = [{"source": {"kind": "file", "ref": ref}}]
    data["pipeline"]["outputs"] = [
        {"type": "example.number", "as": "amount", "display_name": "Amount", "cardinality": "exactly_one"},
    ]
    write(config, data)
    write(config.parent / ref, '''
import {defineDataSchema, definePlugin} from "@vibeflow/plugin";
export const plugin = definePlugin({id: "example.numbers", resources: [
  defineDataSchema({type_key: "example.number", schema: {type: "number"}}),
]});
''')
    validation = cli(tmp_path, "validate", *args, "--json", success=not pending)
    if pending:
        assert validation.returncode == 1 and "VF_COMPLETION_IMMEDIATE_PROMISE" in validation.stdout
        return
    bundle = tmp_path / "bundle"
    cli(tmp_path, "build", *args, "--target", "node", "--profile", "single-esm", "--out-dir", bundle)
    request = write(tmp_path / "request.json", {"mode": "sync"})
    result = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs", bundle / "index.js", request,
                     cwd=tmp_path)
    payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["output"] == {"amount": 17}


@pytest.fixture(scope="module")
def javascript_builds(tmp_path_factory,toolchain):
    root = tmp_path_factory.mktemp("javascript-math")
    source = example(root / "source", "javascript/workflow_math", toolchain)
    first, *others = dict.fromkeys(row["config"] for row in ROWS)
    configs = source / "project/configs"
    additional = [value for name in others for value in ("--also", configs / f"{name}.jsonc", root / name)]
    result = cli(source, "build", "--workspace", source / "vibeflow_config.jsonc", "--config",
                 configs / f"{first}.jsonc", "--target", "node", "--profile", "single-esm",
                 "--out-dir", root / first, *additional)
    batch = json.loads(result.stdout)
    assert batch["status"] in {"PASS", "CONCERNS"}
    assert [entry["config"] for entry in batch["builds"]] == [str(configs / f"{name}.jsonc") for name in (first, *others)]
    built = {Path(entry["config"]).stem: Path(entry["entry"]) for entry in batch["builds"]}
    shutil.rmtree(source)
    return built


def test_javascript_batch_reports_the_failed_workflow(tmp_path, toolchain):
    source = example(tmp_path / "source", "javascript/workflow_math", toolchain)
    configs = source / "project/configs"
    valid = configs / "linear.jsonc"
    invalid = json.loads(valid.read_text(encoding="utf-8"))
    invalid["pipeline"]["nodes"][1]["definition_id"] = "sandbox.missing"
    bad_config = write(configs / "invalid.jsonc", invalid)
    first, rejected, later = (tmp_path / name for name in ("first", "rejected", "later"))

    result = cli(source, "build", "--workspace", source / "vibeflow_config.jsonc", "--config", valid,
                 "--target", "node", "--profile", "single-esm", "--out-dir", first,
                 "--also", bad_config, rejected, "--also", configs / "nested_loop.jsonc", later, success=False)
    report = json.loads(result.stdout)
    assert result.returncode == 1 and report["status"] == "ERROR"
    completed, failed = report["builds"]
    assert completed["config"] == str(valid) and completed["status"] in {"PASS", "CONCERNS"}
    assert failed["config"] == str(bad_config) and failed["code"] == "NODE.DEFINITION.UNKNOWN"
    assert Path(completed["entry"]).is_file() and not rejected.exists() and not later.exists()


def deployed_cases():
    for row in ROWS:
        # A nested graph in each entry mode exercises every level of public tracing.
        # The remaining graphs exercise their results or diagnostics once.
        traces = ("full", "boundary", "off") if row["config"] in {"nested_override", "nested_async"} else ("full",)
        for trace in traces:
            yield pytest.param(row, trace, id=f"{row['config']}-{row.get('error', 'result')}-{trace}")


@pytest.mark.parametrize("row,trace", tuple(deployed_cases()))
def test_javascript_deployed_results(javascript_builds,tmp_path,row,trace):
    request=write(tmp_path / "request.json",{**row,"options":{"trace":trace},"observe_business":True})
    result=command("node",ROOT / "tests/e2e/applications/javascript_run.mjs",javascript_builds[row["config"]],request,
        cwd=tmp_path,success=not row.get("error"))
    prefix="FAILURE " if row.get("error") else "RESULT "
    payload=json.loads(next(line[len(prefix):] for line in result.stdout.splitlines() if line.startswith(prefix)))
    if row.get("error"):
        assert result.returncode==1 and payload["code"]==row["error"],payload
    else:
        assert payload["asynchronous"]==(row.get("mode")=="async"),payload
        for key,value in row["expected"].items():assert payload["output"][key]==value,payload
        if row["config"] in {"nested_async","detached"}:assert payload["audit"],payload
        kinds={event["kind"] for event in payload["events"]}
        if trace=="off":assert not kinds,payload
        else:
            assert {"run_start","run_end"} <= kinds,payload
            assert ("node_start" in kinds)==(trace=="full"),payload


def test_host_stops_a_waiting_loop_and_runs_its_cleanup_entry(tmp_path, toolchain):
    source = example(tmp_path / "source", "javascript/async_addition", toolchain)
    for name in ("stream", "cleanup"):
        cli(source, "build", "--workspace", source / "vibeflow_config.jsonc",
            "--config", source / f"project/configs/{name}.jsonc", "--out-dir", tmp_path / name,
            "--target", "node", "--profile", "single-esm")
    application = write(tmp_path / "calculator.mjs", '''
import {runWorkflowAsync as stream} from "./stream/index.js";
import {runWorkflowAsync as cleanup} from "./cleanup/index.js";

const inputs = [{a: 4, b: 5}, {a: 7, b: -2}];
const stop = new AbortController();
const receipts = [];
const app_session = {
  session: {
    open() { receipts.push("opened"); },
    close() { receipts.push("closed"); },
  },
  queue: {
    async receive({port}, {signal}) {
      if (port !== "addition.in") throw Error("Unknown input port");
      if (inputs.length) return {value: inputs.shift()};
      return await new Promise((_, reject) => {
        signal.addEventListener("abort", () => {
          receipts.push("receive cancelled");
          reject(signal.reason);
        }, {once: true});
        stop.abort("User closed the calculator");
      });
    },
    send(message) { receipts.push(message); },
  },
};
try {
  await stream({app_session}, {entry:"stream", signal:stop.signal});
} catch (error) {
  receipts.push(error.code);
}
await cleanup({app_session}, {entry:"cleanup"});
console.log(JSON.stringify(receipts));
''')
    result = command("node", application, cwd=tmp_path, timeout=15)
    assert json.loads(result.stdout) == [
        "opened", {"port": "addition.out", "value": 9}, {"port": "addition.out", "value": 5},
        "receive cancelled", "VF_ABORTED", "closed",
    ]


def test_javascript_checks_effective_params_before_publication(tmp_path, toolchain):
    source = example(tmp_path / "site", "javascript/minimal", toolchain)
    path = source / "project/configs/greeting.jsonc"
    project = source / "project/vibeflow_project.jsonc"
    setup = json.loads(project.read_text(encoding="utf-8"))
    setup["architecture"] = {"documents": [{"workflow": "configs/greeting.jsonc", "document": "ARCHITECTURE.jsonc"}]}
    write(project, setup)
    config = json.loads(path.read_text(encoding="utf-8"))
    next(call for call in config["pipeline"]["nodes"] if "prefix" in call.get("config", {}))["config"]["prefix"] = 7
    config["rulesets"] = []
    write(path, config)
    options = ["--workspace", source / "vibeflow_config.jsonc", "--config", path]
    for action, args in (
        ("validate", ["--json"]),
        ("review", []),
        ("build", ["--target", "node", "--profile", "single-esm", "--out-dir", tmp_path / "bundle"]),
    ):
        result = cli(source, action, *options, *args, success=False)
        assert result.returncode == 1 and "VF_AOT_PARAMS" in result.stdout + result.stderr
        assert "prefix" in result.stdout + result.stderr
    assert not (tmp_path / "bundle").exists()


def test_inspect_keeps_roles_per_route_for_the_same_node_pair(tmp_path, toolchain):
    source = example(tmp_path / "site", "javascript/workflow_math", toolchain)
    path = source / "project/configs/edge_roles.jsonc"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["pipeline"]["edges"].append({
        "from": "poison", "to": "consume", "config": {"when": "take_poison == true"},
        "edge_type": "vibeflow.edge.transfer",
    })
    write(path, config)
    inspected = cli(source, "inspect-config", "--workspace", source / "vibeflow_config.jsonc", "--config", path)
    output = json.loads(inspected.stdout)
    routes = {(edge["condition_text"], edge["schedule"], edge["transfer"])
              for edge in output["workflow"]["edges"] if (edge["from"], edge["to"]) == ("poison", "consume")}
    assert routes == {("", True, False), ("take_poison == true", False, True)}
    facts = next(edge for edge in output["architecture"]["workflow"]["edges"]
        if (edge["from"], edge["to"], edge["schedule"]) == ("poison", "consume", True))
    assert facts["transfers"] == []


@pytest.mark.parametrize("mode",["sync","async"])
@pytest.mark.parametrize("variant",["forward","reverse","exact_duplicate","overlap","unconditional"])
def test_conditional_routes_and_unknown_status_control(tmp_path,toolchain,mode,variant):
    source=example(tmp_path / "source","javascript/workflow_math",toolchain)
    path=source / "project/configs/conditional_routes.jsonc"
    config=json.loads(path.read_text(encoding="utf-8"))
    routes=config["pipeline"]["edges"][1:3]
    config["pipeline"]["entry_mode"]=mode
    config["pipeline"]["edges"][1:3]={"forward":routes,"reverse":routes[::-1],"exact_duplicate":[*routes,routes[0]],
        "overlap":[*routes,{**routes[0],"config":{"when":"route != 'failed'"}}],
        "unconditional":[*routes,{**routes[0],"config":{}}]}[variant]
    write(path,config)
    target=tmp_path / "bundle"
    cli(source,"build","--workspace",source / "vibeflow_config.jsonc","--config",path,
        "--target","node","--profile","single-esm","--out-dir",target)
    for event in ("done","failed","unknown"):
        request=write(tmp_path / "request.json",{"mode":mode,"initial":{"event":event},
            "options":{"trace":"full"},"observe_business":True})
        expected_error=event=="unknown" and variant not in {"overlap","unconditional"}
        result=command("node",ROOT / "tests/e2e/applications/javascript_run.mjs",target / "index.js",request,
            cwd=tmp_path,success=not expected_error)
        prefix="FAILURE " if expected_error else "RESULT "
        payload=json.loads(next(line[len(prefix):] for line in result.stdout.splitlines() if line.startswith(prefix)))
        completed=[row for row in payload["events"] if row["kind"]=="node_end" and row["nodeId"]=="finish_call"]
        if expected_error:
            assert payload["code"]=="VF_END_NOT_REACHED" and "expected: end" in payload["message"] and not completed,payload
        else:
            assert payload["output"]=={"result":43} and len(completed)==1,payload


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_repeated_nodeset_calls_keep_parameter_and_trace_paths(tmp_path, toolchain, mode):
    source = example(tmp_path / "source", "javascript/workflow_math", toolchain)
    path = source / "project/configs/nested_override.jsonc"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["nodeset_imports"] = config["nodeset_imports"][:1]
    workflow = config["pipeline"]
    start, nodeset, end = workflow["nodes"]
    def call(name, scale, offset):
        return {**nodeset, "id": name, "definition_id": "sandbox.affine_inner",
                "node_configs": {"math": {"scale": scale, "offset": offset}}}
    branches = [("first", 3, 4), ("second", 7, 2)]
    workflow["entry_mode"] = mode
    workflow["entries"] = {}
    workflow["nodes"] = [{**end, "join_policy": "all"}]
    workflow["edges"] = []
    for name, scale, offset in branches:
        start_id = f"{name}_start"
        workflow["entries"][name] = {"start": start_id}
        workflow["nodes"].extend([{**start, "id": start_id}, call(name, scale, offset)])
        workflow["edges"].extend([route(start_id, name), route(name, end["id"])])
    workflow["outputs"] = [{"type": "sandbox.math.result", "cardinality": "exactly_one",
                            "display_name": "Result", "as": "result"}]
    write(path, config)
    target = tmp_path / "bundle"
    cli(source, "build", "--workspace", source / "vibeflow_config.jsonc", "--config", path,
        "--target", "node", "--profile", "single-esm", "--out-dir", target)
    shutil.rmtree(source)
    app = write(tmp_path / "app.mjs", """
import * as workflow from './bundle/index.js';
const run = workflow.runWorkflowAsync ?? workflow.runWorkflow;
const outputs = await Promise.all(['first', 'second'].map(async entry => {
  const paths = [];
  const result = await run({x: 5}, {entry, trace: 'full', onTrace(event) {
    if (event.kind === 'node_start' && event.nodeId === 'math') paths.push(event.nodePath);
  }});
  return {result, paths};
}));
console.log(JSON.stringify(outputs));
""")
    result = command("node", app, cwd=tmp_path)
    assert json.loads(result.stdout) == [
        {"result": {"result": 19}, "paths": ["first.math"]},
        {"result": {"result": 37}, "paths": ["second.math"]},
    ]


def test_typescript_app_supplies_live_clock(tmp_path,toolchain):
    source=example(tmp_path / "source","javascript/minimal",toolchain)
    target=tmp_path / "bundle"
    build=cli(source,"build","--workspace",source / "vibeflow_config.jsonc","--config",
        source / "project/configs/greeting.jsonc","--target","node","--profile","esm-module","--out-dir",target)
    shutil.rmtree(source)
    request=write(tmp_path / "request.json",{"initial":{"name":"  Ada  "},"mode":"async","session":True})
    entry=json.loads(build.stdout)["entry"]
    result=command("node",ROOT / "tests/e2e/applications/javascript_run.mjs",entry,request,cwd=tmp_path)
    payload=json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["output"]=={"greeting":"Hello, Ada! (2026-01-02T03:04:05Z)"},payload
