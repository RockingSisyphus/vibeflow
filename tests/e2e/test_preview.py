"""Normal preview publication and user interaction, without fabricated snapshots."""
import json
from pathlib import Path
import shutil

import pytest

from .cooperation import prepare
from .support import ROOT, cli, command, example, findings, workspace, write, route


def records(work):
    return [json.loads(path.read_text(encoding="utf-8")) for path in (work / "vibeflow-preview").rglob("record.json")]


def call(name,definition="fixture.work",**fields):
    if fields.get("status")=="planned":
        fields={"requires":[],"provides":[],**fields}
        if definition=="fixture.work":
            fields.setdefault("node_type","vibeflow.type.process")
    return dict(id=name,definition_id=definition,display_name=name,description="Review "+name,**fields)


def definition(key,behavior,body=None):
    return dict(type_key=key,display_name=key,description="Draft "+key,status="planned",planned_behavior=behavior,
        requires=[],provides=[],rulesets=[],**({"pipeline":{"nodes":body}} if body else {}))


@pytest.mark.parametrize("target,config_name", [
    ("python", "config_with_imports.jsonc"), ("javascript", "greeting.jsonc"),
])
def test_review_publishes_selected_workflow_with_an_incomplete_project_index(tmp_path, toolchain, target, config_name):
    work = example(tmp_path / "source", f"{target}/minimal", toolchain if target == "javascript" else None)
    app = work / "project"
    project_path = app / "vibeflow_project.jsonc"
    project = json.loads(project_path.read_text(encoding="utf-8"))
    config_path = f"configs/{config_name}"
    project["architecture"] = {"documents": [{"workflow": config_path, "document": "ARCHITECTURE.jsonc"}]}
    write(project_path, project)
    write(app / "configs/draft.jsonc", '{"pipeline":')
    workspace_path = work / "vibeflow_config.jsonc"
    review = json.loads(cli(work, "review", "--workspace", workspace_path, "--config", app / config_path).stdout)
    assert review["published"] and (app / "ARCHITECTURE.jsonc").is_file()
    assert Path(review["preview"]).is_file() and any(item["id"] == review["preview_id"] for item in records(work))
    index = json.loads("\n".join(line for line in Path(review["project_architecture"]).read_text(encoding="utf-8").splitlines()
                                if not line.startswith("//")))
    assert not index["inventory_complete"]
    workflows = {item["path"]: item for root in index["roots"] for item in root["workflows"]}
    assert workflows[config_path]["architecture_exists"]
    assert workflows["configs/draft.jsonc"]["error"]

    check = cli(work, "quality-check", "--workspace", workspace_path, "--json", success=False)
    assert check.returncode == 1 and any(
        item["code"] == "CONFIG.JSON" and item["source_location"]["path"].endswith("/draft.jsonc")
        for item in findings(check)
    ), check.stdout


@pytest.mark.parametrize("target",["python","javascript"])
def test_planned_calls_in_actual_review(tmp_path,toolchain,browser_runtime,target):
    if target=="python":
        app=workspace(tmp_path,'''from vibeflow.targets.python.sdk import node
@node(id="fixture.work",node_type="vibeflow.type.process",rulesets=[],contract={})
class Work:
    def run_pure(self, inputs, params):
        return {}

@node(id="fixture.loop",node_type="vibeflow.type.loop",contract={},link_adapter=True)
class Loop:
    def run_pure(self, inputs, params):
        return {"max_iterations": 1, "stop_after": 1}

    def link_inputs(self, inputs, params):
        return {}

    def link_outputs(self, outputs, params):
        return {}
''')
        work=tmp_path
    else:
        work=example(tmp_path / "source","javascript/minimal",toolchain);app=work / "project"
        write(work / "project_rules.jsonc",{"rulesets":[]});write(app / "root_rules.jsonc",{"rulesets":[]})
        write(app / "nodes/work.mjs",'''import {defineNode} from "@vibeflow/plugin";
export const work=defineNode({id:"fixture.work",node_type:"vibeflow.type.process",rulesets:[],contract:{},run(){return {};}});
export const loop=defineNode({id:"fixture.loop",node_type:"vibeflow.type.loop",contract:{},
    run(){return {max_iterations:1,stop_after:1};},link_inputs(){return {};},link_outputs(){return {};}});
''')
    write(app / "vibeflow_project.jsonc",{"project_target":target,"architecture":{"documents":[{
        "workflow":"configs/planned.jsonc","document":"ARCHITECTURE.jsonc"}]}})
    calls=[call("future",status="planned",node_type="vibeflow.type.workflow",workflow_operations=[{"operation":"wait"}]),
        call("first","draft.body"),call("second","draft.body"),
        call("empty","draft.empty"),call("loop","fixture.loop",
            link={"kind":"nodeset","ref":"draft.body"}),
        call("override","draft.blocking",status="planned",planned_behavior="transparent")]
    definitions=[definition("draft.body","transparent",[call("child",status="planned")]),
        definition("draft.empty","blocking"),definition("draft.blocking","blocking",[call("work")])]
    imports=[]
    for index,data in enumerate(definitions):
        path=f"nodeset_types/draft{index}.jsonc";write(app / "configs" / path,data);imports.append({"path":path})
    config=write(app / "configs/planned.jsonc",{"rulesets":[],"nodeset_imports":imports,"pipeline":{
        "nodes":calls,"edges":[route(a["id"], b["id"]) for a,b in zip(calls,calls[1:])]}})
    cli(work,"review","--workspace",work / "vibeflow_config.jsonc","--config",config)
    ids=[record["id"] for record in records(work)]
    result=command("node",ROOT / "tests/e2e/browser/planned.cjs",browser_runtime / "package.json",
        work / "vibeflow-preview.html",*ids,cwd=tmp_path)
    assert json.loads(result.stdout)["page_errors"]==[]


