"""Entry-specific preprocessing, contracts, shared joins and TypeScript callers."""
import json
from pathlib import Path
import sys

import pytest

from tests.e2e.async_cases import async_case
from vibeflow.coordination import Coordinator, WorkflowClient, WorkflowServer
from vibeflow.targets.python.runtime.workflow_host import bind_workflow
from vibeflow.tooling.application.python import load_bundle

from .host_projects import javascript_project
from .support import ROOT, cli, command, findings, workspace, write, route


PYTHON='''from vibeflow.targets.python.sdk import node
@node(id="entry.boundary",node_type="vibeflow.type.terminal",rulesets=[],contract={})
class Boundary:
    def run_pure(self,inputs,params):return {}
@node(id="entry.cli",node_type="vibeflow.type.process",rulesets=[],contract={"input_semantics":{"string":["Selected entry input"]},"requires":[{"type":"string","cardinality":"exactly_one","display_name":"Text"}],"output_semantics":{"seed":["Selected seed"]},"provides":[{"key":"seed","type":"seed","display_name":"Seed"}]})
class CLI:
    def run_pure(self,inputs,params):
        print("entered CLI")
        return {"seed":int(inputs["string"]["value"])}
@node(id="entry.gui",node_type="vibeflow.type.process",rulesets=[],contract={"params_schema":{"scale":{"type":"integer"}},"params_defaults":{"scale":1},"input_semantics":{"number":["Selected entry input"]},"requires":[{"type":"number","cardinality":"exactly_one","display_name":"Number"}],"output_semantics":{"seed":["Selected seed"]},"provides":[{"key":"seed","type":"seed","display_name":"Seed"}]})
class GUI:
    def run_pure(self,inputs,params):
        print("entered GUI")
        return {"seed":inputs["number"]["value"]}
@node(id="entry.core",node_type="vibeflow.type.process",rulesets=[],contract={"params_schema":{"factor":{"type":"integer"}},"params_defaults":{"factor":2},"input_semantics":{"seed":["Selected entry input"]},"requires":[{"type":"seed","cardinality":"exactly_one","display_name":"Seed"}],"output_semantics":{"answer":["Scaled seed"]},"provides":[{"key":"answer","type":"number","display_name":"Answer"}]})
class Core:
    def run_pure(self,inputs,params):return {"answer":inputs["seed"]["value"]*params["factor"]}
'''
JAVASCRIPT='''import {defineNode} from "@vibeflow/plugin";
export const boundary=defineNode({id:"entry.boundary",node_type:"vibeflow.type.terminal",rulesets:[],contract:{},run(){return {};}});
export const cli=defineNode({id:"entry.cli",node_type:"vibeflow.type.process",rulesets:[],contract:{input_semantics:{"string":["Selected entry input"]},requires:[{type:"string",cardinality:"exactly_one",display_name:"Text"}],output_semantics:{seed:["Selected seed"]},provides:[{key:"seed",type:"seed",display_name:"Seed"}]},run(inputs){console.log("entered CLI");return {seed:Number(inputs.string.value)};}});
export const gui=defineNode({id:"entry.gui",node_type:"vibeflow.type.process",rulesets:[],contract:{input_semantics:{"number":["Selected entry input"]},requires:[{type:"number",cardinality:"exactly_one",display_name:"Number"}],output_semantics:{seed:["Selected seed"]},provides:[{key:"seed",type:"seed",display_name:"Seed"}]},run(inputs){console.log("entered GUI");return {seed:inputs.number.value};}});
export const core=defineNode({id:"entry.core",node_type:"vibeflow.type.process",rulesets:[],contract:{params_schema:{factor:{type:"integer"}},params_defaults:{factor:2},input_semantics:{"seed":["Selected entry input"]},requires:[{type:"seed",cardinality:"exactly_one",display_name:"Seed"}],output_semantics:{answer:["Scaled seed"]},provides:[{key:"answer",type:"number",display_name:"Answer"}]},run(inputs,params){return {answer:inputs.seed.value*params.factor};}});
'''


