"""SDK values and configuration policy observed by real commands/applications."""
import json
from pathlib import Path
import sys

import pytest

from sandbox.python.runtime_observation.project import write_project
from .host_projects import register
from .support import ROOT, cli, command, example, findings, workspace, write


DEFAULTS=[("string","a"),("integer",1),("boolean",True),("array",[]),("array",["a"]),
    ("object",{}),("object",{"a":1}),("number",1.5),("null",None),("array",[["a"],[]]),
    ("array",[{"a":1}]),("object",{"a":["x"]}),("object",{"a":{"b":1}}),("array",[{"a":[1,{"b":[]}]}])]


@pytest.mark.parametrize("schema,value",DEFAULTS)
def test_sdk_defaults_reach_actual_node_as_native_values(tmp_path,schema,value):
    project=tmp_path / "project"
    write_project(project,schema,value)
    cli(tmp_path,"validate","--workspace",tmp_path / "vibeflow_config.jsonc","--config",project / "workflow.jsonc","--json")
    request=write(tmp_path / "request.json",{"workspace":str(tmp_path / "vibeflow_config.jsonc")})
    result=command(sys.executable,"-B",ROOT / "tests/e2e/applications/python_run.py","source",project / "workflow.jsonc",
        request,tmp_path / "runs",cwd=tmp_path)
    payload=json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["outputs"]["inspection"]=={"value":value,"native_type":type(value).__name__}


@pytest.mark.parametrize("old_form,code,field", [
    ("call", "CONFIG.SCHEMA.CALL_CONFIG_LOCATION", "pipeline.nodes[1].config"),
    ("edge", "CONFIG.SCHEMA.EDGE_ENDPOINT_REMOVED", "pipeline.edges[0].source"),
    ("scope", "CONFIG.SCHEMA.GLOBAL_CONFIG", "global_config.config"),
])
def test_removed_config_forms_point_to_the_current_spelling(tmp_path, old_form, code, field):
    project = tmp_path / "project"
    write_project(project, "integer", 1)
    path = project / "workflow.jsonc"
    workflow = json.loads(path.read_text(encoding="utf-8"))
    if old_form == "call":
        workflow["pipeline"]["nodes"][1]["cleanup_record_roots"] = 2
    elif old_form == "edge":
        workflow["pipeline"]["edges"][0] = {"source": "start", "target": "inspect"}
    else:
        workflow["global_config"] = {"values": {"cleanup_record_roots": 2}}
    write(path, workflow)
    result = cli(tmp_path, "validate", "--workspace", tmp_path / "vibeflow_config.jsonc",
        "--config", path, "--json", success=False)
    assert result.returncode == 1
    assert any(item["code"] == code and field in item["message"] for item in findings(result)), result.stdout


