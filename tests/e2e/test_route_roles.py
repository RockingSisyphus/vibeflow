"""Workflows with independent control and data routes in source and AOT."""

import json
from pathlib import Path
import sys

import pytest

from .host_projects import register
from .support import ROOT, cli, command, findings, route, serve, write


def _call(name, definition=None, **fields):
    return {"id": name, "definition_id": f"route.{definition or name}",
            "display_name": name, "description": f"Run {name}", **fields}


def _control(source, target):
    return route(source, target, transfer=False)


def _project(root, language, toolchain, *, flag=True):
    workspace = register(root, language)
    suffix = "py" if language == "python" else "mjs"
    if language == "javascript":
        (root / "node_modules").symlink_to(toolchain / "node_modules", target_is_directory=True)
        write(root / "package.json", {"type": "module", "private": True})
    contracts = {
        "terminal": {},
        "relay": {},
        "choose": {"provides": [{"key": "flag", "type": "route.flag", "display_name": "Flag"}],
                   "output_semantics": {"flag": ["Select the route around the calculation"]}},
        "produce": {"provides": [{"key": "number", "type": "route.number", "display_name": "Number"}],
                    "output_semantics": {"number": ["Input to the calculation"]}},
        "consume": {
            "requires": [{"type": "route.number", "cardinality": "exactly_one", "display_name": "Number"}],
            "input_semantics": {"route.number": ["Number to double"]},
            "provides": [{"key": "doubled", "type": "route.doubled", "display_name": "Doubled"}],
            "output_semantics": {"doubled": ["Twice the available number"]},
            "params_schema": {"local": {"type": "object"}},
            "params_defaults": {"local": {"visits": []}},
        },
    }
    if language == "python":
        lines = ["from vibeflow.targets.python.sdk import node"]
        runs = {"produce": 'return {"number": 3}', "choose": f"return {dict(flag=flag)!r}",
                "consume": 'return {"doubled": 2 * inputs["route.number"]["value"]}'}
        plugin = '''from vibeflow.targets.python.sdk import Plugin, data_schema
plugin = Plugin(id="route.schema", resources=[
    data_schema(type_key="route.flag", schema={"type": "FLAG_TYPE"}),
    data_schema(type_key="route.number", schema={"type": "integer"}),
    data_schema(type_key="route.doubled", schema={"type": "integer"}),
])
'''
    else:
        lines = ['import {defineNode} from "@vibeflow/plugin";']
        runs = {"produce": "return {number: 3};", "choose": f"return {json.dumps(dict(flag=flag))};", "consume": '''
    const local = params.local.visits;
    const shared = params._global.shared.visits;
    const doubled = 2 * inputs["route.number"].value + local.length + shared.length;
    local.push("visited");
    shared.push("visited");
    return {doubled};
'''}
        plugin = '''import {definePlugin, defineDataSchema} from "@vibeflow/plugin";
export const plugin = definePlugin({id: "route.schema", resources: [
    defineDataSchema({type_key: "route.flag", schema: {type: "FLAG_TYPE"}}),
    defineDataSchema({type_key: "route.number", schema: {type: "integer"}}),
    defineDataSchema({type_key: "route.doubled", schema: {type: "integer"}}),
]});
'''
    for name, contract in contracts.items():
        kind = "terminal" if name == "terminal" else "process"
        descriptor = {"id": f"route.{name}", "node_type": f"vibeflow.type.{kind}", "contract": contract, "rulesets": []}
        if language == "python":
            lines.append(f"@node(**{descriptor!r})\nclass {name.title()}:\n"
                         f'    def run_pure(self, inputs, params):\n        {runs.get(name, "return {}")}')
        else:
            lines.append(f"export const {name} = defineNode({{...{json.dumps(descriptor)}, "
                         f'run(inputs, params) {{{runs.get(name, "return {};")}}}}});')
    write(root / f"nodes/steps.{suffix}", "\n\n".join(lines) + "\n")
    ref = f"plugins/schema/plugin.{suffix}"
    write(root / ref, plugin.replace("FLAG_TYPE", "boolean" if isinstance(flag, bool) else "string"))
    return workspace, {
        "plugins": [{"source": {"kind": "file", "ref": ref}}],
        "global_config": {"config": {"shared": {"visits": []}}},
    }


