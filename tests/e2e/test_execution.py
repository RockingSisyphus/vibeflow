"""Configured graph behavior through real source and deployed applications."""
import json
from pathlib import Path
import sys

import pytest

from .support import ROOT, cli, command, example, findings, write, route


def cases(name):
    return json.loads((ROOT / "tests/e2e/cases" / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def projects(tmp_path_factory):
    root = tmp_path_factory.mktemp("execution-projects")
    values = {}
    for family, relative in (("math","python/workflow_math"),("execution","python/integration"),("piecewise","python/piecewise_math"),("objects","python/object_addition")):
        work = example(root / family, relative)
        values[family] = work
    return values


@pytest.fixture(scope="module")
def bundles(projects, tmp_path_factory):
    root = tmp_path_factory.mktemp("execution-bundles")
    result = {}
    def build(family, config):
        key = (family, config)
        if key not in result:
            target = root / family / config.removesuffix(".jsonc")
            cli(projects[family], "build", "--workspace", projects[family] / "vibeflow_config.jsonc",
                "--config", projects[family] / "project/configs" / config, "--out-dir", target)
            result[key] = target
        return result[key]
    return build


ROWS = [(family,row) for family,name in (("math","python_math.json"),("execution","python_execution.json"),("piecewise","python_piecewise.json"),("objects","python_objects.json"))
    for row in cases(name)]


DEPLOYED_ROWS = [(family,row,deployment) for family,row in ROWS for deployment in ("source","bundle")
    if deployment == "source" or not row.get("runtime_options",{}).get("allow_planned_stub")]


def test_async_block_execution_identifies_the_incompatible_call(tmp_path):
    source = example(tmp_path / "source", "python/integration")
    config_dir = source / "project/configs"
    graph = json.loads((config_dir / "pass_planned_python_stub_arithmetic.jsonc").read_text(encoding="utf-8"))
    graph["pipeline"]["entry_mode"] = "async"
    config = write(config_dir / "planned_async.jsonc", graph)
    request = write(tmp_path / "request.json", {
        "workspace": str(source / "vibeflow_config.jsonc"), "mode": "async",
        "initial": {"calc.a": 2, "calc.b": 5},
        "runtime_options": {"allow_planned_stub": True, "execution": "block"},
    })
    result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                     "source", config, request, tmp_path / "runs", cwd=tmp_path, success=False)
    failure = json.loads(next(line[8:] for line in result.stdout.splitlines() if line.startswith("FAILURE ")))
    assert result.returncode != 0 and "pipeline: planned_scale:planned_stub" in failure["message"]


def test_async_nested_loops_publish_results_and_iteration_paths(tmp_path):
    source = example(tmp_path / "source", "python/workflow_math")
    workspace_path = source / "vibeflow_config.jsonc"
    config = source / "project/configs/outer_condition.jsonc"
    graph = json.loads(config.read_text(encoding="utf-8"))
    graph["pipeline"]["entry_mode"] = "async"
    write(config, graph)
    bundle = tmp_path / "bundle"
    cli(source, "build", "--workspace", workspace_path, "--config", config, "--out-dir", bundle)
    moved = bundle.rename(tmp_path / "relocated")
    request = write(tmp_path / "request.json", {
        "workspace": str(workspace_path), "mode": "async", "runtime_options": {"trace": "full"},
    })
    for deployment, path in (("source", config), ("bundle", moved)):
        result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py", deployment,
                         path, request, tmp_path / "runs", cwd=tmp_path,
                         env={"PYTHONPATH": None} if deployment == "bundle" else None)
        payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
        assert payload["outputs"] == {
            "total.final": 6, "outer.final": 2, "outer.done": True, "outer.iterations": 2,
            "inner.iterations.history": [3, 3],
        }
        trace = Path(payload["run_dir"]) / "runtime_trace.jsonl"
        events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        paths = [event["path"] for event in events if event["kind"] == "loop_iteration"]
        expected_paths = []
        for outer in range(2):
            prefix = ["outer_loop", f"iter_{outer}"]
            expected_paths.append(prefix)
            expected_paths.extend([*prefix, "inner_loop", f"iter_{inner}"] for inner in range(3))
        assert paths == expected_paths