@pytest.fixture(scope="module")
def entry_project(tmp_path_factory,toolchain,request):
    root=tmp_path_factory.mktemp("named-entries")
    language=request.param
    if language.startswith("python"):
        app=workspace(root,PYTHON,plugin='''from vibeflow.targets.python.sdk import Plugin,data_schema
plugin=Plugin(id="entries",resources=[data_schema(type_key=key,schema={"type":kind}) for key,kind in [("number","number"),("string","string"),("seed","number")]])
''')
        workspace_path=root / "vibeflow_config.jsonc";plugin="plugins/example/plugin.py"
    else:
        app=root / "app"
        workspace_path, starter_config=javascript_project(app,JAVASCRIPT,'''import {definePlugin,defineDataSchema} from "@vibeflow/plugin";
export const plugin=definePlugin({id:"entries",resources:[["number","number"],["string","string"],["seed","number"]].map(([type_key,type])=>defineDataSchema({type_key,schema:{type}}))});
''');plugin="plugins/demo/plugin.ts"
        starter_config.unlink()
    nodes=[{"id":name,"definition_id":"entry."+("boundary" if name in {"cli_start","gui_start","end"} else name),
        "display_name":name,"description":"Named entry "+name,**({"join_policy":"all"} if name=="core" else {})}
        for name in ("cli_start","gui_start","cli","gui","core","end")]
    entries={name:{"start":name+"_start","inputs":[{"key":key,"type":kind,"required":True,"display_name":key}],
        "outputs":[{"type":"number","as":name+"_answer","cardinality":"exactly_one","display_name":"Answer"}]}
        for name,key,kind in (("cli","text","string"),("gui","value","number"))}
    if language.startswith("python-delegate"):
        entries["gui"]["inputs"][0]["key"] = "cli.argv"
    config=write(app / "configs/main.jsonc",{"plugins":[{"source":{"kind":"file","ref":plugin}}],"pipeline":{
        "nodes":nodes,"edges":[route(a, b) for a,b in (("cli_start","cli"),("gui_start","gui"),("cli","core"),("gui","core"),("core","end"))],
        "entries":entries,"entry_mode":"async" if language.endswith("-async") else "sync"}})
    args=["build","--workspace",workspace_path,"--config",config,"--out-dir",root / "bundle"]
    if language.startswith("javascript"):args += ["--target","node","--profile","esm-module"]
    result=cli(root,*args)
    return language,root,config,json.loads(result.stdout)


@pytest.mark.parametrize("name,initial,expected",[("cli",{"text":"7"},14),("gui",{"value":3},6)])
@pytest.mark.parametrize("entry_project",["python","javascript","javascript-async"],indirect=True)
def test_named_entry_runs_only_its_selected_path(entry_project,tmp_path,name,initial,expected):
    language,root,config,built=entry_project
    request=write(tmp_path / "request.json",{"entry":name,"initial":initial,"options":{"entry":name},
        "mode":"async" if language=="javascript-async" else "sync"})
    if language=="python":
        result=command(sys.executable,"-B",ROOT / "tests/e2e/applications/python_run.py","bundle",root / "bundle",request,
            tmp_path / "runs",cwd=tmp_path,env={"PYTHONPATH":None},timeout=20)
        output=json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))["outputs"]
    else:
        result=command("node",ROOT / "tests/e2e/applications/javascript_run.mjs",built["entry"],request,cwd=tmp_path,timeout=20)
        output=json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))["output"]
    assert output=={name+"_answer":expected}
    assert "entered "+name.upper() in result.stdout
    assert "entered "+("GUI" if name=="cli" else "CLI") not in result.stdout


@pytest.mark.parametrize("entry_project", ["python", "javascript"], indirect=True)
@async_case
async def test_coordinated_hosts_report_the_entry_that_ran(entry_project, tmp_path):
    language, root, config, _ = entry_project
    data = json.loads(config.read_text(encoding="utf-8"))
    pipeline = data["pipeline"]
    pipeline["default_entry"] = "gui"
    pipeline["inputs"] = pipeline["entries"]["gui"].pop("inputs")
    pipeline["outputs"] = pipeline["entries"]["gui"].pop("outputs")
    configured = write(config.with_name("with_default.jsonc"), data)
    bundle_path = tmp_path / "bundle"
    args = ["build", "--workspace", root / "vibeflow_config.jsonc", "--config", configured, "--out-dir", bundle_path]
    if language == "javascript":
        args += ["--target", "node", "--profile", "single-esm"]
    built = json.loads(cli(tmp_path, *args).stdout)
    reference = json.loads((bundle_path / "workflow-launches.json").read_text(encoding="utf-8"))["workflow"]
    requests = [(reference, {"value": 3}), ({**reference, "entry": "cli"}, {"text": "7"})]
    expected = [("gui", {"gui_answer": 6}), ("cli", {"cli_answer": 14})]

    if language == "python":
        bundle = load_bundle(bundle_path)
        scope = Coordinator()
        try:
            bind_workflow(scope, bundle.workflow_descriptor, lambda **options: bundle.create_runtime(
                run_dir=tmp_path / options["workflow_instance_id"], **options))
            reports = [await scope.run(ref, inputs) for ref, inputs in requests]
        finally:
            await scope.aclose()
        host = [sys.executable, "-B", "-m", "vibeflow.coordination", "run-python",
                "--run-root", str(tmp_path / "runs"), "--preview-root", str(tmp_path / "preview")]
        hosts = [host + ["--bundle", str(bundle_path)],
                 host + ["--workspace", str(root / "vibeflow_config.jsonc"), "--config", str(configured)]]
    else:
        modules = ROOT / "src/vibeflow/targets/javascript/resources/coordination"
        app = write(tmp_path / "app.mjs", f'''
import {{Coordinator}} from {json.dumps((modules / "coordinator.mjs").as_uri())};
import {{runWorkflow, workflowDescriptor}} from {json.dumps(Path(built["entry"]).as_uri())};
const scope = new Coordinator();
scope.bind(workflowDescriptor, runWorkflow);
try {{
  const reports = [];
  for (const [reference, inputs] of {json.dumps(requests)})
    reports.push(await scope.run(reference, inputs));
  console.log(JSON.stringify(reports));
}} finally {{ await scope.close(); }}
''')
        reports = json.loads(command("node", app, cwd=tmp_path).stdout.splitlines()[-1])
        hosts = [["node", str(modules / "workflow_node.mjs"), built["entry"]]]
    assert [(report["entry"], report["outputs"]) for report in reports] == expected, reports

    for command_line in hosts:
        launch = {"kind": "process", "command": command_line, "cwd": str(tmp_path)}
        with WorkflowServer(launches=[{"workflow": ref, "launch": launch} for ref, _ in requests]) as server:
            caller = await WorkflowClient.open(server.url)
            try:
                reports = []
                for ref, inputs in requests:
                    child = await caller.call(ref, inputs=inputs, launch=launch, timeout=10)
                    reports.append(await caller.wait(child["id"], timeout=15))
                assert [(report["entry"], report["outputs"]) for report in reports] == expected, reports
            finally:
                await caller.finish()


