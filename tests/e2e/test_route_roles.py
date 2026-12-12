"""Workflows with independent control and data routes in source and AOT."""

import json
from copy import deepcopy
from pathlib import Path
import sys

import pytest

from .host_projects import register
from .support import ROOT, cli, command, example, findings, route, serve, write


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
    (["produce", "consume"], "CONFIG.SCHEMA.EDGE_PAIR", "pipeline.edges[5]"),
    ({"from": "produce", "to": "consume"}, "CONFIG.SCHEMA.EDGE_TYPE", "pipeline.edges[5].edge_type"),
    ({"from": "produce", "to": "consume", "schedule": True, "transfer": True},
     "CONFIG.SCHEMA.EDGE_TYPE", "pipeline.edges[5].edge_type"),
    ({"from": "produce", "to": "consume", "edge_type": "vibeflow.edge.transfer", "when": "flag == true"},
     "CONFIG.SCHEMA.EDGE_FIELD", "pipeline.edges[5].when"),
    ({"from": "produce", "to": "consume", "edge_type": "uninstalled.edge"}, "CONFIG.EDGE_TYPE.UNKNOWN", "pipeline.edges[5].edge_type"),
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
        assert result.returncode == 1 and code in result.stdout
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


@pytest.mark.parametrize("host", ["python", "python-bundle", "node", "browser"])
def test_edge_type_plugin_selects_actions_and_publishes_its_style(tmp_path, toolchain, browser_runtime, host):
    language = "python" if host.startswith("python") else "javascript"
    work = example(tmp_path / "source", f"{language}/comprehensive_math",
                   toolchain if language == "javascript" else None)
    root = work / "project"
    workspace = work / "vibeflow_config.jsonc"
    path = root / "configs/custom_edge.jsonc"
    config = json.loads(path.read_text(encoding="utf-8"))
    assert _run_project(tmp_path, host, workspace, path, "sync", browser_runtime,
                        initial={"x": 3}, expected_event="math_edge_observed") == {"answer": 7}
    config["pipeline"]["edges"][2]["config"]["limit"] = 8
    skipped = write(path.with_name("custom_edge_skipped.jsonc"), config)
    assert _run_project(tmp_path, host, workspace, skipped, "sync", browser_runtime,
                        initial={"x": 3}, expected_event="math_edge_observed") == {}

    preview = tmp_path / "preview"
    cli(tmp_path, "review", "--workspace", workspace, "--config", path, "--preview-root", preview)
    document = json.loads("\n".join((root / "CUSTOM_EDGE_ARCHITECTURE.jsonc").read_text(encoding="utf-8").splitlines()[2:]))
    edge = next(item for item in document["workflow"]["edges"] if item["edge_type"] == "math.edge.threshold")
    assert edge["dispatch"] == "possible"
    assert edge["config"] == {"limit": 7}
    assert edge["declared_config"] == {"limit": 6, "margin": 1}
    assert edge["transfers"] == [{"provider": "scaled", "requirement": "math.scaled"}]
    command("node", ROOT / "tests/e2e/browser/edge_type.cjs", browser_runtime / "package.json",
            preview / "vibeflow-preview.html", cwd=tmp_path)

    config["plugins"].pop()
    write(path, config)
    rejected = cli(tmp_path, "validate", "--workspace", workspace, "--config", path, "--json", success=False)
    assert rejected.returncode == 1 and "CONFIG.EDGE_TYPE.UNKNOWN" in rejected.stdout
    assert "pipeline.edges[2].edge_type" in rejected.stdout


