"""Exercise the nested formula through real configurations and deployed hosts."""

import json
from pathlib import Path
import sys

import pytest

from .support import ROOT, cli, command, example, findings, serve, write


CASES = {
    "both": (4, -2, {"base": 36, "value": 75, "method": "expanded", "fast": "succeeded", "slow": "succeeded",
                     "terms": {"sum_square": 4, "product": -32, "primary": "succeeded", "backup": "cancelled"}}),
    "hit": (7, 2, {"base": 25, "value": 53, "method": "direct", "fast": "succeeded", "slow": "cancelled"}),
    "error_stop": (-2, 3, {"base": 25, "value": 53, "method": "recovery", "fast": "failed", "slow": "cancelled"}),
    "timeout": (2, 2, {"base": 0, "value": 3, "method": "direct", "fast": "succeeded", "slow": "cancelled"}),
    "continue": (-4, -7, {"base": 9, "value": 21, "method": "expanded", "fast": "failed", "slow": "succeeded",
                          "terms": {"sum_square": 121, "product": 112, "primary": "succeeded", "backup": "cancelled"}}),
    "nested_recover": (-2, -2, {"base": 0, "value": 3, "method": "expanded", "fast": "succeeded", "slow": "succeeded",
                               "terms": {"sum_square": 16, "product": 16, "primary": "failed", "backup": "succeeded"}}),
    "nested_propagate": (3, 1, {"base": 4, "value": 11, "method": "direct", "fast": "succeeded", "slow": "failed"}),
    "nested_timeout": (6, 1, {"base": 25, "value": 53, "method": "expanded", "fast": "succeeded", "slow": "succeeded",
                             "terms": {"sum_square": 49, "product": 24, "primary": "cancelled", "backup": "succeeded"}}),
    "nested_race": (1, -3, {"base": 16, "value": 35, "method": "expanded", "fast": "succeeded", "slow": "succeeded",
                           "terms": {"sum_square": 4, "product": -12, "primary": "cancelled", "backup": "succeeded"}}),
    "cleanup_error": (-3, 0, {"base": 9, "value": 21, "method": "direct", "fast": "succeeded", "slow": "failed",
                             "cleanup_errors": ["primary product cleanup failed"]}),
    "queued": (3, -1, {"base": 16, "value": 35, "method": "direct", "fast": "succeeded", "slow": "cancelled"}),
}


@pytest.fixture(scope="module", params=["python", "javascript"])
def formula(request, tmp_path_factory, toolchain):
    language = request.param
    area = tmp_path_factory.mktemp("managed-formula-" + language)
    source = example(area / "source", language + "/managed_concurrency_math",
                     toolchain if language == "javascript" else None)
    config = source / "project/configs/formula.jsonc"
    args = ("--workspace", source / "vibeflow_config.jsonc", "--config", config)
    cli(source, "validate", *args, "--json")

    def build(name, target="node", build_args=args):
        bundle = area / name
        options = ("--target", target, "--profile", "single-esm") if language == "javascript" else ()
        result = cli(source, "build", *build_args, "--out-dir", bundle, *options)
        return Path(json.loads(result.stdout)["entry"]) if language == "javascript" else bundle

    regular = build("regular")
    queued_config = source / "project/configs/alternatives.jsonc"
    original = queued_config.read_text()
    limited = json.loads(original)
    limited["pipeline"]["nodes"][0]["config"] = {"max_concurrency": 1}
    write(queued_config, limited)
    try:
        queued = build("queued")
    finally:
        write(queued_config, original)
    return language, source, config, args, regular, queued, build