@pytest.mark.parametrize("entry_project", ["python"], indirect=True)
def test_source_checks_effective_params_in_the_selected_entry(entry_project, tmp_path):
    _, root, config, _ = entry_project
    value = json.loads(config.read_text(encoding="utf-8"))
    value["rulesets"] = []
    gui = next(call for call in value["pipeline"]["nodes"] if call["id"] == "gui")
    gui["config"] = {"scale": "wrong"}
    broken = write(config.with_name("wrong_gui_config.jsonc"), value)
    options = ["--workspace", root / "vibeflow_config.jsonc", "--config", broken]
    checked = cli(root, "validate", *options, "--json", success=False)
    assert checked.returncode == 1
    assert any(item["code"] == "NODE.CONFIG.INVALID" and item["details"]["call_path"] == ["gui"]
               for item in findings(checked)), checked.stdout

    cli_input = write(tmp_path / "cli.json", {"text": "7"})
    selected = cli(root, "run", *options, "--entry", "cli", "--input", cli_input,
        "--run-root", tmp_path / "runs")
    assert "entered CLI" in selected.stdout and "entered GUI" not in selected.stdout
    gui_input = write(tmp_path / "gui.json", {"value": 3})
    refused = cli(root, "run", *options, "--entry", "gui", "--input", gui_input,
        "--run-root", tmp_path / "runs", success=False)
    assert refused.returncode == 1 and "NODE.CONFIG.INVALID" in refused.stdout and "Traceback" not in refused.stderr


@pytest.mark.parametrize("entry_project", ["python"], indirect=True)
def test_source_run_checks_only_the_selected_calls_but_build_checks_both_entries(entry_project, tmp_path):
    _, root, config, _ = entry_project
    value = json.loads(config.read_text(encoding="utf-8"))
    value["rulesets"] = []
    plugin = "plugins/entry_guard/plugin.py"
    write(root / "app" / plugin, '''
from vibeflow.targets.python.sdk import Plugin, rule, ruleset

@rule(id="entry.reject_call", scope="call")
def reject(context, inputs, params):
    return {"findings": [{"code": "ENTRY.LOCAL_REJECTED", "severity": "error",
        "object_type": "node", "object_id": context.subject["call_id"],
        "message": "This call was rejected by its local Rule"}]}

guard = ruleset(id="entry.guard", calls=[{"id": "reject", "rule_id": "entry.reject_call"}],
                entrypoints={"import": [], "static": [], "run": ["reject"]})
plugin = Plugin(id="entry.guard_plugin", resources=[reject, guard])
''')
    value["plugins"].append({"source": {"kind": "file", "ref": plugin}})
    pipeline = value["pipeline"]
    core = next(call for call in pipeline["nodes"] if call["id"] == "core")
    pipeline["nodes"].remove(core)
    pipeline["nodes"] += [
        {**core, "id": "good_call"},
        {**core, "id": "blocked_call", "rulesets": ["entry.guard"]},
    ]
    pipeline["edges"] = [edge for edge in pipeline["edges"] if "core" not in (edge["from"], edge["to"])]
    pipeline["edges"] += [route("cli", "good_call"), route("gui", "blocked_call"),
                          route("good_call", "end"), route("blocked_call", "end")]
    path = write(config.with_name("local_rules.jsonc"), value)
    options = ["--workspace", root / "vibeflow_config.jsonc", "--config", path]

    cli(root, "validate", *options, "--json")
    accepted = cli(root, "run", *options, "--entry", "cli",
        "--input", write(tmp_path / "cli.json", {"text": "7"}), "--run-root", tmp_path / "runs")
    assert "entered CLI" in accepted.stdout
    refused = cli(root, "run", *options, "--entry", "gui",
        "--input", write(tmp_path / "gui.json", {"value": 3}), "--run-root", tmp_path / "runs", success=False)
    payload = json.loads(refused.stdout)
    assert payload["health"]["info"]["entry"] == "gui", payload
    bundle = tmp_path / "bundle"
    built = cli(root, "build", *options, "--out-dir", bundle, success=False)
    for result in (refused, built):
        assert result.returncode == 1
        assert any(item["code"] == "ENTRY.LOCAL_REJECTED" and item["object_id"] == "blocked_call"
                   for item in findings(result)), result.stdout
    assert not bundle.exists()


