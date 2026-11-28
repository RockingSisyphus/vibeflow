"""Workflows with independent control and data routes in source and AOT."""

import json
from pathlib import Path
import sys

import pytest

from .host_projects import register
from .support import ROOT, cli, command, serve, write


def _call(name, definition=None, **fields):
    return {"id": name, "definition_id": f"route.{definition or name}",
            "display_name": name, "description": f"Run {name}", **fields}


def _control(source, target):
    return {"from": source, "to": target, "transfer": False}


def _project(root, language, toolchain):
    workspace = register(root, language)
    suffix = "py" if language == "python" else "mjs"
    if language == "javascript":
        (root / "node_modules").symlink_to(toolchain / "node_modules", target_is_directory=True)
        write(root / "package.json", {"type": "module", "private": True})
    contracts = {
        "terminal": {},
        "relay": {},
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
        runs = {"produce": 'return {"number": 3}',
                "consume": 'return {"doubled": 2 * inputs["route.number"]["value"]}'}
        plugin = '''from vibeflow.targets.python.sdk import Plugin, data_schema
plugin = Plugin(id="route.schema", resources=[
    data_schema(type_key="route.number", schema={"type": "integer"}),
    data_schema(type_key="route.doubled", schema={"type": "integer"}),
])
'''
    else:
        lines = ['import {defineNode} from "@vibeflow/plugin";']
        runs = {"produce": "return {number: 3};", "consume": '''
    const local = params.local.visits;
    const shared = params._global.shared.visits;
    const doubled = 2 * inputs["route.number"].value + local.length + shared.length;
    local.push("visited");
    shared.push("visited");
    return {doubled};
'''}
        plugin = '''import {definePlugin, defineDataSchema} from "@vibeflow/plugin";
export const plugin = definePlugin({id: "route.schema", resources: [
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
    write(root / ref, plugin)
    return workspace, {
        "plugins": [{"source": {"kind": "file", "ref": ref}}],
        "global_config": {"config": {"shared": {"visits": []}}},
    }


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_role_inference_uses_unconditional_scheduling_paths(tmp_path, toolchain, language):
    root = tmp_path / "example"
    workspace, config = _project(root, language, toolchain)
    nodes = [_call("start", "terminal"), _call("relay"), _call("produce"), _call("consume"), _call("end", "terminal")]
    for first, direct, expected in [
        ({"from": "start", "to": "relay", "schedule": False}, ["start", "produce"], (True, True)),
        ({"from": "start", "to": "relay", "when": "enabled == true"}, ["start", "produce"], (True, True)),
        (["start", "relay"], ["start", "produce"], (False, True)),
        (["start", "relay"], _control("start", "produce"), (True, False)),
    ]:
        config.update(rulesets=[], pipeline={"nodes": nodes, "edges": [
            first, ["relay", "produce"], direct, ["produce", "consume"], ["consume", "end"]]})
        path = write(root / "workflow.jsonc", config)
        result = cli(tmp_path, "inspect-config", "--workspace", workspace, "--config", path)
        report = json.loads(result.stdout)
        if language == "python":
            exported = cli(tmp_path, "export-architecture", "--workspace", workspace, "--config", path)
            architecture = json.loads("\n".join(line for line in exported.stdout.splitlines() if not line.startswith("//")))
            views = (report["config"], architecture["workflow"])
        else:
            views = (report["workflow"], report["architecture"]["workflow"])
        for view in views:
            shortcut = next(edge for edge in view["edges"] if (edge["from"], edge["to"]) == ("start", "produce"))
            assert (shortcut["schedule"], shortcut["transfer"]) == expected, shortcut


@pytest.mark.parametrize("language", ["python", "javascript"])
@pytest.mark.parametrize("named", [False, True])
def test_control_and_required_data_cannot_wait_on_each_other(tmp_path, toolchain, language, named):
    root = tmp_path / "example"
    workspace, config = _project(root, language, toolchain)
    pipeline = {
        "nodes": [_call("start", "terminal"), _call("consume"), _call("produce"), _call("end", "terminal")],
        "edges": [_control("start", "consume"), _control("consume", "produce"), _control("produce", "end"),
                  {"from": "produce", "to": "consume", "schedule": False}],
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


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_data_only_route_does_not_start_a_call(tmp_path, toolchain, language):
    root = tmp_path / "example"
    workspace, config = _project(root, language, toolchain)
    config.update(rulesets=[], pipeline={
        "nodes": [_call("start", "terminal"), _call("produce"), _call("consume"), _call("end", "terminal")],
        "edges": [_control("start", "produce"), _control("produce", "end"),
                  {"from": "produce", "to": "consume", "schedule": False}],
        "outputs": [{"type": "route.number", "as": "seed", "cardinality": "exactly_one", "display_name": "Seed"},
                    {"type": "route.doubled", "as": "answer", "cardinality": "optional_one", "display_name": "Answer"}],
    })
    path = write(root / "workflow.jsonc", config)
    request = write(tmp_path / "request.json", {"workspace": str(workspace)})
    if language == "python":
        result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                         "source", path, request, tmp_path / "runs", cwd=tmp_path)
        payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
        assert payload["outputs"] == {"seed": 3}
    else:
        bundle = tmp_path / "bundle"
        cli(tmp_path, "build", "--workspace", workspace, "--config", path, "--out-dir", bundle,
            "--target", "node", "--profile", "single-esm")
        result = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs", bundle / "index.js",
                         request, cwd=tmp_path)
        payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
        assert payload["output"] == {"seed": 3}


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
        data = {"from": "produce", "to": "consume", "schedule": False}
        config.update(rulesets=["vibeflow.workflow"], pipeline={
            "entry_mode": mode, "nodes": nodes, "edges": [*controls, *common, data],
            "outputs": [{"type": "route.doubled", "as": "answer",
                         "cardinality": "exactly_one", "display_name": "Answer"}],
        })
        path = write(root / f"{first}_first.jsonc", config)
        args = ["--workspace", workspace, "--config", path]
        cli(tmp_path, "validate", *args, "--json")
        bundle = tmp_path / f"{first}-bundle"
        if host != "python":
            target = [] if python else ["--target", host, "--profile", "single-esm"]
            built = json.loads(cli(tmp_path, "build", *args, "--out-dir", bundle, *target).stdout)
        if python:
            request = write(tmp_path / "request.json", {"workspace": str(workspace), "mode": mode,
                "runtime_options": {"execution": "compiled" if host == "python-bundle" else "plan"}})
            result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                "bundle" if host == "python-bundle" else "source", bundle if host == "python-bundle" else path,
                request, tmp_path / "runs", cwd=tmp_path)
            report = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
            assert report["outputs"] == {"answer": 6}
        else:
            invoke = "runWorkflowAsync" if mode == "async" else "runWorkflow"
            entry = Path(built["entry"]).relative_to(tmp_path).as_posix()
            if host == "node":
                script = write(tmp_path / "app.mjs", f'''import {{ {invoke} }} from "./{entry}";
console.log(JSON.stringify([await {invoke}({{}}), await {invoke}({{}})]));
''')
                result = command("node", script, cwd=tmp_path)
            else:
                page = write(tmp_path / "app.html", f'''<button id="run">Run workflow twice</button><pre id="result"></pre>
<script type="module">
import {{ {invoke} }} from "./{entry}";
document.querySelector("#run").onclick = async () => {{
  document.querySelector("#result").textContent = JSON.stringify([await {invoke}({{}}), await {invoke}({{}})]);
}};
</script>
''')
                with serve(tmp_path) as url:
                    result = command("node", ROOT / "tests/e2e/browser/application.cjs",
                                     browser_runtime / "package.json", f"{url}/{page.name}", cwd=tmp_path)
            assert json.loads(result.stdout) == [{"answer": 6}, {"answer": 6}]