def test_real_workflow_navigation_preserves_each_reading_position(tmp_path,browser_runtime):
    output=prepare(ROOT / "sandbox/python/workflow_cooperation_math",tmp_path,"python")
    write(tmp_path / "project/vibeflow_project.jsonc", {"project_target": "python",
        "preview": {"workflow_links": [{"from_workflow": "configs/./a.jsonc", "to_root": "cooperation",
            "to_workflow": "configs/c.jsonc", "kind": "reference", "label": "公式参考"}]}})
    ids={}
    for name in ("b","a","b","c"):
        label="old_b" if name=="b" and "old_b" not in ids else name
        cli(tmp_path,"build","--workspace",tmp_path / "vibeflow_config.jsonc","--config",
            tmp_path / f"project/configs/{name}.jsonc","--out-dir",output / label)
        candidates=[record for record in records(tmp_path) if record["workflow"]["path"]==f"configs/{name}.jsonc"]
        ids[label]=max(candidates,key=lambda record:record["created_at"])["id"]
    assert len(set(ids.values()))==4,ids
    catalog = tmp_path / "vibeflow-preview/snapshots" / ids["a"]
    document = json.loads("\n".join(line for line in (catalog / "architecture.jsonc").read_text(encoding="utf-8").splitlines()
                                    if not line.startswith("//")))
    snapshot = json.loads((catalog / "snapshot.js").read_text(encoding="utf-8").removeprefix("VibeFlowPreview.snapshot(").removesuffix(");\n"))
    declared, = document["workspace_relations"]
    assert declared["from_workflow"] == "configs/a.jsonc" and declared["presentation"]["label"] == "公式参考"
    call, = [link for link in document["workflow_relations"] if link["kind"] == "call"]
    assert call["from_call_path"] == "call" and call["to_workflow"] == "configs/b.jsonc"
    assert call["edge_type"] == declared["edge_type"] == "vibeflow.edge.workflow_relation"
    assert snapshot["links"].count(declared) == 1 and call in snapshot["links"]
    assert any(link["from_workflow"] == "configs/b.jsonc" and link["to_workflow"] == "configs/c.jsonc"
               and link["kind"] == "invoke_sync" for link in snapshot["links"])
    cli(tmp_path, "preview", "--workspace", tmp_path / "vibeflow_config.jsonc")
    result=command("node",ROOT / "tests/e2e/browser/workflow-reading.cjs",browser_runtime / "package.json",
        tmp_path / "vibeflow-preview.html",json.dumps(ids),cwd=tmp_path)
    assert json.loads(result.stdout)["history"] is True


def test_review_preview_user_controls(tmp_path, browser_runtime):
    source = example(tmp_path / "source", "python/minimal")
    write(source / "project/vibeflow_project.jsonc", {"project_target":"python", "architecture":{
        "documents":[{"workflow":"configs/config_with_imports.jsonc", "document":"ARCHITECTURE.jsonc"}]}})
    cli(source, "review", "--workspace", source / "vibeflow_config.jsonc", "--config",
        source / "project/configs/config_with_imports.jsonc")
    document = (source / "project/ARCHITECTURE.jsonc").read_text(encoding="utf-8")
    architecture = json.loads("\n".join(line for line in document.splitlines() if not line.startswith("//")))
    assert "workflow-details" in architecture["details_command"]
    assert "rule_plans" not in architecture["implementation_graph"]
    catalog = source / "vibeflow-preview"
    published, = records(source)
    archived = {**published, "version": 8, "id": "archived-preview"}
    archive = write(catalog / "snapshots" / archived["id"] / "record.json", archived)
    with (catalog / "index.js").open("a", encoding="utf-8") as stream:
        stream.write(f"VibeFlowPreview.record({json.dumps(archived)});\n")
    result = command("node", ROOT / "tests/e2e/browser/preview.cjs", browser_runtime / "package.json",
        source / "vibeflow-preview.html", published["id"], archived["id"], cwd=tmp_path)
    assert json.loads(result.stdout)["errors"] == []
    indexed = json.loads(cli(source, "preview", "--preview-root", source, "--reindex").stdout)
    assert (indexed["records"], indexed["obsolete"], indexed["errors"]) == (1, 1, [])
    assert archive.is_file()



def test_sdk_presentation_reaches_real_workflow_and_resource_cards(tmp_path,browser_runtime):
    source=example(tmp_path / "source","python/presentation")
    cli(source,"review","--workspace",source / "vibeflow_config.jsonc","--config",source / "project/workflow.jsonc")
    result=command("node",ROOT / "tests/e2e/browser/presentation.cjs",browser_runtime / "package.json",
        source / "vibeflow-preview.html",cwd=tmp_path)
    assert json.loads(result.stdout)=={"nodes":True,"resources":True,"independentCalls":True,"errors":[]}