@pytest.mark.parametrize("language", ["python", "javascript"])
@pytest.mark.parametrize(("wire", "code", "location"), [
    (["produce", "consume"], "EDGE_PAIR", "pipeline.edges[5]"),
    ({"from": "produce", "to": "consume", "transfer": True}, "EDGE_SCHEDULE", "pipeline.edges[5].schedule"),
    ({"from": "produce", "to": "consume", "schedule": True}, "EDGE_TRANSFER", "pipeline.edges[5].transfer"),
    (route("produce", "consume", schedule=False, transfer=False), "EDGE_ROLES", "pipeline.edges[5]"),
])
def test_ambiguous_routes_are_rejected_before_build(tmp_path, toolchain, language, wire, code, location):
    root = tmp_path / "example"
    workspace, config = _project(root, language, toolchain)
    _conditional_graph(config, wire)
    path = write(root / "workflow.jsonc", config)
    args = ["--workspace", workspace, "--config", path]
    target = [] if language == "python" else ["--target", "node", "--profile", "single-esm"]
    bundle = tmp_path / "bundle"
    for action, options in (("validate", ["--json"]), ("build", ["--out-dir", bundle, *target])):
        result = cli(tmp_path, action, *args, *options, success=False)
        assert result.returncode == 1 and f"CONFIG.SCHEMA.{code}" in result.stdout
        assert location in result.stdout
    assert not bundle.exists()


def _conditional_graph(config, wire):
    config.update(rulesets=[], pipeline={
        "nodes": [_call("start", "terminal"), _call("produce"), _call("choose"),
                  _call("consume"), _call("end", "terminal")],
        "edges": [_control("start", "produce"), _control("produce", "choose"),
                  route("choose", "consume", transfer=False, when="flag == false"),
                  route("choose", "end", transfer=False, when="flag == true"),
                  _control("consume", "end"), wire],
        "outputs": [{"type": "route.doubled", "as": "answer", "cardinality": "optional_one", "display_name": "Answer"}],
    })


@pytest.mark.parametrize("language", ["python", "javascript"])
@pytest.mark.parametrize("named", [False, True])
def test_control_and_required_data_cannot_wait_on_each_other(tmp_path, toolchain, language, named):
    root = tmp_path / "example"
    workspace, config = _project(root, language, toolchain)
    pipeline = {
        "nodes": [_call("start", "terminal"), _call("consume"), _call("produce"), _call("end", "terminal")],
        "edges": [_control("start", "consume"), _control("consume", "produce"), _control("produce", "end"),
                  route("produce", "consume", schedule=False)],
        "outputs": [{"type": "route.doubled", "as": "answer", "cardinality": "optional_one", "display_name": "Answer"}],
    }
    if named:
        pipeline["entries"] = {"calculate": {"start": "start"}}
    path = write(root / "workflow.jsonc", {**config, "rulesets": [], "pipeline": pipeline})
    args = ["--workspace", workspace, "--config", path]
    target = [] if language == "python" else ["--target", "node", "--profile", "single-esm"]
    for action, flags in [("validate", ["--json"]), ("build", ["--out-dir", tmp_path / "bundle", *target])]:
        rejected = cli(tmp_path, action, *args, *flags, success=False)
        assert rejected.returncode == 1 and "GRAPH.READINESS.DEADLOCK" in rejected.stdout, rejected.stdout
        assert "consume" in rejected.stdout and "produce" in rejected.stdout
    assert not (tmp_path / "bundle").exists()

    # A public input can make the same control and transfer roles executable.
    pipeline["inputs"] = [{"key": "seed", "type": "route.number", "required": True, "display_name": "Seed"}]
    write(path, {**config, "rulesets": [], "pipeline": pipeline})
    cli(tmp_path, "validate", *args, "--json")


@pytest.mark.parametrize("host", ["python", "python-bundle", "node", "browser"])
def test_data_only_route_does_not_start_an_unselected_branch(tmp_path, toolchain, browser_runtime, host):
    root = tmp_path / "example"
    python = host.startswith("python")
    workspace, config = _project(root, "python" if python else "javascript", toolchain)
    for schedules, expected in [(False, {}), (True, {"answer": 6})]:
        _conditional_graph(config, route("produce", "consume", schedule=schedules))
        path = write(root / f"schedule-{schedules}.jsonc", config)
        assert _run_project(tmp_path, host, workspace, path, "sync", browser_runtime) == expected