@pytest.mark.parametrize(("language", "suffix", "mapper"), [
    ("python", "py", '    def link_outputs(self, outputs, params):\n        return outputs["result"]\n'),
    ("javascript", "mjs", "  link_outputs(outputs) { return outputs.result; },\n"),
])
def test_missing_link_mapper_is_reported_as_an_invalid_node_definition(tmp_path, toolchain, language, suffix, mapper):
    source = example(tmp_path / "source", language + "/managed_concurrency_math",
                     toolchain if language == "javascript" else None)
    definitions = source / f"project/nodes/formula.{suffix}"
    original = definitions.read_text()
    assert mapper in original
    write(definitions, original.replace(mapper, "", 1))
    result = cli(source, "validate", "--workspace", source / "vibeflow_config.jsonc",
                 "--config", source / "project/configs/formula.jsonc", "--json", success=False)
    assert result.returncode == 1
    assert any(item["code"] == "DESCRIPTOR.INVALID" and "link_outputs" in item["message"]
               for item in findings(result)), result.stdout
    assert "RULE.EXECUTION" not in result.stdout


def input_for(case):
    x, y, _ = CASES[case]
    return {"problem": {"x": x, "y": y, "scenario": case}}


def execute(formula, tmp_path, initial, *, queued=False, source_mode=False, success=True, bundle=None):
    language, _, config, args, regular, limited, _ = formula
    entry = bundle if bundle is not None else limited if queued else regular
    request = write(tmp_path / "request.json", {
        "mode": "async", "initial": initial, "workspace": str(args[1]),
        "runtime_options": {"trace": "full"}, "observe_business": True, "options": {"trace": "full"},
    })
    if language == "python":
        runs = tmp_path / "runs"
        result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                         "source" if source_mode else "bundle", config if source_mode else entry, request, runs,
                         cwd=tmp_path, env=None if source_mode else {"PYTHONPATH": None}, success=success, timeout=30)
        trace, = runs.glob("*/runtime_trace.jsonl")
        rows = [json.loads(line) for line in trace.read_text().splitlines()]
        events = [(row["kind"], ".".join(row.get("path", ()))) for row in rows]
    else:
        result = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs", entry, request,
                         cwd=tmp_path, success=success, timeout=30)
    prefix = "RESULT " if success else "FAILURE "
    payload = json.loads(next(line[len(prefix):] for line in result.stdout.splitlines() if line.startswith(prefix)))
    if language == "javascript":
        events = [(row.get("event") if row["kind"] == "node_trace" else row["kind"], row.get("nodePath", ""))
                  for row in payload["events"]]
    return payload.get("outputs", payload.get("output")) if success else result, events


def assert_formula_path(events, case):
    names = {path for _, path in events}
    kind = "node" if ("node", "formula.done") in events else "node_end"
    assert events.count((kind, "formula.done")) == 1
    assert events.index((kind, "formula.done")) < events.index((kind, "check"))
    assert events.index((kind, "check")) < events.index((kind, "offset"))
    assert ("recover" in names) is (CASES[case][2]["method"] == "recovery")
    if case == "queued":
        assert not any(path.startswith("formula.slow") for path in names)
        return
    closed = [(path, index) for index, (event, path) in enumerate(events) if event == "formula_source_closed"]
    assert [path for path, _ in sorted(closed)] == ["formula.slow.terms.backup", "formula.slow.terms.slow"]
    assert max(index for _, index in closed) < events.index((kind, "formula.done"))
    if CASES[case][2]["method"] == "expanded":
        assert events.count((kind, "formula.slow.terms.done")) == 1
        assert max(index for _, index in closed) < events.index((kind, "formula.slow.terms.done"))
        assert events.index((kind, "formula.slow.terms.done")) < events.index((kind, "formula.slow.subtract"))
    else:
        assert (kind, "formula.slow.terms.done") not in events
        assert (kind, "formula.slow.subtract") not in events