@pytest.mark.parametrize("language", ["python", "javascript"])
@pytest.mark.parametrize("placement", ["handler", "import"])
def test_edge_handler_files_follow_plugin_package_ownership(tmp_path, toolchain, language, placement):
    work = example(tmp_path / "source", f"{language}/comprehensive_math",
                   toolchain if language == "javascript" else None)
    root = work / "project"
    package = root / "plugins/edge_limits"
    suffix = "py" if language == "python" else "mjs"
    handler = package / f"handler.{suffix}"
    outside = root / f"common_edge.{suffix}"
    if placement == "handler":
        handler.rename(outside)
        plugin = package / f"plugin.{suffix}"
        write(plugin, plugin.read_text(encoding="utf-8").replace(handler.name, "../../" + outside.name))
        code = "PLUGIN.PACKAGE.OWNERSHIP"
    elif language == "python":
        write(outside, "def passes_limit(value, limit):\n    return value > limit\n")
        write(handler, "from common_edge import passes_limit\n\n" + handler.read_text(encoding="utf-8").replace(
            'edge.values["scaled"] > edge.config["limit"]', 'passes_limit(edge.values["scaled"], edge.config["limit"])'))
        code = "PLUGIN.PACKAGE.IMPORT"
    else:
        write(outside, "export const passesLimit = (value, limit) => value > limit;\n")
        write(handler, 'import {passesLimit} from "../../common_edge.mjs";\n\n' + handler.read_text(encoding="utf-8").replace(
            "edge.values.scaled > edge.config.limit", "passesLimit(edge.values.scaled, edge.config.limit)"))
        code = "PLUGIN.PACKAGE.IMPORT"

    report = cli(work, "validate", "--workspace", work / "vibeflow_config.jsonc",
                 "--config", root / "configs/custom_edge.jsonc", "--json", success=False)
    assert report.returncode == 1
    assert any(item["code"] == code and item["severity"] == "error" and
               Path(item["source_location"]["path"]) == outside for item in findings(report)), report.stdout


@pytest.mark.parametrize(("language", "host"), [("python", "python"), ("javascript", "node")])
def test_workflow_rules_report_only_actual_scheduling_and_data_requirements(tmp_path, toolchain, language, host):
    work = example(tmp_path / "source", f"{language}/comprehensive_math",
                   toolchain if language == "javascript" else None)
    workspace = work / "vibeflow_config.jsonc"
    baseline = work / "project/configs/custom_edge.jsonc"
    original = json.loads(baseline.read_text(encoding="utf-8"))

    def variant(name, config):
        return write(baseline.with_name(name + ".jsonc"), config)

    def validate(config, *, success):
        outcome = cli(work, "validate", "--workspace", workspace, "--config", config,
                      "--json", success=success)
        assert outcome.returncode == (0 if success else 1), outcome.stdout
        report = json.loads(outcome.stdout)
        if language == "javascript" and not success:
            return report["diagnostics"]
        return [*report.get("errors", ()), *report.get("warnings", ())]

    changed = deepcopy(original)
    changed["pipeline"]["edges"][2]["config"]["outputs"] = []
    problems = validate(variant("configured_without_output", changed), success=False)
    missing, = [item for item in problems if item["severity"] == "error"]
    assert missing["code"] == "GRAPH.DATA.MISSING_DIRECT_PROVIDER"
    assert missing["details"]["required_type"] == "math.scaled"

    changed["pipeline"]["edges"][2]["config"]["outputs"] = "scaled"
    problems = validate(variant("invalid_output_config", changed), success=False)
    assert any(item["code"] == "CONFIG.EDGE_TYPE.CONFIG" and "edges[2].config.outputs" in item["message"]
               for item in problems)

    changed = deepcopy(original)
    changed["pipeline"]["edges"][2] = route("produce", "consume", schedule=False)
    problems = validate(variant("data_without_trigger", changed), success=False)
    assert {item["code"] for item in problems if item["severity"] == "error"} == {"GRAPH.FLOW.UNREACHABLE_FROM_START"}
    assert not any(item["code"].startswith("GRAPH.MAINLINE.") for item in problems)

    changed["pipeline"]["edges"][2] = _control("produce", "consume")
    problems = validate(variant("trigger_without_data", changed), success=False)
    missing, = [item for item in problems if item["severity"] == "error"]
    assert missing["code"] == "GRAPH.DATA.MISSING_DIRECT_PROVIDER"
    assert missing["details"]["node"] == "consume" and missing["details"]["required_type"] == "math.scaled"

    changed["pipeline"]["edges"][2] = route("produce", "consume", schedule=False)
    changed["pipeline"]["edges"].append(_control("start", "consume"))
    changed["pipeline"]["edges"].append(route("produce", "end", schedule=False))
    changed["pipeline"]["nodes"][2]["join_policy"] = "all"
    wired = variant("all_with_separate_input", changed)
    notices = validate(wired, success=True)
    redundant, = [item for item in notices if item["code"] == "GRAPH.JOIN.REDUNDANT_ALL"]
    assert [edge["from"] for edge in redundant["details"]["schedule_incoming"]] == ["start"]
    assert [edge["from"] for edge in redundant["details"]["transfer_incoming"]] == ["produce"]
    empty, = [item for item in notices if item["code"] == "GRAPH.DATA.NO_PAYLOAD_BYPASS"]
    assert empty["severity"] == "warning" and empty["details"]["edge"]["edge_type"] == "vibeflow.edge.transfer"
    assert _run_project(tmp_path, host, workspace, wired, "sync", None, initial={"x": 3}) == {"answer": 7}

    changed["pipeline"] = {
        "nodes": [original["pipeline"]["nodes"][0], {
            "id": "offset", "definition_id": "math.offset", "display_name": "Offset",
            "description": "Use zero when no offset is provided.",
        }, original["pipeline"]["nodes"][-1]],
        "edges": [_control("start", "offset"), _control("offset", "end")],
        "outputs": [{"type": "math.offset_value", "as": "answer", "display_name": "Answer", "cardinality": "exactly_one"}],
    }
    optional = variant("optional_input_without_source", changed)
    assert _run_project(tmp_path, host, workspace, optional, "sync", None) == {"answer": 0}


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
        guarded[0]["config"]["when"] = f"flag {operator} {literal}"
        guarded[1]["config"]["when"] = f"flag {complement} {literal}"
        path = write(root / f"{name}.jsonc", config)
        assert _run_project(tmp_path, host, workspace, path, "sync", None) == expected

    guarded[0]["config"]["when"] = """flag == "ready" != "waiting" """
    invalid = write(root / "chained.jsonc", config)
    rejected = cli(tmp_path, "validate", "--workspace", workspace, "--config", invalid, "--json", success=False)
    assert rejected.returncode == 1 and "CONFIG.EDGE_TYPE.CONFIG" in rejected.stdout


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
        assert {edge["condition_text"] for edge in pair["condition_pairs"][0]} == {direct["config"]["when"], indirect["config"]["when"]}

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

    edges.append({**direct, "config": indirect["config"]})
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
        assert {edge["condition_text"] for edge in pair["condition_pairs"][0]} == {left["config"]["when"], right["config"]["when"]}

    edges.append({**left, "config": right["config"]})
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