@pytest.mark.parametrize("entry_project", ["python", "python-async", "javascript", "javascript-async"], indirect=True)
def test_named_entries_keep_distinct_overrides_for_the_same_nodeset(entry_project, tmp_path):
    language, root, config, _ = entry_project
    python = language.startswith("python")
    entry_mode = "async" if language.endswith("-async") else "sync"
    value = json.loads(config.read_text(encoding="utf-8"))
    graph = value["pipeline"]
    graph["inputs"] = graph["entries"]["gui"].pop("inputs")
    graph["outputs"] = graph["entries"]["gui"].pop("outputs")
    calls = {call["id"]: call for call in graph["nodes"]}
    leaf = {key: item for key, item in calls["core"].items() if key != "join_policy"}
    graph["nodes"].remove(calls["core"])
    graph["edges"] = [edge for edge in graph["edges"] if "core" not in (edge["from"], edge["to"])]
    seed = {"type": "seed", "display_name": "Seed"}
    write(config.parent / "nodeset_types/scale.jsonc", {
        "type_key": "entry.scale", "display_name": "Scale a seed", "description": "Scale with the caller's factor",
        "requires": [{**seed, "cardinality": "exactly_one"}],
        "provides": [{"key": "answer", "type": "number", "display_name": "Answer"}],
        "rulesets": [],
        "pipeline": {
            "nodes": [{**calls["cli_start"], "id": "start"}, leaf, calls["end"]],
            "edges": [route("start", "core"), route("core", "end")],
            "inputs": [{**seed, "key": "seed", "required": True}],
            "outputs": [{**graph["outputs"][0], "as": "answer"}],
        },
    })
    cases = [("cli", {"text": "7"}, 3, 21), ("gui", {"value": 4}, 5, 20)]
    for name, _, factor, _ in cases:
        call_id = name + "_scale"
        graph["nodes"].append({"id": call_id, "definition_id": "entry.scale", "display_name": call_id,
            "description": "Call the shared Nodeset", "node_configs": {"core": {"factor": factor}}})
        graph["edges"].extend([route(name, call_id), route(call_id, "end")])
    value.update(rulesets=[], nodeset_imports=[{"path": "nodeset_types/scale.jsonc"}])
    shared = write(config.with_name("shared.jsonc"), value)
    workspace_path = root / "vibeflow_config.jsonc"
    options = ["--workspace", workspace_path, "--config", shared]
    architecture_path = tmp_path / "architecture.jsonc"
    cli(root, "export-architecture", *options, "--output", architecture_path)
    architecture = json.loads("\n".join(architecture_path.read_text(encoding="utf-8").splitlines()[2:]))
    entries = architecture["workflow"]["entries"]
    body = architecture["nodeset_types"]["entry.scale"]["body"]
    assert "entries" not in body and "default_entry" not in body
    assert architecture["workflow"]["entry_mode"] == body["entry_mode"] == entry_mode
    for name, initial, _, _ in cases:
        assert set(entries[name]["nodes"]) == {name + "_start", name, name + "_scale", "end"}
        assert [port["key"] for port in entries[name]["inputs"]] == list(initial)
        assert [port["as"] for port in entries[name]["outputs"]] == [name + "_answer"]
    bundle = tmp_path / "bundle"
    target = [] if python else ["--target", "node", "--profile", "single-esm"]
    built = json.loads(cli(root, "build", *options, *target, "--out-dir", bundle).stdout)
    moved = bundle.rename(tmp_path / "relocated")
    for name, initial, _, answer in cases:
        request = write(tmp_path / f"{name}.json", {"entry": name, "initial": initial,
            "options": {"entry": name}, "workspace": str(workspace_path), "mode": entry_mode})
        if python:
            for mode, path in (("source", shared), ("bundle", moved)):
                result = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                    mode, path, request, tmp_path / "runs", cwd=tmp_path,
                    env={"PYTHONPATH": None} if mode == "bundle" else None)
                payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
                assert payload["outputs"] == {name + "_answer": answer}
        else:
            entry = moved / Path(built["entry"]).relative_to(bundle)
            result = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs", entry, request, cwd=tmp_path)
            payload = json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
            assert payload["output"] == {name + "_answer": answer}