@pytest.mark.parametrize("case", CASES)
def test_managed_formula(formula, tmp_path, case):
    outputs, events = execute(formula, tmp_path, input_for(case), queued=case == "queued")
    assert outputs == {"result": CASES[case][2]}
    assert_formula_path(events, case)


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_review_managed_formula_with_conditional_routes(language, tmp_path, toolchain, browser_runtime):
    source = example(tmp_path / "source", language + "/managed_concurrency_math",
                     toolchain if language == "javascript" else None)
    write(source / "project/vibeflow_project.jsonc", {
        "project_target": language,
        "architecture": {"documents": [{"workflow": "configs/formula.jsonc", "document": "ARCHITECTURE.jsonc"}]},
    })
    preview = tmp_path / "preview"
    cli(source, "review", "--workspace", source / "vibeflow_config.jsonc",
        "--config", source / "project/configs/formula.jsonc", "--preview-root", preview)
    command("node", ROOT / "tests/e2e/browser/managed_formula.cjs", browser_runtime / "package.json",
            preview / "vibeflow-preview.html", cwd=tmp_path)


def test_condition_selects_one_parallel_group(formula, tmp_path, browser_runtime):
    language, source, config, args, _, _, build = formula
    grouped = config.with_name("conditional_groups.jsonc")
    grouped_args = (*args[:-1], grouped)
    validation = cli(source, "validate", *grouped_args, "--json")
    assert not any(item["code"].startswith(("GRAPH.MAINLINE.", "GRAPH.JOIN."))
                   for item in findings(validation)), validation.stdout
    entry = build("conditional-groups", build_args=grouped_args)

    groups = {
        "expanded": {"square", "product", "expanded_join"},
        "managed": {"race", "offset", "managed_join"},
    }
    for group, x, y, scenario, expected in [
        ("expanded", 4, -2, "both", 75),
        ("managed", 4, -2, "both", 75),
        ("managed", 6, 1, "nested_timeout", 53),
    ]:
        run = tmp_path / (group + "-" + scenario)
        run.mkdir()
        result, events = execute(formula, run, {
            "problem": {"x": x, "y": y, "scenario": scenario}, "group_mode": group,
        }, bundle=entry)
        assert result == {"result": expected}
        completions = {"node", "link_exit"} if language == "python" else {"node_end"}
        completed = [name for event, name in events if event in completions]
        join = group + "_join"
        assert groups[group] <= set(completed)
        assert groups["managed" if group == "expanded" else "expanded"].isdisjoint(name for _, name in events)
        assert completed.count(join) == completed.count("end") == 1
        assert all(completed.index(task) < completed.index(join) for task in groups[group] - {join})
        assert completed.index(join) < completed.index("end")
        if group == "managed":
            assert "race.slow.terms.done" in completed

    root = source / "project/vibeflow_project.jsonc"
    original = root.read_text(encoding="utf-8")
    preview = tmp_path / "preview"
    try:
        write(root, {**json.loads(original), "architecture": {"documents": [
            {"workflow": "configs/conditional_groups.jsonc", "document": "CONDITIONAL_GROUPS_ARCHITECTURE.jsonc"},
        ]}})
        cli(source, "review", *grouped_args, "--preview-root", preview)
    finally:
        write(root, original)
    command("node", ROOT / "tests/e2e/browser/conditional_groups.cjs", browser_runtime / "package.json",
            preview / "vibeflow-preview.html", cwd=tmp_path)