def _run_project(tmp_path, host, workspace, path, mode, browser_runtime, *, fails=False, initial=None, expected_event=None):
    python = host.startswith("python")
    initial = {} if initial is None else initial
    args = ["--workspace", workspace, "--config", path]
    cli(tmp_path, "validate", *args, "--json")
    bundle = tmp_path / f"{path.stem}-bundle"
    if host != "python":
        target = [] if python else ["--target", host, "--profile", "single-esm"]
        built = json.loads(cli(tmp_path, "build", *args, "--out-dir", bundle, *target).stdout)
    if python:
        request = write(tmp_path / "request.json", {"workspace": str(workspace), "mode": mode, "initial": initial,
            "runtime_options": {"execution": "compiled" if host == "python-bundle" else "plan"}})
        result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
            "bundle" if host == "python-bundle" else "source", bundle if host == "python-bundle" else path,
            request, tmp_path / "runs", cwd=tmp_path, success=not fails)
        if fails:
            assert result.returncode == 1, result.stdout
            return json.loads(next(line[8:] for line in result.stdout.splitlines() if line.startswith("FAILURE ")))["message"]
        report = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
        if expected_event is not None:
            trace = Path(report["run_dir"]) / "runtime_trace.jsonl"
            observed, = [event for line in trace.read_text(encoding="utf-8").splitlines()
                         if (event := json.loads(line))["kind"] == expected_event]
            assert observed["node"] == "produce" and observed["details"]["target"] == "end"
        return report["outputs"]

    invoke = "runWorkflowAsync" if mode == "async" else "runWorkflow"
    entry = Path(built["entry"]).relative_to(tmp_path).as_posix()
    application = f'''import {{ {invoke} }} from "./{entry}";
async function run() {{
  try {{
    const expected = {json.dumps(expected_event)};
    const events = [];
    const options = expected === null ? undefined : {{trace: "full", onTrace(event) {{
      if (event.kind === expected) events.push({{source: event.source, target: event.target}});
    }}}};
    return {{outputs: await {invoke}({json.dumps(initial)}, options), events}};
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
    if expected_event is not None:
        assert first["events"] == [{"source": "produce", "target": "end"}]
    return first["outputs"]