@pytest.mark.parametrize("entry_project", ["python"], indirect=True)
def test_source_entry_planned_check_uses_only_referenced_definitions(entry_project, tmp_path):
    _, root, config, _ = entry_project
    value = json.loads(config.read_text(encoding="utf-8"))
    boundary = value["pipeline"]["nodes"][0]
    nodeset_dir = config.parent / "nodeset_types"
    write(nodeset_dir / "live.jsonc", {"type_key": "entry.live", "display_name": "Live", "description": "A live subgraph",
        "requires": [], "provides": [], "rulesets": [],
        "pipeline": {"nodes": [{**boundary, "id": "start"}, {**boundary, "id": "end"}],
            "edges": [route("start", "end")]}})
    write(nodeset_dir / "draft.jsonc", {"type_key": "entry.draft", "display_name": "Draft", "description": "A draft subgraph",
        "requires": [], "provides": [], "status": "planned"})
    value.update(rulesets=[], nodeset_imports=[{"path": f"nodeset_types/{name}.jsonc"} for name in ("live", "draft")],
        pipeline={"nodes": [{**boundary, "id": "live_start"}, {**boundary, "id": "draft_start"},
            {**boundary, "id": "live", "definition_id": "entry.live"},
            {**boundary, "id": "draft", "definition_id": "entry.draft"}, {**boundary, "id": "end"}],
            "edges": [route("live_start", "live"), route("draft_start", "draft"), route("live", "end"), route("draft", "end")],
            "entries": {name: {"start": name + "_start"} for name in ("live", "draft")}})
    workflow = write(config.with_name("entry-plans.jsonc"), value)
    runs = tmp_path / "runs"
    options = ["--workspace", root / "vibeflow_config.jsonc", "--config", workflow]
    for imports in (value["nodeset_imports"], list(reversed(value["nodeset_imports"]))):
        write(workflow, {**value, "nodeset_imports": imports})
        report = json.loads(cli(root, "validate", *options, "--json").stdout)
        assert [item["id"] for item in report["info"]["planned"]] == ["nodeset.entry.draft"]
    args = ["run", *options, "--run-root", runs]
    cli(root, *args, "--entry", "live", "--run-id", "live")
    live = json.loads((runs / "live/health_report.json").read_text(encoding="utf-8"))
    assert live["info"]["entry"] == "live" and live["info"]["planned"] == []
    refused = cli(root, *args, "--entry", "draft", "--run-id", "draft", success=False)
    assert refused.returncode == 1
    draft = json.loads((runs / "draft/health_report.json").read_text(encoding="utf-8"))
    assert any(error["code"] == "GRAPH.PLANNED.NODE_IN_RUN" and "entry.draft" in error["message"]
        for error in draft["errors"]), draft

    # An executable stub replaces the declared body, which remains a draft for review.
    write(nodeset_dir / "draft.jsonc", {
        "type_key": "entry.draft", "display_name": "Draft", "description": "Declares the future implementation",
        "requires": [], "provides": [], "rulesets": [],
        "pipeline": {"nodes": [{**boundary, "id": "start"},
            {"id": "unfinished", "display_name": "Unfinished", "description": "A planned calculation",
             "status": "planned", "node_type": "vibeflow.type.process", "requires": [], "provides": []},
            {**boundary, "id": "end"}], "edges": [route("start", "unfinished"), route("unfinished", "end")]},
    })
    write(config.parent.parent / "stubs" / "draft.py", "def run_stub(inputs, params):\n    return {}\n")
    draft_call = next(node for node in value["pipeline"]["nodes"] if node["id"] == "draft")
    draft_call.update(status="planned", requires=[], provides=[],
                      planned_behavior={"kind": "python_stub", "stub_module": "stubs/draft.py"})
    write(workflow, value)
    cli(root, *args, "--entry", "draft", "--run-id", "draft-stub", "--allow-planned-stub")
    trace = (runs / "draft-stub/runtime_trace.jsonl").read_text(encoding="utf-8")
    assert "planned_stub" in trace and "unfinished" not in trace