@pytest.mark.parametrize("execution",["plan","block","compiled"])
@pytest.mark.parametrize("selection",["defaults","call_override","runtime_override"])
def test_reusable_bundle_parameter_isolation(tmp_path,execution,selection):
    project=tmp_path / "project"
    write_project(project,"object",{"a":[{"b":[]}]})
    source=project / "nodes/steps.py"
    source.write_text(source.read_text(encoding="utf-8").replace(
        '        return {"result": {"value": value, "native_type": type(value).__name__}}',
        '''        nested = value["a"][0]["b"]
        shared = params["_global"]["scratch"]["visits"]
        before = len(nested)
        scope_before = len(shared)
        nested.append("visited")
        shared.append("visited")
        return {"result": {"before": before, "after": len(nested),
            "scope_before": scope_before, "scope_after": len(shared),
            "native": isinstance(value, dict) and isinstance(value["a"], list) and isinstance(nested, list)}}'''),encoding="utf-8")
    config=project / "workflow.jsonc"
    data=json.loads(config.read_text(encoding="utf-8"))
    data["global_config"]={"config":{"scratch":{"visits":[]}}}
    if selection=="call_override":
        data["pipeline"]["nodes"][1]["config"]={"cleanup_record_roots":{"a":[{"b":["configured"]}]}}
    write(config,data)
    target=tmp_path / "bundle"
    cli(tmp_path,"build","--workspace",tmp_path / "vibeflow_config.jsonc","--config",config,"--out-dir",target)
    application=write(tmp_path / "application.py",'''import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1]) / "_framework"))
from vibeflow.tooling.application.python import load_bundle
bundle=load_bundle(sys.argv[1])
override={"a":[{"b":["configured"]}]}
scope={"scratch":{"visits":["configured"]}}
options={"runtime_options":{"execution":sys.argv[2]},"run_dir":Path(sys.argv[1]).parent / "runs"}
if sys.argv[3]=="runtime_override":
    options["node_config_overrides"]={"inspect":{"cleanup_record_roots":override}}
    options["global_config"]=scope
runtime=bundle.create_runtime(**options)
rows=[runtime.run({}).get("inspection")["value"] for _ in range(2)]
other=bundle.create_runtime(**options)
rows.append(other.run({}).get("inspection")["value"])
print(json.dumps({"rows":rows,"caller_override":override,"caller_scope":scope}))
''')
    result=command(sys.executable,"-B",application,target,execution,selection,cwd=tmp_path,env={"PYTHONPATH":None})
    payload=json.loads(result.stdout)
    before=0 if selection=="defaults" else 1
    scope_before=int(selection=="runtime_override")
    assert payload["rows"]==[{"before":before,"after":before+1,"scope_before":scope_before,
        "scope_after":scope_before+1,"native":True}]*3
    assert payload["caller_override"]=={"a":[{"b":["configured"]}]}
    assert payload["caller_scope"]=={"scratch":{"visits":["configured"]}}


@pytest.mark.parametrize("change,expected",[
    ({},"WORKSPACE.PROJECT_TARGET.MISSING"),
    ({"project_target":"other"},"WORKSPACE.PROJECT_TARGET.INVALID"),
    ({"project_target":"python","javascript":{"host_extensions":[]}},"WORKSPACE.PROJECT_TARGET.FIELD_CONFLICT"),
    ({"project_target":"javascript","javascript":{"host_extensions":[]}},"WORKSPACE.PROJECT_CONFIG.JAVASCRIPT"),
    ({"project_target":"python","runtime":{"status_interval":0}},"WORKSPACE.PROJECT_CONFIG.RUNTIME"),
    ({"project_target":"python","quality":{}},"WORKSPACE.PROJECT_CONFIG.UNKNOWN_FIELD"),
])
def test_project_configuration_errors_use_official_commands(tmp_path,change,expected):
    source=example(tmp_path / "source","python/minimal")
    write(source / "project/vibeflow_project.jsonc",change)
    result=cli(source,"validate","--workspace",source / "vibeflow_config.jsonc","--config",
        source / "project/configs/config.jsonc","--json",success=False)
    payload=json.loads(result.stdout)
    assert result.returncode==1 and payload["code"]==expected,payload
    assert Path(payload["details"]["path"]) == source / "project/vibeflow_project.jsonc",payload


@pytest.mark.parametrize("field",["unexpected","quality","target"])
def test_workspace_rejects_unknown_and_retired_configuration(tmp_path,field):
    source=example(tmp_path / "source","python/minimal")
    path=source / "vibeflow_config.jsonc";data=json.loads(path.read_text(encoding="utf-8"));data[field]={};write(path,data)
    result=cli(source,"validate","--workspace",path,"--config",source / "project/configs/config.jsonc","--json",success=False)
    payload=json.loads(result.stdout)
    assert result.returncode==1 and payload["status"]=="ERROR",payload
    assert payload["code"]=="WORKSPACE.UNKNOWN_FIELD" and field in payload["error"],payload
    assert payload["details"]["path"]==str(path),payload


def test_normal_sdk_file_reference_with_literal_path_characters(tmp_path):
    source=example(tmp_path / "source","python/minimal")
    old=source / "project/nodes/steps.py"
    path=old.with_name("计算 %# steps.py");old.rename(path)
    # Keep decorated source discoverable through its literal filename: inspection
    # and AOT loading must preserve '%' and '#' as ordinary path characters.
    target=tmp_path / "bundle"
    cli(source,"build","--workspace",source / "vibeflow_config.jsonc","--config",
        source / "project/configs/config_with_imports.jsonc","--out-dir",target)
    request=write(tmp_path / "request.json",{})
    result=command(sys.executable,"-B",ROOT / "tests/e2e/applications/python_run.py","bundle",target,request,
        tmp_path / "runs",cwd=tmp_path,env={"PYTHONPATH":None})
    payload=json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["outputs"]=={"value.out":5}