@pytest.mark.parametrize("mode", ["sync", "async"])
@pytest.mark.parametrize("host", ["python", "python-bundle", "node", "browser"])
def test_selected_branch_without_its_required_input_fails_even_if_end_ran(
    tmp_path, toolchain, browser_runtime, host, mode,
):
    root = tmp_path / "example"
    language = "python" if host.startswith("python") else "javascript"
    workspace, config = _project(root, language, toolchain)
    config.update(rulesets=["vibeflow.workflow"], pipeline={
        "entry_mode": mode,
        "nodes": [_call("start", "terminal"), _call("choose"), _call("produce"),
                  _call("consume"), _call("end", "terminal")],
        "edges": [_control("start", "choose"),
                  route("choose", "consume", transfer=False, when="flag == true"),
                  route("choose", "produce", transfer=False, when="flag == false"),
                  route("produce", "consume", schedule=False),
                  _control("choose", "end"), _control("produce", "end"), _control("consume", "end")],
        "outputs": [{"type": "route.doubled", "as": "answer",
                     "cardinality": "optional_one", "display_name": "Answer"}],
    })
    path = write(root / "missing-input.jsonc", config)
    failure = _run_project(tmp_path, host, workspace, path, mode, browser_runtime, fails=True)
    assert "consume" in failure and "route.number" in failure and "got 0" in failure


@pytest.mark.parametrize("host", ["python-bundle", "node"])
def test_quoted_comparison_tokens_do_not_change_edge_conditions(tmp_path, toolchain, host):
    root = tmp_path / "example"
    flag = "ready != waiting == review"
    language = "python" if host == "python-bundle" else "javascript"
    workspace, config = _project(root, language, toolchain, flag=flag)
    _conditional_graph(config, route("produce", "consume", schedule=False))
    guarded = config["pipeline"]["edges"][2:4]
    cases = [
        ("equal", "==", json.dumps(flag), {"answer": 6}),
        ("different", "!=", repr("queued == done"), {"answer": 6}),
        ("same", "!=", repr(flag), {}),
    ]
    for name, operator, literal, expected in cases:
        complement = "!=" if operator == "==" else "=="
        guarded[0]["when"] = f"flag {operator} {literal}"
        guarded[1]["when"] = f"flag {complement} {literal}"
        path = write(root / f"{name}.jsonc", config)
        assert _run_project(tmp_path, host, workspace, path, "sync", None) == expected

    guarded[0]["when"] = """flag == "ready" != "waiting" """
    invalid = write(root / "chained.jsonc", config)
    rejected = cli(tmp_path, "validate", "--workspace", workspace, "--config", invalid, "--json", success=False)
    assert rejected.returncode == 1 and "CONFIG.SCHEMA.EDGE_WHEN" in rejected.stdout


@pytest.mark.parametrize("mode", ["sync", "async"])
@pytest.mark.parametrize("host", ["python", "python-bundle", "node", "browser"])
def test_control_trigger_waits_for_data_only_route(tmp_path, toolchain, browser_runtime, host, mode):
    python = host.startswith("python")
    root = tmp_path / "example"
    workspace, config = _project(root, "python" if python else "javascript", toolchain)
    nodes = [_call("start", "terminal"), _call("control", "relay"), _call("relay"),
             _call("relay2", "relay"), _call("produce"), _call("consume"),
             _call("join", "relay", join_policy="all"), _call("end", "terminal")]
    common = [_control("control", "consume"), _control("relay", "relay2"), _control("relay2", "produce"),
              _control("produce", "join"), _control("consume", "join"), _control("join", "end")]
    for first, controls in [
        ("control", [_control("start", "control"), _control("start", "relay")]),
        ("data", [_control("start", "relay"), _control("produce", "control")]),
    ]:
        data = route("produce", "consume", schedule=False)
        config.update(rulesets=["vibeflow.workflow"], pipeline={
            "entry_mode": mode, "nodes": nodes, "edges": [*controls, *common, data],
            "outputs": [{"type": "route.doubled", "as": "answer",
                         "cardinality": "exactly_one", "display_name": "Answer"}],
        })
        path = write(root / f"{first}_first.jsonc", config)
        assert _run_project(tmp_path, host, workspace, path, mode, browser_runtime) == {"answer": 6}