@pytest.mark.parametrize("entry_project", ["python"], indirect=True)
def test_source_entry_reports_only_its_topology_warnings(entry_project, tmp_path):
    _, root, config, _ = entry_project
    write(config.parent.parent / "nodes/ambient.py", '''from vibeflow.targets.python.sdk import node

@node(id="entry.ambient", node_type="vibeflow.type.global_state", rulesets=[], contract={})
class Ambient:
    def run_pure(self, inputs, params):
        return {}

@node(id="entry.normal", node_type="vibeflow.type.process", rulesets=[], contract={})
class Normal:
    def run_pure(self, inputs, params):
        return {}
''')
    value = json.loads(config.read_text(encoding="utf-8"))
    boundary = value["pipeline"]["nodes"][0]
    value.update(rulesets=["vibeflow.workflow"], pipeline={
        "nodes": [{**boundary, "id": name, "definition_id": definition} for name, definition in
                  (("left_start", "entry.boundary"), ("right_start", "entry.boundary"),
                   ("ambient", "entry.ambient"), ("normal", "entry.normal"), ("end", "entry.boundary"))],
        "edges": [route("left_start", "ambient"), route("right_start", "normal"), route("ambient", "end"), route("normal", "end")],
        "entries": {"left": {"start": "left_start"}, "right": {"start": "right_start"}},
    })
    workflow = write(config.with_name("entry-locks.jsonc"), value)
    args = ["--workspace", root / "vibeflow_config.jsonc", "--config", workflow]
    code = "GRAPH.EXECUTION_LOCK.GLOBAL_STATE_UNCOORDINATED"
    full = json.loads(cli(root, "validate", *args, "--json").stdout)
    assert [row["object_id"] for row in full["warnings"] if row["code"] == code] == ["ambient"]
    runs = tmp_path / "runs"
    for entry, expected in (("right", []), ("left", ["ambient"])):
        cli(root, "run", *args, "--entry", entry, "--run-root", runs, "--run-id", entry)
        report = json.loads((runs / entry / "health_report.json").read_text(encoding="utf-8"))
        assert report["info"]["entry"] == entry
        assert [row["object_id"] for row in report["warnings"] if row["code"] == code] == expected
        preview = json.loads((runs / entry / "preview.json").read_text(encoding="utf-8"))
        snapshot = (runs / entry / preview["directory"] / "snapshot.js").read_text(encoding="utf-8")
        graph = json.loads(snapshot[snapshot.index("(") + 1:snapshot.rindex(")")])["architecture"]["workflow"]
        ambient = next(node for node in graph["nodes"] if node["id"] == "ambient")
        assert ambient["contains_global_state"] is (True if expected else None)
        assert ambient.get("execution_checked", True) is bool(expected)

    driver = write(tmp_path / "compile_selected.py", '''
import json
from pathlib import Path
import sys
from vibeflow.block_compiler import compile_workflow
from vibeflow.core.compiler import GraphCompileError
from vibeflow.core.workflows.entries import project_execution_entry
from vibeflow.targets.python.project.compiler import GraphCompiler
from vibeflow.tooling.application.python.workspace_service import load_workspace_graph_for_export
from vibeflow.tooling.project.workspace_loader import load_workspace_config

workspace = load_workspace_config(Path(sys.argv[1]))
graph, _, registry, _, error = load_workspace_graph_for_export(Path(sys.argv[2]), workspace=workspace)
if error:
    raise RuntimeError(error.to_dict())
checked = GraphCompiler().compile_with_findings(graph, registry=registry, execution_entry="right")
result = {"selected": compile_workflow(checked).selected_entry}
try:
    project_execution_entry(checked, "left")
except GraphCompileError as error:
    result["unchecked"] = error.rule_id
declarations = GraphCompiler().compile_with_findings(graph, registry=registry, declaration_only=True)
try:
    compile_workflow(declarations)
except GraphCompileError as error:
    result["declarations"] = error.rule_id
print(json.dumps(result))
''')
    result = command(sys.executable, "-B", driver, root / "vibeflow_config.jsonc", workflow, cwd=tmp_path)
    assert json.loads(result.stdout) == {"selected": "right", "unchecked": "GRAPH.ENTRY.EXECUTION_SCOPE",
                                        "declarations": "GRAPH.EXECUTION.NOT_CHECKED"}


@pytest.mark.parametrize("entry_project", ["javascript"], indirect=True)
def test_javascript_reviews_a_draft_body_lock_and_builds_the_implemented_body(entry_project, tmp_path):
    _, root, config, _ = entry_project
    value = json.loads(config.read_text(encoding="utf-8"))
    boundary = value["pipeline"]["nodes"][0]
    declaration = {"type_key": "entry.draft", "display_name": "Draft", "description": "Draft body",
                   "requires": [], "provides": [], "rulesets": [], "status": "planned", "expand": False}
    declaration["pipeline"] = {
        "nodes": [{**boundary, "id": name} for name in ("start", "work", "end")],
        "edges": [route("start", "work"), route("work", "end")],
    }
    lock = {"key": "entry.draft.lock"}
    declaration["pipeline"]["nodes"][1]["execution_lock"] = lock
    draft = write(config.parent / "nodeset_types/locked-draft.jsonc", declaration)
    value.update(rulesets=[], nodeset_imports=[{"path": "nodeset_types/locked-draft.jsonc"}], pipeline={
        "nodes": [{**boundary, "id": "start"}, {**boundary, "id": "draft", "definition_id": "entry.draft"},
                  {**boundary, "id": "end"}],
        "edges": [route("start", "draft"), route("draft", "end")],
    })
    workflow = write(config.with_name("draft-lock.jsonc"), value)
    args = ["--workspace", root / "vibeflow_config.jsonc", "--config", workflow]
    cli(root, "validate", *args, "--json")
    output = tmp_path / "architecture.jsonc"
    cli(root, "export-architecture", *args, "--output", output)
    architecture = json.loads("\n".join(output.read_text(encoding="utf-8").splitlines()[2:]))
    work = next(row for row in architecture["nodeset_types"]["entry.draft"]["body"]["nodes"] if row["id"] == "work")
    assert work["effective_execution_lock"] == {**lock, "scope": "node", "inherited": False}
    write(draft, {**declaration, "status": "implemented"})
    cli(root, "validate", *args, "--json")
    built = json.loads(cli(root, "build", *args, "--target", "node", "--profile", "single-esm",
                           "--out-dir", tmp_path / "bundle").stdout)
    request = write(tmp_path / "request.json", {"initial": {}, "runtime_options": {"trace": "boundary"}})
    result = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs", built["entry"], request, cwd=tmp_path)
    assert 'RESULT ' in result.stdout