def test_shared_outlet_preserves_mixed_conditions_and_branch_labels(tmp_path, browser_runtime):
    source = example(tmp_path / "source", "python/managed_concurrency_math")
    project = source / "project"
    config = project / "configs/conditional_groups.jsonc"
    workflow = json.loads(config.read_text(encoding="utf-8"))
    workflow["plugins"].append({"source": {"kind": "file", "ref": "plugins/diagram_edge/plugin.py"}})
    for edge in workflow["pipeline"]["edges"]:
        if edge["from"] == "choose":
            key, value = edge["config"]["when"].split(" == ")
            edge.update(edge_type="diagram.shared", config={"key": key, "value": value.strip("'")})
    write(config, workflow)
    write(project / "plugins/diagram_edge/plugin.py", '''from vibeflow.targets.python.sdk import Plugin, edge_type

def bind(config):
    return {"condition": {"key": config["key"], "operator": "==", "literal": config["value"]}}

branch = edge_type(
    id="diagram.shared", bind=bind,
    produces=({"fact": "target.trigger"}, {"fact": "target.input"}),
    runtime={"kind": "file", "ref": "runtime.py", "export": "decide"},
    presentation={
        "lines": ["说明保留在分支上"],
        "show_condition": True,
        "line": {"stroke": "#7c3aed", "arrow": "open"},
        "shared_outlet": {"label": "共同出线", "line": {"stroke": "#d14d00"},
                          "junction": {"fill": "#d14d00", "radius": 4}},
    },
)
plugin = Plugin(id="diagram.edges", resources=(branch,))
''')
    write(project / "plugins/diagram_edge/runtime.py", '''
def decide(edge):
    return {"trigger": True, "outputs": edge.available}
''')
    write(project / "vibeflow_project.jsonc", {
        "project_target": "python",
        "architecture": {"documents": [{"workflow": "configs/conditional_groups.jsonc", "document": "ARCHITECTURE.jsonc"}]},
    })
    preview = tmp_path / "preview"
    cli(source, "review", "--workspace", source / "vibeflow_config.jsonc",
        "--config", config, "--preview-root", preview)
    command("node", ROOT / "tests/e2e/browser/shared_outlet.cjs", browser_runtime / "package.json",
            preview / "vibeflow-preview.html", cwd=tmp_path)


def test_conditional_managed_dispatch_is_rejected(formula):
    _, source, config, args, *_ = formula
    body = config.with_name("alternatives.jsonc")
    original = body.read_text(encoding="utf-8")
    definition = json.loads(original)
    definition["pipeline"]["edges"][0]["config"] = {"when": "problem == 'expanded'"}
    try:
        write(body, definition)
        rejected = cli(source, "validate", *args[:-1], config.with_name("conditional_groups.jsonc"),
                       "--json", success=False)
        assert rejected.returncode == 1 and "CONFIG.CONCURRENT.BODY" in rejected.stdout
        assert "managed dispatch and settlement edges must be unconditional" in rejected.stdout
    finally:
        write(body, original)


def test_single_managed_task_with_immediate_policy(formula, tmp_path):
    language, source, config, _, _, _, build = formula
    extension = "py" if language == "python" else "mjs"
    nodes = source / f"project/nodes/formula.{extension}"
    body = config.parent / "alternatives.jsonc"
    original_nodes, original_body, original_config = (path.read_text() for path in (nodes, body, config))
    policy = '''

@node(id="managed_math.immediate", node_type="vibeflow.type.concurrent", rulesets=[],
      contract=contract(("problem",), selection="selection"), link_adapter=True)
class ImmediatePolicy(LinkedFormula):
    def run_pure(self, inputs, params):
        def manage(tasks):
            if not tasks.cancel("fast"):
                raise ArithmeticError("the direct calculation was not cancelled")
            return {"selection": {"method": "recovery"}}
        return {"manage_tasks": manage}
''' if language == "python" else '''

export const immediatePolicy = defineNode({
  ...linked, id: "managed_math.immediate", contract: contract(["problem"], {selection: "selection"}),
  run() {
    return {manage_tasks(tasks) {
      if (!tasks.cancel("fast")) throw new Error("the direct calculation was not cancelled");
      return {selection: {method: "recovery"}};
    }};
  },
});
'''
    definition = json.loads(original_body)
    pipeline = definition["pipeline"]
    pipeline["nodes"] = [call for call in pipeline["nodes"] if call["id"] != "slow"]
    pipeline["edges"] = [edge for edge in pipeline["edges"] if "slow" not in (edge["from"], edge["to"])]
    next(call for call in pipeline["nodes"] if call["id"] == "done").pop("join_policy")
    pipeline["outputs"] = [port for port in pipeline["outputs"] if port["type"] == "direct"]
    definition["provides"] = [port for port in definition["provides"] if port["type"] == "direct"]
    workflow = json.loads(original_config)
    next(call for call in workflow["pipeline"]["nodes"] if call["id"] == "formula")["definition_id"] = "managed_math.immediate"
    try:
        write(nodes, original_nodes + policy)
        write(body, definition)
        write(config, workflow)
        bundle = build("single-task")
    finally:
        write(nodes, original_nodes)
        write(body, original_body)
        write(config, original_config)
    outputs, events = execute(formula, tmp_path, input_for("hit"), bundle=bundle)
    assert outputs == {"result": {"base": 25, "value": 53, "method": "recovery"}}
    assert not any(path == "formula.fast" for _, path in events)
    assert any(path == "formula.done" for _, path in events)