@pytest.mark.parametrize("host", ["python", "python-bundle", "node"])
@pytest.mark.parametrize("mode", ["sync", "async"])
def test_all_join_counts_compatible_arrivals_from_distinct_predecessors(tmp_path, toolchain, host, mode):
    language = "python" if host.startswith("python") else "javascript"
    workspace, config = _project(tmp_path / "example", language, toolchain, flag=False)
    direct = route("choose", "join", transfer=False, when="flag == true")
    indirect = route("choose", "review", transfer=False, when="flag == false")
    edges = [_control("start", "choose"), direct, indirect, _control("review", "join"), _control("join", "end")]
    config.update(rulesets=["vibeflow.workflow"], pipeline={
        "entry_mode": mode,
        "nodes": [_call("start", "terminal"), _call("choose"), _call("review", "relay"),
                  _call("join", "relay", join_policy="all"), _call("end", "terminal")],
        "edges": edges,
    })
    path = write(tmp_path / "example/workflow.jsonc", config)
    args = ["--workspace", workspace, "--config", path]
    result = cli(tmp_path, "validate", *args, "--json", success=False)
    assert result.returncode == 1
    problems = [item for item in findings(result) if item["code"] == "GRAPH.JOIN.ALL_BRANCHES_MUTUALLY_EXCLUSIVE"]
    assert problems, result.stdout
    for problem in problems:
        pair, = problem["details"]["exclusive_branch_pairs"]
        assert {pair["left_predecessor"], pair["right_predecessor"]} == {"choose", "review"}
        assert {edge["when"] for edge in pair["condition_pairs"][0]} == {direct["when"], indirect["when"]}

    write(path, {**config, "rulesets": []})
    request = write(tmp_path / "request.json", {"workspace": str(workspace), "mode": mode})
    bundle = tmp_path / "bundle"
    if host != "python":
        target = [] if host == "python-bundle" else ["--target", host, "--profile", "single-esm"]
        built = json.loads(cli(tmp_path, "build", *args, "--out-dir", bundle, *target).stdout)
    if language == "python":
        runner = [sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py"]
        runner += ["source", path] if host == "python" else ["bundle", bundle]
        runner += [request, tmp_path / "runs"]
    else:
        runner = ["node", ROOT / "tests/e2e/applications/javascript_run.mjs", built["entry"], request]
    result = command(*runner, cwd=tmp_path, success=False)
    failure = json.loads(next(line[8:] for line in result.stdout.splitlines() if line.startswith("FAILURE ")))
    assert result.returncode == 1 and failure["code"] == "VF_END_NOT_REACHED"
    assert "waiting calls: join" in failure["message"]

    edges.append({**direct, "when": indirect["when"]})
    write(path, config)
    assert _run_project(tmp_path, host, workspace, path, mode, None) == {}


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_nested_all_join_preserves_the_required_branch_condition(tmp_path, toolchain, language):
    root = tmp_path / "example"
    workspace, config = _project(root, language, toolchain, flag=False)
    left = route("choose", "left", transfer=False, when="flag == true")
    right = route("choose", "right", transfer=False, when="flag == false")
    edges = [_control("start", "choose"), _control("start", "prepare"), _control("prepare", "left"), left, right,
             _control("left", "collect"), _control("right", "collect"), _control("collect", "end")]
    config.update(rulesets=["vibeflow.workflow"], pipeline={
        "entries": {"calculate": {"start": "start"}},
        "nodes": [_call("start", "terminal"), _call("choose"), _call("prepare", "relay"),
                  _call("left", "relay", join_policy="all"), _call("right", "relay"),
                  _call("collect", "relay", join_policy="all"), _call("end", "terminal")],
        "edges": edges,
    })
    path = write(root / "workflow.jsonc", config)
    args = ["--workspace", workspace, "--config", path]
    result = cli(tmp_path, "validate", *args, "--json", success=False)
    assert result.returncode == 1
    problems = [item for item in findings(result)
                if item["code"] == "GRAPH.JOIN.ALL_BRANCHES_MUTUALLY_EXCLUSIVE"]
    assert problems, result.stdout
    for problem in problems:
        assert problem["details"]["node"] == "collect"
        pair, = problem["details"]["exclusive_branch_pairs"]
        assert {edge["when"] for edge in pair["condition_pairs"][0]} == {left["when"], right["when"]}

    edges.append({**left, "when": right["when"]})
    write(path, config)
    host = "python" if language == "python" else "node"
    assert _run_project(tmp_path, host, workspace, path, "sync", None) == {}


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_review_publishes_project_index_after_workflow_validation(tmp_path, toolchain, language):
    root = tmp_path / "example"
    workspace, config = _project(root, language, toolchain)
    config.update(rulesets=[], pipeline={
        "nodes": [_call("start", "terminal"), _call("end", "terminal")], "edges": [_control("start", "end")],
    })
    path = write(root / "workflow.jsonc", config)
    doc = root / "ARCHITECTURE.jsonc"
    index = tmp_path / "PROJECT_ARCHITECTURE.jsonc"
    args = ["--workspace", workspace, "--config", path, "--preview-root", tmp_path / "review"]
    result = cli(tmp_path, "review", *args, success=False)
    assert result.returncode == 1 and "REVIEW.ARCHITECTURE.UNREGISTERED" in result.stdout
    assert not index.exists()

    write(root / "vibeflow_project.jsonc", {
        "project_target": language,
        "architecture": {"documents": [{"workflow": "workflow.jsonc", "document": "ARCHITECTURE.jsonc"}]},
    })
    result = json.loads(cli(tmp_path, "review", *args).stdout)
    assert result["published"] and Path(result["project_architecture"]) == index and doc.is_file()
    summary = json.loads("\n".join(line for line in index.read_text().splitlines() if not line.startswith("//")))
    workflow, = summary["roots"][0]["workflows"]
    assert workflow["architecture"] == "example/ARCHITECTURE.jsonc" and workflow["architecture_exists"]


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_registered_architecture_freshness_is_checked_explicitly(tmp_path, toolchain, language):
    root = tmp_path / "example"
    workspace, config = _project(root, language, toolchain)
    write(root / "vibeflow_project.jsonc", {
        "project_target": language,
        "architecture": {"documents": [{"workflow": "workflow.jsonc", "document": "ARCHITECTURE.jsonc"}]},
    })
    config.update(rulesets=[], pipeline={
        "nodes": [_call("start", "terminal"), _call("end", "terminal")], "edges": [_control("start", "end")],
        "entries": {"calculate": {"start": "start"}},
    })
    path = write(root / "workflow.jsonc", config)
    doc = root / "ARCHITECTURE.jsonc"
    args = ["--workspace", workspace, "--config", path]
    export = ["export-architecture", *args, "--output", doc]
    for problem in ("MISSING", "STALE"):
        cli(tmp_path, "validate", *args, "--json")
        if language == "python":
            for selection in ({}, {"entry": "calculate"}):
                request = write(tmp_path / "request.json", {"workspace": str(workspace), **selection})
                result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                                 "source", path, request, tmp_path / "runs", cwd=tmp_path)
                assert "RESULT " in result.stdout
        checked = cli(tmp_path, *export, "--check", success=False)
        assert checked.returncode == 1 and f"ARCHITECTURE.DOCUMENT.{problem}" in checked.stdout
        cli(tmp_path, *export)
        cli(tmp_path, *export, "--check")
        if problem == "MISSING":
            config["pipeline"]["nodes"][0]["display_name"] = "Updated start"
            write(path, config)