@pytest.mark.parametrize("entry_project", ["python", "javascript"], indirect=True)
@pytest.mark.parametrize("field, value, code", [
    ("pipeline.entries", {"direct": {"start": "start"}}, "CONFIG.ENTRY.INVALID"),
    ("pipeline.default_entry", "", "CONFIG.ENTRY.INVALID"),
    ("pipeline.entry_mode", "async", "CONFIG.ENTRY.INVALID"),
    ("plugins", [{"source": {"kind": "file", "ref": "missing-plugin.py"}}],
     "CONFIG.SCHEMA.NODESET_FIELD_REMOVED"),
])
def test_nodeset_definitions_reject_workflow_fields(entry_project, tmp_path, field, value, code):
    language, root, config, _ = entry_project
    workflow = json.loads(config.read_text(encoding="utf-8"))
    boundary = workflow["pipeline"]["nodes"][0]
    declaration = {"type_key": "entry.nested", "display_name": "Nested",
        "description": "A child of the root workflow", "requires": [], "provides": [], "rulesets": [],
        "pipeline": {"nodes": [{**boundary, "id": "start"}, {**boundary, "id": "end"}], "edges": [route("start", "end")]}}
    if field.startswith("pipeline."):
        declaration["pipeline"][field.removeprefix("pipeline.")] = value
    else:
        declaration[field] = value
    definition = write(config.parent / "nodeset_types/invalid_entry.jsonc", declaration)
    workflow.update(rulesets=[], nodeset_imports=[{"path": "nodeset_types/invalid_entry.jsonc"}], pipeline={
        "nodes": [{**boundary, "id": "start"}, {**boundary, "id": "nested", "definition_id": "entry.nested"},
            {**boundary, "id": "end"}], "edges": [route("start", "nested"), route("nested", "end")]})
    nested = write(config.with_name("invalid-entry.jsonc"), workflow)
    args = ["--workspace", root / "vibeflow_config.jsonc", "--config", nested]
    target = ["--target", "node", "--profile", "single-esm"] if language == "javascript" else []
    out_dir = tmp_path / "bundle"
    for action, extra in (("validate", ["--json"]), ("build", ["--out-dir", out_dir, *target])):
        result = cli(root, action, *args, *extra, success=False)
        assert result.returncode == 1 and "Traceback" not in result.stderr
        assert any(row["code"] == code and "root" in row["message"]
                   and row["source_location"]["path"] == str(definition)
                   and row["source_location"]["field"].endswith("." + field)
                   for row in findings(result)), result.stdout
    assert not out_dir.exists()
    nested.unlink()
    definition.unlink()


@pytest.mark.parametrize("entry_project", ["python", "javascript"], indirect=True)
def test_default_rules_reject_disconnected_named_entries(entry_project, tmp_path):
    language, root, config, _ = entry_project
    value = json.loads(config.read_text(encoding="utf-8"))
    pipeline = value["pipeline"]
    for node in list(pipeline["nodes"]):
        if node["id"] in {"core", "end"}:
            pipeline["nodes"].append({**node, "id": "gui_" + node["id"]})
    pipeline["edges"].remove(route("gui", "core"))
    pipeline["edges"].extend([
        route("gui", "gui_core"), route("gui_core", "gui_end"),
        {"from": "cli", "to": "gui_core", "schedule": False, "transfer": True},
    ])
    disconnected = write(config.with_name("disconnected.jsonc"), value)
    project_config = config.parent.parent / "vibeflow_project.jsonc"
    project = json.loads(project_config.read_text(encoding="utf-8"))
    project["architecture"] = {"documents": [{
        "workflow": "configs/disconnected.jsonc", "document": "DISCONNECTED_ARCHITECTURE.jsonc",
    }]}
    write(project_config, project)
    options = ["--workspace", root / "vibeflow_config.jsonc", "--config", disconnected]
    reviewed = cli(root, "review", *options, success=False)
    assert reviewed.returncode == 1, reviewed.stdout + reviewed.stderr
    errors = [item for item in findings(reviewed) if item["severity"] == "error"]
    assert {item["code"] for item in errors} == {"GRAPH.FLOW.DISCONNECTED"}, errors
    components = {tuple(group["entries"]): set(group["nodes"])
                  for group in errors[0]["details"]["components"]}
    assert components == {("cli",): {"cli_start", "cli", "core", "end"},
                          ("gui",): {"gui_start", "gui", "gui_core", "gui_end"}}

    target = tmp_path / "disconnected-bundle"
    build = ["build", *options, "--out-dir", target]
    if language == "javascript":
        build += ["--target", "node", "--profile", "esm-module"]
    rejected = cli(root, *build, success=False)
    assert rejected.returncode == 1 and "GRAPH.FLOW.DISCONNECTED" in rejected.stdout + rejected.stderr
    assert not target.exists()


@pytest.mark.parametrize("entry_project",["python","javascript","javascript-async"],indirect=True)
def test_named_entry_contract_errors_are_specific(entry_project,tmp_path):
    language,root,config,built=entry_project
    for selection,initial,needle in ((None,{"text":"7"},"select a workflow entry"),("gui",{},"required"),
        ("gui",{"text":"7"},"unknown")):
        request=write(tmp_path / "request.json",{"entry":selection,"initial":initial,"options":{"entry":selection},
            "mode":"async" if language=="javascript-async" else "sync"})
        if language=="python":
            result=command(sys.executable,"-B",ROOT / "tests/e2e/applications/python_run.py","bundle",root / "bundle",request,
                tmp_path / "runs",cwd=tmp_path,env={"PYTHONPATH":None},success=False)
        else:result=command("node",ROOT / "tests/e2e/applications/javascript_run.mjs",built["entry"],request,cwd=tmp_path,success=False)
        assert result.returncode!=0 and needle in (result.stdout+result.stderr).lower(),result.stdout+result.stderr