def test_managed_join_can_receive_initial_input_from_start(formula, tmp_path):
    language, source, config, _, _, _, build = formula
    extension = "py" if language == "python" else "mjs"
    nodes = source / f"project/nodes/formula.{extension}"
    body = config.parent / "alternatives.jsonc"
    original_nodes, original_body = (path.read_text() for path in (nodes, body))
    terminal = '''

@node(id="managed_math.input_end", node_type="vibeflow.type.terminal", rulesets=[], contract=contract(("problem",)))
class InputEnd(Terminal):
    pass
''' if language == "python" else '''

export const inputEnd = defineNode({
  id: "managed_math.input_end", node_type: "vibeflow.type.terminal", rulesets: [],
  contract: contract(["problem"]),
  run() { return {}; },
});
'''
    definition = json.loads(original_body)
    pipeline = definition["pipeline"]
    next(call for call in pipeline["nodes"] if call["id"] == "done")["definition_id"] = "managed_math.input_end"
    pipeline["edges"].append({"from": "begin", "to": "done", "edge_type": "vibeflow.edge.schedule"})
    try:
        write(nodes, original_nodes + terminal)
        write(body, definition)
        bundle = build("join-initial-input")
    finally:
        write(nodes, original_nodes)
        write(body, original_body)
    outputs, events = execute(formula, tmp_path, input_for("hit"), bundle=bundle)
    assert outputs == {"result": CASES["hit"][2]}
    assert_formula_path(events, "hit")


def test_propagated_error_drains_the_nested_group(formula, tmp_path):
    failed, events = execute(formula, tmp_path, {"problem": {"x": 9, "y": -3, "scenario": "propagate"}}, success=False)
    assert failed.returncode and "direct difference calculation failed" in failed.stdout + failed.stderr
    closed = {path for kind, path in events if kind == "formula_source_closed"}
    assert closed == {"formula.slow.terms.slow", "formula.slow.terms.backup"}
    assert not any(path in {"formula.done", "offset"} for _, path in events)