def _run_project(tmp_path, host, workspace, path, mode, browser_runtime, *, fails=False):
    python = host.startswith("python")
    args = ["--workspace", workspace, "--config", path]
    cli(tmp_path, "validate", *args, "--json")
    bundle = tmp_path / f"{path.stem}-bundle"
    if host != "python":
        target = [] if python else ["--target", host, "--profile", "single-esm"]
        built = json.loads(cli(tmp_path, "build", *args, "--out-dir", bundle, *target).stdout)
    if python:
        request = write(tmp_path / "request.json", {"workspace": str(workspace), "mode": mode,
            "runtime_options": {"execution": "compiled" if host == "python-bundle" else "plan"}})
        result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
            "bundle" if host == "python-bundle" else "source", bundle if host == "python-bundle" else path,
            request, tmp_path / "runs", cwd=tmp_path, success=not fails)
        if fails:
            assert result.returncode == 1, result.stdout
            return json.loads(next(line[8:] for line in result.stdout.splitlines() if line.startswith("FAILURE ")))["message"]
        report = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
        return report["outputs"]

    invoke = "runWorkflowAsync" if mode == "async" else "runWorkflow"
    entry = Path(built["entry"]).relative_to(tmp_path).as_posix()
    application = f'''import {{ {invoke} }} from "./{entry}";
async function run() {{
  try {{
    return {{outputs: await {invoke}({{}})}};
  }} catch (error) {{
    return {{error: error.message}};
  }}
}}
async function runTwice() {{
  return [await run(), await run()];
}}
'''
    if host == "node":
        script = write(tmp_path / "app.mjs", application + 'console.log(JSON.stringify(await runTwice()));\n')
        result = command("node", script, cwd=tmp_path)
    else:
        page = write(tmp_path / "app.html", f'''<button id="run">Run workflow twice</button><pre id="result"></pre>
<script type="module">
{application}
document.querySelector("#run").onclick = async () => {{
  document.querySelector("#result").textContent = JSON.stringify(await runTwice());
}};
</script>
''')
        with serve(tmp_path) as url:
            result = command("node", ROOT / "tests/e2e/browser/application.cjs",
                             browser_runtime / "package.json", f"{url}/{page.name}", cwd=tmp_path)
    first, second = json.loads(result.stdout)
    assert first == second
    if fails:
        assert "error" in first, first
        return first["error"]
    assert "outputs" in first, first
    return first["outputs"]