def test_reused_nodeset_inherits_the_lock_of_each_call(tmp_path):
    source = example(tmp_path / "source", "python/integration")
    workspace_path = source / "vibeflow_config.jsonc"
    configs = source / "project/configs"
    root = json.loads((configs / "pass_global_state_execution_lock.jsonc").read_text(encoding="utf-8"))
    body = root["pipeline"]
    start, probe, end = body["nodes"]
    del probe["execution_lock"]
    del body["execution_lock"], body["outputs"]
    definition = {
        "type_key": "sandbox.locked_probe", "display_name": "Reusable probe",
        "description": "Observes shared state under its caller's lock.",
        "requires": [], "provides": [], "expand": True, "rulesets": [], "pipeline": body,
    }
    body_path = write(configs / "nodeset_types/locked_probe.jsonc", definition)
    keys = {"first": "sandbox.state.first", "second": "sandbox.state.second"}
    calls = [
        {"id": name, "definition_id": "sandbox.locked_probe", "display_name": name,
         "description": "Invokes the shared probe.", "execution_lock": {"key": key}}
        for name, key in keys.items()
    ]
    root.update(rulesets=[], nodeset_imports=[{"path": "nodeset_types/locked_probe.jsonc"}], pipeline={
        "nodes": [start, *calls, {**end, "definition_id": start["definition_id"]}],
        "edges": [route("start", "first"), route("first", "second"), route("second", "end")],
        "entry_mode": "async",
    })
    config = write(configs / "two_locked_calls.jsonc", root)
    options = ["--workspace", workspace_path, "--config", config]
    architecture_path = tmp_path / "architecture.jsonc"
    cli(source, "export-architecture", *options, "--output", architecture_path)
    architecture = json.loads("\n".join(architecture_path.read_text(encoding="utf-8").splitlines()[2:]))
    workflow = architecture["workflow"]
    assert workflow["contains_global_state"]
    assert workflow["entry_nodes"] == ["start"]
    assert workflow["terminal_nodes"] == ["end"]
    assert workflow["summary"]["reported_edges"] == 3
    for row in workflow["nodes"]:
        if row["id"] in keys:
            assert row["contains_global_state"]
            assert row["execution_lock"] == {"key": keys[row["id"]], "scope": "block"}

    for name, key in keys.items():
        checked = architecture["call_execution"][json.dumps([name, "state"], separators=(",", ":"))]
        assert checked["effective_execution_lock"] == {"key": key, "scope": "block", "inherited": True}

    bundle = tmp_path / "bundle"
    cli(source, "build", *options, "--out-dir", bundle)
    relocated = bundle.rename(tmp_path / "relocated")
    request = write(tmp_path / "request.json", {"workspace": str(workspace_path), "mode": "async"})
    for deployment, path in (("source", config), ("bundle", relocated)):
        result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py", deployment,
                         path, request, tmp_path / "runs", cwd=tmp_path,
                         env={"PYTHONPATH": None} if deployment == "bundle" else None)
        payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
        trace = Path(payload["run_dir"]) / "runtime_trace.jsonl"
        events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        observed = [(event["path"], event["details"]["key"], event["details"]["scope"])
                    for event in events if event["kind"] == "global_state_enter"]
        assert observed == [([name, "state"], key, "block") for name, key in keys.items()]

    body["execution_lock"] = {"key": keys["first"]}
    write(body_path, definition)
    invalid = cli(source, "validate", *options, "--json", success=False)
    assert invalid.returncode != 0
    conflicts = [item for item in findings(invalid) if item["code"] == "GRAPH.EXECUTION_LOCK.NESTED_KEY_CONFLICT"]
    assert any(item["details"].get("parent_key") == keys["second"]
               and item["details"].get("child_key") == keys["first"] for item in conflicts), conflicts


@pytest.mark.parametrize("deployment", ["source", "bundle"])
def test_python_global_state_sandbox_reports_affected_nodes_on_failure(projects, bundles, tmp_path, deployment):
    root = projects["execution"]
    config = "fail_global_state_after_change.jsonc"
    path = root / "project/configs" / config if deployment == "source" else bundles("execution", config)
    request = write(tmp_path / "request.json", {
        "workspace": str(root / "vibeflow_config.jsonc"), "runtime_options": {"trace": "boundary"},
    })
    runs = tmp_path / "runs"
    run = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                  deployment, path, request, runs, cwd=tmp_path, success=False,
                  env={"PYTHONPATH": None} if deployment == "bundle" else None)
    assert run.returncode != 0
    assert "sandbox global-state failure" in run.stdout + run.stderr
    trace, = runs.glob("*/runtime_trace.jsonl")
    events = [json.loads(line) for line in trace.read_text().splitlines()]
    changes = [event for event in events if event["kind"].startswith("global_state_")]
    assert [event["kind"] for event in changes] == [
        "global_state_enter", "global_state_exit", "global_state_may_have_changed",
    ]
    assert changes[1]["details"]["failed"] is True
    assert changes[2]["details"]["nodes"] == ["state"]
    assert any(event["kind"] == "lock_released" and event["details"]["scope"] == "root" for event in events)


@pytest.mark.parametrize("family,row,deployment", DEPLOYED_ROWS,
    ids=[f"{family}-{row.get('name',row['config'])}-{deployment}" for family,row,deployment in DEPLOYED_ROWS])