@pytest.fixture(scope="module")
def broken_formula(formula):
    language, source, config, _, _, _, build = formula
    extension = "py" if language == "python" else "mjs"
    nodes = source / f"project/nodes/formula.{extension}"
    body = config.parent / "alternatives.jsonc"
    original_nodes, original_body, original_config = (path.read_text() for path in (nodes, body, config))
    definitions = '''

@node(id="managed_math.broken_start", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class BrokenStart:
    async def run_pure(self, inputs, params):
        await asyncio.sleep(.04)
        raise ArithmeticError("linked body failed")


@node(id="managed_math.broken_group", node_type="vibeflow.type.concurrent", rulesets=[],
      contract=contract(("problem",), selection="selection"), link_adapter=True)
class BrokenGroup(LinkedFormula):
    def run_pure(self, inputs, params):
        scenario = value(inputs, "problem")["scenario"]

        async def manage(tasks):
            if scenario == "cancel_only":
                await tasks.wait("fast")
                return {}
            try:
                await tasks.wait("fast")
            finally:
                if scenario == "delayed":
                    await asyncio.sleep(.02)
                raise ArithmeticError("manager cleanup failed")
        return {"manage_tasks": manage}
''' if language == "python" else '''

import {setTimeout as waitForTimer} from "node:timers/promises";

export const brokenStart = defineNode({
  id: "managed_math.broken_start", node_type: "vibeflow.type.terminal", rulesets: [],
  completion: "suspend", contract: {},
  async run() { await pause(40); throw new Error("linked body failed"); },
});

export const brokenGroup = defineNode({
  ...linked, id: "managed_math.broken_group", contract: contract(["problem"], {selection: "selection"}),
  run(inputs) {
    const {scenario} = value(inputs, "problem");
    return {async manage_tasks({signal}) {
      if (scenario === "cancel_only") {
        await waitForTimer(1500, undefined, {signal});
        return {};
      }
      try {
        if (!signal.aborted) await new Promise(resolve => signal.addEventListener("abort", resolve, {once: true}));
        signal.throwIfAborted();
      } finally {
        if (scenario === "delayed") await pause(20);
        throw new Error("manager cleanup failed");
      }
    }};
  },
});
'''
    modified_body = json.loads(original_body)
    modified_body["pipeline"]["nodes"][0]["definition_id"] = "managed_math.broken_start"
    modified_config = json.loads(original_config)
    group = next(node for node in modified_config["pipeline"]["nodes"] if node["id"] == "formula")
    group["definition_id"] = "managed_math.broken_group"
    try:
        write(nodes, original_nodes + definitions)
        write(body, modified_body)
        write(config, modified_config)
        return build("manager-cleanup")
    finally:
        write(nodes, original_nodes)
        write(body, original_body)
        write(config, original_config)


@pytest.mark.parametrize(("scenario", "cleanup_errors"), [
    ("cancel_only", []),
    ("immediate", ["manager cleanup failed"]),
    ("delayed", ["manager cleanup failed"]),
])
def test_body_failure_reports_only_actual_manager_cleanup_errors(formula, broken_formula, tmp_path, scenario,
                                                        cleanup_errors):
    failed, events = execute(formula, tmp_path, {"problem": {"x": 3, "y": 1, "scenario": scenario}},
                             success=False, bundle=broken_formula)
    report = json.loads(next(line[8:] for line in failed.stdout.splitlines() if line.startswith("FAILURE ")))
    assert "linked body failed" in (report.get("cause") or report["message"]), report
    assert report["cleanup_errors"] == cleanup_errors, report
    assert report["execution_errors"] == [], report
    assert not any(path in {"formula.done", "offset"} for _, path in events)