@pytest.mark.parametrize("entry_project", ["python"], indirect=True)
@pytest.mark.parametrize("requested", [None, "gUi"])
def test_python_source_and_bundle_cli_report_entry_selection(entry_project, tmp_path, requested):
    _, root, config, _ = entry_project
    runs = tmp_path / "runs"
    options = ["--run-root", runs]
    if requested is not None:
        options += ["--entry", requested]
    source = cli(tmp_path, "run", "--config", config, *options, "--run-id", "source", success=False)
    bundle = command(sys.executable, "-B", root / "bundle/run.py", "run",
        *options, "--run-id", "bundle", cwd=tmp_path, env={"PYTHONPATH": None}, success=False)

    expected_code = "WORKFLOW.ENTRY.REQUIRED" if requested is None else "WORKFLOW.ENTRY.UNKNOWN"
    reasons = []
    for name, result in [("source", source), ("bundle", bundle)]:
        payload = json.loads(result.stdout)
        assert result.returncode == 1 and payload["status"] == "ERROR", payload
        assert "Traceback" not in result.stderr
        assert payload["health"] == json.loads((runs / name / "health_report.json").read_text())
        [finding] = payload["health"]["errors"]
        assert finding["code"] == expected_code
        assert finding["details"]["requested_entry"] == requested
        assert set(finding["details"]["available_entries"]) == {"cli", "gui"}
        assert finding["message"] in payload["error"]
        reasons.append(finding["message"])
    assert reasons[0] == reasons[1]


@pytest.mark.parametrize("entry_project",["javascript","javascript-async"],indirect=True)
def test_javascript_entry_schema_value_rejection(entry_project,tmp_path):
    language,root,config,built=entry_project
    request=write(tmp_path / "request.json",{"initial":{"value":"bad"},"options":{"entry":"gui"},
        "mode":"async" if language=="javascript-async" else "sync"})
    result=command("node",ROOT / "tests/e2e/applications/javascript_run.mjs",built["entry"],request,cwd=tmp_path,success=False)
    payload=json.loads(next(line[8:] for line in result.stdout.splitlines() if line.startswith("FAILURE ")))
    assert result.returncode==1 and payload["code"]=="VF_INPUT_SCHEMA",payload


@pytest.mark.parametrize("entry_project", ["python-delegate", "python-delegate-async"], indirect=True)
def test_delegated_bundle_reports_selected_entry_contract(entry_project, tmp_path):
    language, root, _, _ = entry_project
    app = write(tmp_path / "delegate.py", """
import asyncio
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "_framework"))
from vibeflow.tooling.application.python import load_bundle

bundle = load_bundle(sys.argv[1])
options = dict(entry="gui", delegate_cli=True, run_root=sys.argv[2], run_id="gui")
if sys.argv[3] == "async":
    asyncio.run(bundle.run_async({"cli.argv": []}, **options))
else:
    bundle.run({"cli.argv": []}, **options)
""")
    runs = tmp_path / "runs"
    mode = "async" if language.endswith("-async") else "sync"
    result = command(sys.executable, "-B", app, root / "bundle", runs, mode, cwd=tmp_path,
                     env={"PYTHONPATH": None}, success=False)
    assert result.returncode == 1 and "invalid delegated CLI contract" in result.stderr
    report = json.loads((runs / "gui/health_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "FAIL"
    assert [error["code"] for error in report["errors"]] == [
        "CLI.DELEGATE.ARGV_INPUT", "CLI.DELEGATE.EXIT_OUTPUT", "CLI.DELEGATE.EXIT_PROVIDER",
    ]
    assert report["errors"][0]["details"]["inputs"] == [{"key": "cli.argv", "type": "number"}]


@pytest.mark.parametrize("entry_project",["javascript"],indirect=True)
def test_generated_typescript_contract_accepts_good_and_rejects_wrong_callers(entry_project,toolchain,tmp_path):
    language,root,config,built=entry_project
    write(root / "package.json",{"type":"module"})
    source=write(root / "use.mts",'''
import {runWorkflow} from './bundle/workflow.js';
const a:number=runWorkflow({text:"7"},{entry:"cli"}).cli_answer;
const b:number=runWorkflow({value:3},{entry:"gui"}).gui_answer;
// @ts-expect-error wrong selected input contract
runWorkflow({text:"7"},{entry:"gui"});
// @ts-expect-error missing entry selection
runWorkflow({text:"7"});
// @ts-expect-error wrong selected output alias
runWorkflow({value:3},{entry:"gui"}).cli_answer;
''')
    command("node",toolchain / "node_modules/typescript/bin/tsc","--strict","--noEmit","--target","es2022","--module","nodenext",source,cwd=root)