@pytest.mark.parametrize("execution", ["plan","block","compiled"])
def test_python_graph_results(projects, bundles, tmp_path, family, row, execution, deployment):
    config = row["config"] + (".jsonc" if family != "execution" else "")
    path = projects[family] / "project/configs" / config if deployment == "source" else bundles(family,config)
    request = {**row,"workspace":str(projects[family] / "vibeflow_config.jsonc"),
        "runtime_options":{**row.get("runtime_options",{}), **row.get("execution_options", {}).get(execution, {}),
                           "execution":execution}}
    input_file = write(tmp_path / "request.json", request)
    planned_block = execution == "block" and row.get("runtime_options",{}).get("allow_planned_stub")
    result = command(sys.executable,"-B",ROOT / "tests/e2e/applications/python_run.py", deployment,path,
        input_file,tmp_path / "runs",cwd=tmp_path,env={"PYTHONPATH":None} if deployment == "bundle" else None,
        success=not planned_block)
    if planned_block:
        assert result.returncode != 0 and "pipeline: planned_scale:planned_stub" in result.stderr
        return
    payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    actual = payload["outputs"]
    for key, value in row["expected_outputs"].items():
        assert actual[key] == value, payload
    assert all(key not in actual for key in row.get("expected_absent_outputs",())), payload
    if row.get("initial_factory") == "training":
        assert actual["application_objects"] == {"model_returned":True,"optimizer_returned":True,"weight":.7,"steps":1}
    if row.get("initial_factory") == "objects":
        assert actual["application_objects"]=={"box_returned":True,"counter_returned":True,"nested_box_returned":True,
            "tags":["add","sandbox"],"unstable_is_nan":True,"value":row["expected_object_value"],"steps":row["expected_object_steps"]}
    assert payload["health"]["status"] in {"PASS","CONCERNS"}, payload
    assert set(row.get("expected_health_warnings",())) <= set(payload["health"]["warnings"]),payload


@pytest.mark.parametrize("row",cases("python_diagnostics.json"),ids=lambda row:row["config"])
def test_graph_error_boundaries(projects,tmp_path,row):
    work = projects["execution"]
    args = ["run" if row["kind"] in {"runtime_run","run"} else "validate","--workspace",work / "vibeflow_config.jsonc",
        "--config",work / "project/configs" / row["config"]]
    if args[0] == "run":
        args += ["--input",write(tmp_path / "input.json",row.get("initial",{})),"--run-root",tmp_path / "runs"]
        if row.get("runtime_options",{}).get("allow_planned_stub"):
            args += ["--allow-planned-stub"]
    else:
        args += ["--json"]
    result = cli(work,*args,success=False)
    assert result.returncode == row["expected_exit"],result.stdout + result.stderr
    if row["kind"] == "runtime_run":
        assert row["expect"] in result.stdout + result.stderr
        return
    report = findings(result)
    if row["expected_exit"] == 0:
        payload = json.loads(result.stdout)
        health = payload.get("health", payload)
        assert health["status"] == "CONCERNS" and not health["errors"],health
    matching = [item for item in report if row["expect"] in item["code"]]
    assert matching,result.stdout + result.stderr
    assert all(item["severity"] == row.get("severity", "warning" if row["kind"] == "concerns" else "error")
        for item in matching)
    # Topology diagnostics identify calls/owners; source diagnostics also carry
    # source_path or a concrete file location in the normal report.
    assert all(item.get("object_id") or item.get("source_path") or item.get("source_location",{}).get("path")
        for item in matching), matching
    assert not set(row.get("absent",())) & {item["code"] for item in report}
    for field in row.get("details",()):
        assert any(field in item.get("details",{}) for item in matching),(field,matching)


@pytest.mark.parametrize("execution",["plan","block","compiled"])
@pytest.mark.parametrize("trace",["full","boundary","off"])
def test_deployed_trace_modes_publish_user_visible_detail(bundles,tmp_path,execution,trace):
    target=bundles("math","nested.jsonc")
    request=write(tmp_path / "request.json",{"initial":{"calc.a":4,"calc.b":6},
        "runtime_options":{"execution":execution,"trace":trace}})
    result=command(sys.executable,"-B",ROOT / "tests/e2e/applications/python_run.py","bundle",target,request,
        tmp_path / "runs",cwd=tmp_path,env={"PYTHONPATH":None})
    payload=json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["outputs"]=={"calc.scaled":20,"calc.branch":20,"calc.final":25}
    files=list(Path(payload["run_dir"]).glob("runtime_trace.jsonl"))
    events=[json.loads(line) for path in files for line in path.read_text(encoding="utf-8").splitlines()]
    kinds={event["kind"] for event in events}
    if trace=="off":
        assert kinds=={"runtime_summary"} and events[0]["stop_reason"]=="completed",events
    elif trace=="boundary":
        assert {"run_start","run_end"} <= kinds and "node" not in kinds,events
    else:
        assert any(event["kind"]=="node" and len(event["path"])>1 for event in events),events