def test_javascript_reports_both_managed_route_failures(tmp_path, toolchain):
    source = example(tmp_path / "source", "javascript/managed_concurrency_math", toolchain)
    configs = source / "project/configs"
    nodes = source / "project/nodes/formula.mjs"
    write(nodes, nodes.read_text() + '''

export const quickDirect = defineNode({
  id: "managed_math.quick_direct", node_type: "vibeflow.type.process", rulesets: [],
  contract: contract(["problem"], {direct: "direct"}),
  run() { return {direct: 4}; },
});
export const quickExpanded = defineNode({
  id: "managed_math.quick_expanded", node_type: "vibeflow.type.process", rulesets: [],
  contract: contract(["problem"], {expanded: "expanded"}),
  run() { return {expanded: {base: 4}}; },
});
''')
    body = configs / "alternatives.jsonc"
    graph = json.loads(body.read_text())
    definitions = {"fast": "managed_math.quick_direct", "slow": "managed_math.quick_expanded"}
    for call in graph["pipeline"]["nodes"]:
        if call["id"] in definitions:
            call["definition_id"] = definitions[call["id"]]
    write(body, graph)
    result = cli(source, "build", "--workspace", source / "vibeflow_config.jsonc", "--config", configs / "formula.jsonc",
                 "--out-dir", tmp_path / "bundle", "--target", "node", "--profile", "single-esm")
    entry = Path(json.loads(result.stdout)["entry"])
    driver = write(tmp_path / "drive.mjs", '''
import {pathToFileURL} from "node:url";
const {runWorkflowAsync} = await import(pathToFileURL(process.argv[2]).href);
const attempted = [];
try {
  await runWorkflowAsync({problem: {x: 3, y: 1, scenario: "both"}}, {
    trace: "full",
    onTrace(event) {
      if (event.kind === "edge_activated" && event.path.join(".") === "formula" && event.target === "done") {
        attempted.push(event.source);
        throw new Error("could not trace " + event.source);
      }
    },
  });
} catch (error) {
  console.log(JSON.stringify({
    attempted, code: error.code, primary: error.cause?.message,
    execution: (error.executionErrors ?? []).map(item => item.cause?.message),
    cleanup: (error.cleanupErrors ?? []).map(item => item.cause?.message),
  }));
  process.exitCode = 1;
}
''')
    failed = command("node", driver, entry, cwd=tmp_path, success=False, timeout=30)
    report = json.loads(failed.stdout)
    assert failed.returncode == 1 and report["code"] == "VF_TRACE_SINK_FAILED", report
    assert set(report["attempted"]) == {"fast", "slow"}, report
    first, second = report["attempted"]
    assert report["primary"] == f"could not trace {first}", report
    assert report["execution"] == [f"could not trace {second}"], report
    assert report["cleanup"] == [], report


def test_public_source_or_browser_formula(formula, tmp_path, browser_runtime):
    language, _, _, _, _, _, build = formula
    scenarios = ("both", "nested_recover", "nested_propagate", "nested_timeout", "nested_race", "hit",
                 "error_stop", "cleanup_error")
    if language == "python":
        for case in scenarios:
            run_dir = tmp_path / case
            run_dir.mkdir()
            outputs, events = execute(formula, run_dir, input_for(case), source_mode=True)
            assert outputs == {"result": CASES[case][2]}
            assert_formula_path(events, case)
        return
    entry = build("browser", "browser")
    relative = "./" + entry.relative_to(entry.parents[1]).as_posix()
    page = write(entry.parents[1] / "formula.html", """
<meta charset="utf-8">
<button id="run">Evaluate the formulas</button>
<pre id="result"></pre>
<script type="module">
import {runWorkflowAsync} from ENTRY;
document.querySelector("#run").addEventListener("click", async () => {
  try {
    const results = await Promise.all(INPUTS.map(input => runWorkflowAsync(input)));
    document.querySelector("#result").textContent = JSON.stringify(results);
  } catch (error) {
    document.querySelector("#result").textContent = JSON.stringify({error: error.message});
  }
});
</script>
""".replace("ENTRY", json.dumps(relative)).replace("INPUTS", json.dumps([input_for(case) for case in scenarios])))
    with serve(page.parent) as url:
        response = command("node", ROOT / "tests/e2e/browser/application.cjs", browser_runtime / "package.json",
                           url + "/" + page.name, cwd=tmp_path, timeout=30)
    assert json.loads(response.stdout) == [{"result": CASES[case][2]} for case in scenarios]