@pytest.mark.parametrize("target", ["python", "javascript"])
def test_workflow_node_requires_operations_with_rules_disabled(tmp_path, toolchain, target):
    app = tmp_path / "app"
    workspace_path = register(app, target)
    if target == "javascript":
        (app / "node_modules").symlink_to(toolchain / "node_modules", target_is_directory=True)
    config = write(app / "workflow.jsonc", {"rulesets": [], "pipeline": {"nodes": [{
        "id": "receive", "definition_id": "app.receive", "display_name": "Receive",
        "description": "Receive a message from a peer workflow.",
    }]}})

    for operations in ({}, {"workflow_operations": []}):
        definition = {"id": "app.receive", "node_type": "vibeflow.type.workflow",
                      "contract": {}, "rulesets": [], **operations}
        if target == "python":
            source = write(app / "nodes/receive.py", f'''from vibeflow.targets.python.sdk import node
@node(**{definition!r})
class Receive:
    async def run_pure(self, inputs, params, context):
        await context.workflow.receive()
        return {{}}
''')
        else:
            source = write(app / "nodes/receive.mjs", f'''import {{defineNode}} from "@vibeflow/plugin";
export const receive = defineNode({{
  ...{json.dumps(definition)},
  completion: "suspend", async run(inputs, params, context) {{ await context.workflow.receive(); return {{}}; }}
}});
''')
        result = cli(tmp_path, "validate", "--workspace", workspace_path, "--config", config, "--json", success=False)
        assert result.returncode == 1, result.stdout + result.stderr
        assert any(
            item["severity"] == "error" and item["code"] == "CONFIG.WORKFLOW_OPERATIONS.INVALID"
            and item["details"]["field"] == "workflow_operations"
            and item["source_location"]["path"] == str(source)
            and "app.receive" in item["message"]
            and "at least one entry in workflow_operations" in item["message"]
            for item in findings(result)
        ), result.stdout + result.stderr
        assert source.name in result.stdout, result.stdout

    write(config, {"rulesets": [], "pipeline": {"nodes": [{
        "id": "future", "status": "planned", "node_type": "vibeflow.type.process",
        "display_name": "Future step", "description": "Plan a different step.",
        "requires": [], "provides": [],
    }]}})
    unused = cli(tmp_path, "validate", "--workspace", workspace_path, "--config", config, "--json")
    assert all(item["code"] != "CONFIG.WORKFLOW_OPERATIONS.INVALID" for item in findings(unused))


@pytest.mark.parametrize("target", ["python", "javascript"])
def test_planned_workflow_requires_operations_in_call_config(tmp_path, toolchain, target):
    app = tmp_path / "app"
    workspace_path = register(app, target)
    if target == "javascript":
        (app / "node_modules").symlink_to(toolchain / "node_modules", target_is_directory=True)
    node = {"id": "future", "status": "planned", "node_type": "vibeflow.type.workflow", "requires": [], "provides": [],
            "display_name": "Future workflow", "description": "Coordinate with a peer workflow."}
    for operations in ({}, {"workflow_operations": []}):
        config = write(app / "workflow.jsonc", {"rulesets": [], "pipeline": {"nodes": [{**node, **operations}]}})
        result = cli(tmp_path, "validate", "--workspace", workspace_path,
                     "--config", config, "--json", success=False)
        assert result.returncode == 1, result.stdout + result.stderr
        assert any(
            item["severity"] == "error" and item["code"] == "CONFIG.WORKFLOW_OPERATIONS.INVALID"
            and item["source_location"]["path"] == str(config)
            and item["details"]["field"] == "workflow_operations"
            and "future" in item["message"] and "at least one entry in workflow_operations" in item["message"]
            for item in findings(result)
        ), result.stdout + result.stderr


@pytest.mark.parametrize("target", ["python", "javascript"])
def test_invalid_pipeline_output_reports_the_same_config_field(tmp_path, target):
    app = tmp_path / "app"
    workspace_path = register(app, target)
    config = write(app / "workflow.jsonc", {"rulesets": [], "pipeline": {
        "nodes": [{
            "id": "future", "status": "planned", "node_type": "vibeflow.type.process",
            "display_name": "Future", "description": "Plan the calculation", "requires": [], "provides": [],
        }],
        "outputs": [{"type": "example.number", "as": "result", "display_name": "Result"}],
    }})
    result = cli(tmp_path, "validate", "--workspace", workspace_path, "--config", config, "--json", success=False)
    errors = [item for item in findings(result) if item.get("severity") == "error"]
    assert result.returncode == 1 and any(
        item["code"] == "CONFIG.SCHEMA.PARSE"
        and item["source_location"] == {"path": str(config), "field": "pipeline.outputs[0].cardinality"}
        for item in errors
    ), result.stdout


@pytest.mark.parametrize("target", ["python", "javascript"])
@pytest.mark.parametrize("mode", [[], {}, "background"])
def test_invalid_entry_mode_reports_its_config_field(tmp_path, target, mode):
    app = tmp_path / "app"
    workspace_path = register(app, target)
    config = write(app / "workflow.jsonc", {"rulesets": [], "pipeline": {
        "entry_mode": mode,
        "nodes": [{"id": "future", "status": "planned", "node_type": "vibeflow.type.process",
                   "display_name": "Future", "description": "Plan the calculation", "requires": [], "provides": []}],
    }})
    result = cli(tmp_path, "validate", "--workspace", workspace_path, "--config", config, "--json", success=False)
    assert result.returncode == 1 and any(
        item["code"] == "CONFIG.SCHEMA.ENTRY_MODE"
        and item["source_location"] == {"path": str(config), "field": "pipeline.entry_mode"}
        for item in findings(result)
    ), result.stdout


def test_validate_reports_independent_graph_field_errors_together(tmp_path):
    project = tmp_path / "project"
    write_project(project, "integer", 1)
    config = project / "workflow.jsonc"
    workflow = json.loads(config.read_text(encoding="utf-8"))
    del workflow["pipeline"]["nodes"][1]["display_name"]
    workflow["pipeline"]["edges"][0]["schedule"] = "yes"
    workflow["pipeline"]["entry_mode"] = "background"
    workflow["pipeline"]["inputs"] = "invalid"
    workflow["global_config"] = {"values": {}}
    write(config, workflow)
    result = cli(tmp_path, "validate", "--workspace", tmp_path / "vibeflow_config.jsonc",
                 "--config", config, "--json", success=False)
    assert result.returncode == 1
    assert {item["source_location"].get("field", item["object_id"])
            for item in findings(result) if item["severity"] == "error"} == {
        "pipeline.nodes[1].display_name", "pipeline.edges[0].schedule", "pipeline.entry_mode",
        "pipeline.inputs", "global_config",
    }


def test_validate_reports_invalid_imported_nodeset_and_root_fields_together(tmp_path):
    source = example(tmp_path / "source", "python/minimal")
    configs = source / "project/configs"
    workflow = configs / "config_with_imports.jsonc"
    nodeset = configs / "nodeset_types/add_one.jsonc"
    data = json.loads(workflow.read_text(encoding="utf-8"))
    child = json.loads(nodeset.read_text(encoding="utf-8"))
    data["pipeline"]["entry_mode"] = "background"
    child["pipeline"]["max_steps"] = 0
    write(workflow, data)
    write(nodeset, child)
    result = cli(source, "validate", "--workspace", source / "vibeflow_config.jsonc",
                 "--config", workflow, "--json", success=False)
    errors = {item["code"]: item["source_location"] for item in findings(result)}
    assert errors["CONFIG.SCHEMA.ENTRY_MODE"] == {"path": str(workflow), "field": "pipeline.entry_mode"}
    assert errors["CONFIG.SCHEMA.MAX_STEPS"] == {"path": str(nodeset), "field": "nodeset_types[0].pipeline.max_steps"}