def test_rejects_sync_entry_and_incomplete_nested_join(formula):
    _, source, config, args, _, _, _ = formula
    original = config.read_text()
    synchronous = json.loads(original)
    synchronous["pipeline"]["entry_mode"] = "sync"
    write(config, synchronous)
    try:
        rejected = cli(source, "validate", *args, "--json", success=False)
        codes = {json.loads(rejected.stdout).get("code"), *(item["code"] for item in findings(rejected))}
        assert rejected.returncode and "CONFIG.CONCURRENT.ASYNC_REQUIRED" in codes, rejected.stdout
    finally:
        write(config, original)
    terms_config = config.parent / "terms.jsonc"
    original = terms_config.read_text()
    incomplete = json.loads(original)
    incomplete["pipeline"]["nodes"][-1].pop("join_policy")
    write(terms_config, incomplete)
    try:
        rejected = cli(source, "validate", *args, "--json", success=False)
        codes = {json.loads(rejected.stdout).get("code"), *(item["code"] for item in findings(rejected))}
        messages = [item["message"] for item in findings(rejected)]
        messages.append(json.loads(rejected.stdout).get("error", ""))
        assert rejected.returncode and "CONFIG.CONCURRENT.BODY" in codes and any(
            "node 'terms'" in message and "directly to the all-join end" in message for message in messages
        ), rejected.stdout
    finally:
        write(terms_config, original)


def test_rejects_required_input_from_a_cancellable_task(formula):
    language, source, config, args, _, _, _ = formula
    extension = "py" if language == "python" else "mjs"
    paths = (source / f"project/nodes/formula.{extension}", config.parent / "alternatives.jsonc")
    nodes, body = (path.read_text() for path in paths)
    terminal = '''

@node(id="managed_math.required_end", node_type="vibeflow.type.terminal", rulesets=[], contract=contract(("expanded",)))
class RequiredEnd(Terminal):
    pass
''' if language == "python" else '''

export const requiredEnd = defineNode({
  id: "managed_math.required_end", node_type: "vibeflow.type.terminal", rulesets: [],
  contract: contract(["expanded"]),
  run() { return {}; },
});
'''
    modified = json.loads(body)
    modified["pipeline"]["nodes"][-1]["definition_id"] = "managed_math.required_end"
    for route in modified["pipeline"]["edges"]:
        if route["from"] == "slow" and route["to"] == "done":
            route["edge_type"] = "vibeflow.edge.schedule_transfer"
    write(paths[0], nodes + terminal)
    write(paths[1], modified)
    try:
        rejected = cli(source, "validate", *args, "--json", success=False)
        report = json.loads(rejected.stdout)
        messages = [report.get("error", ""), *(item["message"] for item in findings(rejected))]
        assert rejected.returncode and any(
            "the all-join end must accept branches that settle without output" in message for message in messages
        ), (report.get("status"), messages)
    finally:
        write(paths[0], nodes)
        write(paths[1], body)


@pytest.mark.parametrize("boundary", ["begin", "done"])
def test_rejects_non_executable_concurrent_boundary_without_optional_rules(formula, boundary):
    language, source, config, args, *_ = formula
    extension = "py" if language == "python" else "mjs"
    nodes = source / f"project/nodes/formula.{extension}"
    body = config.parent / "alternatives.jsonc"
    original_nodes, original_body = nodes.read_text(), body.read_text()
    process = '''

@node(id="managed_math.noop", node_type="vibeflow.type.process", rulesets=[], contract={})
class Noop(Terminal):
    pass
''' if language == "python" else '''

export const noop = defineNode({
  id: "managed_math.noop", node_type: "vibeflow.type.process", rulesets: [], contract: {},
  run() { return {}; },
});
'''
    modified = json.loads(original_body)
    modified["rulesets"] = []
    call = next(node for node in modified["pipeline"]["nodes"] if node["id"] == boundary)
    call["definition_id"] = "managed_math.noop"
    try:
        write(nodes, original_nodes + process)
        write(body, modified)
        rejected = cli(source, "validate", *args, "--json", success=False)
        report = json.loads(rejected.stdout)
        codes = {report.get("code"), *(item["code"] for item in findings(rejected))}
        assert rejected.returncode and "CONFIG.CONCURRENT.BODY" in codes, rejected.stdout
        assert "needs one executable start and one executable end" in rejected.stdout
    finally:
        write(nodes, original_nodes)
        write(body, original_body)
