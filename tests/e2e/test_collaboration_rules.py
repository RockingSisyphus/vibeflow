"""Static coordination through real SDK, CLI, target compiler and project export."""
from pathlib import Path
import json
import pytest

from .host_projects import javascript_project, python_input_project
from .support import cli, write, route


def sample(root, language, body, *, extras=None, params=None, local=None):
    node = {"id":"demo.check", "node_type":"vibeflow.type.host_io", "contract":{}, **(extras or {})}
    if language == "python":
        definition = f"""from vibeflow.targets.python.sdk import node
@node(id="demo.end", node_type="vibeflow.type.terminal", contract={{}})
class End:
    def run_pure(self, inputs, params):
        return {{}}

@node(**{node!r})
class Work:
    def run_pure(self, inputs, params, context):
        {body}
        return {{}}
"""
        workspace, config = python_input_project(root, definition,
            'from vibeflow.targets.python.sdk import Plugin\nplugin=Plugin(id="demo",resources=[])')
    else:
        definition = f"""import {{defineNode}} from "@vibeflow/plugin";
export const end = defineNode({{id:"demo.end",node_type:"vibeflow.type.terminal",contract:{{}},run(){{return {{}};}}}});
export const work = defineNode({{...{json.dumps(node)},run(inputs:any,params:any,ctx:any){{
  {body}
  return {{}};
}}}});
"""
        workspace, config = javascript_project(root, definition,
            'import {definePlugin} from "@vibeflow/plugin";export const plugin=definePlugin({id:"demo",resources:[]});')
    data = json.loads(config.read_text(encoding="utf-8"))
    data.pop("rulesets")
    nodes = [{"id":name,"definition_id":kind,"display_name":name,"description":name}
             for name,kind in (("start","demo.end"),("action","demo.check"),("end","demo.end"))]
    if local is not None:
        nodes[1]["rulesets"] = local
    if params:
        nodes[1]["config"] = params
    data["pipeline"] = {"nodes":nodes,"edges":[route("start","action"),route("action","end")]}
    return workspace, write(config, data)


def check(work, config, language, command="validate", success=True):
    args = ["--workspace", work / "vibeflow_config.jsonc"]
    if command != "quality-check":
        args += ["--config",config]
    if command == "build":
        args += ["--out-dir",work.parent / "output"]
        if language == "javascript":
            args += ["--target","browser","--profile","single-esm"]
    else:
        args.append("--json")
    result = cli(work, command, *args, success=success)
    if not success:
        assert result.returncode == 1, result.stdout
    return json.loads(result.stdout)


@pytest.mark.parametrize("language", ["javascript","python"])
def test_operation_check_survives_local_override(tmp_path,language,toolchain):
    work = tmp_path / "study"
    body = ('const {workflow: wf} = ctx; const {invoke_sync: execute} = wf; execute({workflow:{path:"other.jsonc"}});'
            if language == "javascript" else 'wf = context.workflow; execute = wf.invoke_sync; execute({"workflow":{"path":"other.jsonc"}})')
    _, config = sample(work / "app",language,body,local=[])
    for command in ("validate","quality-check","build"):
        report = check(work,config,language,command,False)
        assert "WORKFLOW.OPERATION.UNDECLARED" in json.dumps(report), report
    write(config,{**json.loads(config.read_text(encoding="utf-8")), "rulesets":[]})
    check(work,config,language)


@pytest.mark.parametrize("language", ["javascript","python"])
def test_actual_call_binding_and_identity(tmp_path,language,toolchain):
    work = tmp_path / "study"
    body = ('const service = {call(){}}; service.call(); ctx.workflow.self(); ctx.workflow.invoke_sync({workflow:{path:"other.jsonc"}});'
            if language == "javascript" else 'context.workflow.self(); context.workflow.invoke_sync({"workflow":{"path":"other.jsonc"}})')
    declaration = {"node_type":"vibeflow.type.workflow", "workflow_operations":[{"operation":"invoke_sync"}],
                   "contract":{"params_schema":{"workflow":{"type":"object","required":True}}}}
    _, config = sample(work / "app", language, body, extras=declaration, params={"workflow":{"path":"workflow.jsonc"}})
    report = check(work,config,language,success=False)
    assert "WORKFLOW.OPERATION.TARGET_MISMATCH" in json.dumps(report), report
    data = json.loads(config.read_text(encoding="utf-8"))
    target = data["pipeline"]["nodes"][1]["config"]["workflow"]
    target.update(path="other.jsonc", entry="second")
    write(config,data)
    report = check(work,config,language,success=False)
    assert "WORKFLOW.OPERATION.TARGET_MISMATCH" in json.dumps(report)
    del target["entry"]
    write(config,data)
    check(work,config,language)


@pytest.mark.parametrize("language", ["javascript","python"])
def test_host_launches_and_coverage(tmp_path,language,toolchain):
    work = tmp_path / "study"
    workspace, config = sample(work / "app",language,"")
    ext = "ts" if language == "javascript" else "py"
    host = "src/main." + ext
    target = {"path":"workflow.jsonc","root":"app"}
    item = {"path":host,"symbol":"handle","trigger":"http","workflow":target}
    artifact = "generated/product.js" if language == "javascript" else "generated/product"
    data = json.loads(workspace.read_text(encoding="utf-8"))
    data["workflow_hosts"] = {"sources":[{"path":"src","root":"app"}],
        "entries":[item], "artifacts":[{"path":artifact,"workflow":target}]}
    write(workspace,data)
    write(work / "project_rules.jsonc",{"rule_params":{"vibeflow.project.layout":{"directories":[
        {"path":"src","purpose":"Application host"}]}}})
    if language == "javascript":
        write(work / "src/helper.ts",'''import {runWorkflow as start} from "../generated/product.js";
export function launch(){ return start({}); }
''')
        body = '''import {launch as delegate} from "./helper.js";
function runWorkflow() { return 1; }
export function handle(){ runWorkflow(); return delegate(); }
'''
        extra = 'export function hidden(){ return delegate(); }'
    else:
        write(work / "src/helper.py",'''from vibeflow.tooling.application.python import load_bundle as load
def launch():
    bundle = load("generated/product")
    return bundle.run({})
''')
        body = '''from helper import launch as delegate
def runWorkflow(): return 1
def handle():
    runWorkflow()
    return delegate()
'''
        extra = 'def hidden(): return delegate()'
    write(work / host,body)
    result = check(work,config,language,"quality-check")
    assert "PROJECT.LAUNCH." not in json.dumps(result)
    assert "vibeflow.source_coverage.v1" in json.dumps(result)
    architecture = (work / "PROJECT_ARCHITECTURE.jsonc").read_text(encoding="utf-8")
    assert '"external_workflow_entries"' in architecture and '"handle"' in architecture
    write(work / host, body + extra)
    result = check(work,config,language,"quality-check",False)
    assert [i["code"] for i in result["errors"]] == ["PROJECT.LAUNCH.UNREGISTERED"], result
    assert result["errors"][0]["details"]["start"]["caller"] == "hidden"
    write(work / "project_rules.jsonc",{"rulesets":[]})
    result = check(work,config,language,"quality-check")
    assert "PROJECT.LAUNCH." not in json.dumps(result)
    assert '"handle"' in (work / "PROJECT_ARCHITECTURE.jsonc").read_text(encoding="utf-8")


@pytest.mark.parametrize("language", ["javascript","python"])
def test_host_callback_to_second_run_warns_even_at_registered_site(tmp_path,language,toolchain):
    work = tmp_path / "study"
    workspace, config = sample(work / "app", language, "")
    target = {"path":"workflow.jsonc","root":"app"}
    if language == "javascript":
        host, artifact = "src/serve.ts", "generated/product.js"
        source = '''import * as app from "../generated/product.js";
function restart(){ return app.runWorkflow({}); }
function handle(){ return app.runWorkflow({task:{stage:restart}}); }
'''
    else:
        host, artifact = "src/serve.py", "generated/product"
        source = '''from vibeflow.tooling.application.python import load_bundle
bundle = load_bundle("generated/product")
def restart(): return bundle.run({})
def handle(): return bundle.run({"task":{"stage":restart}})
'''
    write(work / host,source)
    write(work / "project_rules.jsonc",{"rule_params":{"vibeflow.project.layout":{"directories":[
        {"path":"src","purpose":"HTTP adapter"}]}}})
    write(workspace,{**json.loads(workspace.read_text(encoding="utf-8")), "workflow_hosts":{
        "sources":[{"path":"src","root":"app"}],"artifacts":[{"path":artifact,"workflow":target}],
        "entries":[{"path":host,"symbol":symbol,"trigger":"http","workflow":target}
                   for symbol in ("handle","restart")]}})
    result = check(work,config,language,"quality-check")
    assert [f["code"] for f in result["warnings"]] == ["PROJECT.LAUNCH.CALLBACK"], result
    assert result["warnings"][0]["details"]["callbacks"][0]["key"] == "task.stage"


@pytest.mark.parametrize("language", ["javascript","python"])
def test_direct_launch_and_local_rule_selection(tmp_path,language,toolchain):
    work = tmp_path / "study"
    body = 'execute({});' if language == "javascript" else 'load("product").run({})'
    _, config = sample(work / "app",language,body,local=[{"rule_id":"vibeflow.direct_workflow_launch"}])
    # The boundary nodes share this file. Isolate the runner rule from import-side-effect policy.
    data = json.loads(config.read_text(encoding="utf-8"))
    for index in (0, 2):
        data["pipeline"]["nodes"][index]["rulesets"] = []
    write(config, data)
    if language == "javascript":
        file = work / "app/nodes/steps.ts"
        write(work / "app/generated/product.ts",'''export const workflowDescriptor = {workflow:{root:"app",path:"workflow.jsonc"}};
export function runWorkflow(inputs:any){return inputs;}''')
        write(file,'import {runWorkflow as execute} from "../generated/product.js";\n'+file.read_text(encoding="utf-8"))
    else:
        file = work / "app/nodes/steps.py"
        write(file,'from vibeflow.tooling.application.python import load_bundle as load\n'+file.read_text(encoding="utf-8"))
    result = check(work,config,language,success=False)
    assert "WORKFLOW.LAUNCH.DIRECT" in json.dumps(result), result
    data = json.loads(config.read_text(encoding="utf-8"))
    data["pipeline"]["nodes"][1]["rulesets"] = []
    write(config,data)
    check(work,config,language)


@pytest.mark.parametrize("language", ["javascript","python"])
def test_context_shadow_and_forwarded_input(tmp_path,language,toolchain):
    work = tmp_path / "study"
    body = ('const other={workflow:{send() {}}}; other.workflow.send(); ctx.workflow.self();'
            if language == "javascript" else 'context.workflow.self()')
    _, config = sample(work / "app",language,body,local=[{"rule_id":"vibeflow.callback_delegation"}])
    check(work,config,language)
    if language == "javascript":
        file = work / "app/nodes/steps.ts"
        write(file,file.read_text(encoding="utf-8").replace(body,'const task = inputs.task; return task.stage();'))
    else:
        file = work / "app/nodes/steps.py"
        write(file,file.read_text(encoding="utf-8").replace(body,'task = inputs["task"]; return task.stage()'))
    report = check(work,config,language)
    assert "WORKFLOW.CALLBACK.REVIEW" in json.dumps(report), report


@pytest.mark.parametrize("language", ["javascript", "python"])
def test_library_direct_launch(tmp_path, language, toolchain):
    from .support import example
    work = example(tmp_path / "study", language + "/multifile_resources", toolchain if language == "javascript" else None)
    folder = work / "project/base_lib"
    if language == "javascript":
        file = folder / "math.ts"
        write(folder / "product.ts", """export const workflowDescriptor = null;
export async function runWorkflowAsync(inputs:any){return inputs;}""")
        source = 'import * as product from "./product.ts";\n' + file.read_text(encoding="utf-8")
        source = source.replace('["math_support.ts"]', '["math_support.ts","product.ts"]')
        write(file, source.replace("return add(", "product.runWorkflowAsync({});return add("))
    else:
        file = folder / "math_resource.py"
        source = "from vibeflow.tooling.application.python import load_bundle\n" + file.read_text(encoding="utf-8")
        write(file, source.replace("return add(", 'load_bundle("product").run({})\n    return add('))
    report = check(work, work / "project/configs/workflow.jsonc", language, success=False)
    assert "WORKFLOW.LAUNCH.DIRECT" in json.dumps(report), report


@pytest.mark.parametrize("language", ["javascript", "python"])
def test_host_entries_and_opt_in_quality(tmp_path, language, toolchain):
    work = tmp_path / "study"
    workspace, config = sample(work / "app", language, "")
    data = json.loads(config.read_text(encoding="utf-8"))
    pipeline = data["pipeline"]
    pipeline.update(entries={"gui":{"start":"start"}, "cli":{"start":"cli_start"}}, default_entry="gui")
    pipeline["nodes"].append({**pipeline["nodes"][0], "id":"cli_start"})
    pipeline["edges"].append(route("cli_start","action"))
    write(config, data)
    if language == "javascript":
        host, artifact = "../host/main.ts", "products/app.js"
        text = '''import {runWorkflowAsync as start} from "../study/products/app.js";
export const click = () => start({}, {entry:"cli"});
function nested(x:any){ if(x){if(x){if(x){return x;}}} }
'''
    else:
        host, artifact = "../host/main.py", "products/app"
        text = '''from vibeflow.tooling.application.python import load_bundle as load
from pathlib import Path
def click(): return load(Path("products/app")).run({}, entry="cli")
def nested(x):
    if x:
        if x:
            if x:
                return x
'''
    write(work / host, text)
    write(work / "../host/tests/ignore.py", "invalid code !")
    target = {"root":"app", "path":"workflow.jsonc"}
    declaration = {"path":host, "symbol":"click", "trigger":"browser", "workflow":dict(target,entry="gui")}
    settings = {**json.loads(workspace.read_text(encoding="utf-8")), "workflow_hosts":{
        "sources":[{"root":"app", "path":"../host"}], "entries":[declaration],
        "artifacts":[{"path":artifact, "workflow":target}]}}
    write(workspace,settings)
    write(work / "project_rules.jsonc", {})
    report = check(work,config,language,"quality-check",False)
    assert [item["code"] for item in report["errors"]] == ["PROJECT.LAUNCH.UNREGISTERED"]
    assert report["errors"][0]["details"]["entry"] == "cli"
    assert not report["warnings"]
    declaration["workflow"]["entry"] = "cli"
    write(workspace, settings)
    write(work / "project_rules.jsonc", {"rulesets":["vibeflow.project.default",
        {"rule_id":"vibeflow.project.host_files", "params":{"max_function_nesting":1}}]})
    report = check(work,config,language,"quality-check")
    assert [item["code"] for item in report["warnings"]] == ["QUALITY.FUNCTION.TOO_DEEP_NESTING"]
    assert "ignore.py" in json.dumps(report)


@pytest.mark.parametrize("language", ["javascript", "python"])
def test_automatic_product_and_uncertain_entry(tmp_path, language, toolchain):
    work = tmp_path / "study"
    workspace, config = sample(work / "app", language, "")
    out = work / "generated"
    args = ["build","--workspace",workspace,"--config",config,"--out-dir",out]
    if language == "javascript":
        args.extend(["--target","browser","--profile","single-esm"])
    result = json.loads(cli(work,*args).stdout)
    if language == "javascript":
        source = f'import {{runWorkflow as start}} from "../generated/{Path(result["entry"]).name}";\n'
        source += 'function onTick(entry:string){ return start({}, {entry}); }'
        host = "src/tasks.ts"
    else:
        source = '''from vibeflow.tooling.application.python import load_bundle
def onTick(entry): return load_bundle("generated").run({}, entry=entry)'''
        host = "src/tasks.py"
    write(work / host, source)
    write(workspace, {**json.loads(workspace.read_text(encoding="utf-8")),
                      "workflow_hosts":{"sources":[{"path":"src","root":"app"}]}})
    write(work / "project_rules.jsonc", {"rule_params":{"vibeflow.project.layout":{"directories":[
        {"path":"src","purpose":"Timers"}, {"path":"generated","purpose":"AOT bundles"}]}}})
    report = check(work,config,language,"quality-check")
    assert [f["code"] for f in report["warnings"]] == ["PROJECT.LAUNCH.UNRESOLVED"]
    assert report["warnings"][0]["details"]["target"] == {"root":"app","path":"workflow.jsonc"}
    assert report["warnings"][0]["details"]["dynamic_entry"] is True


@pytest.mark.parametrize("language", ["javascript", "python"])
@pytest.mark.parametrize("operation", ["call", "wait", "send", "receive", "kill"])
def test_wrong_operation_on_declared_node(tmp_path, language, toolchain, operation):
    work = tmp_path / "study"
    receiver = "ctx" if language == "javascript" else "context"
    body = f"{receiver}.workflow.{operation}({{}})"
    _, config = sample(work / "app",language,body,extras={"node_type":"vibeflow.type.workflow",
        "workflow_operations":[{"operation":"wait" if operation == "receive" else "receive"}]})
    report = check(work,config,language,success=False)
    assert "WORKFLOW.OPERATION.UNDECLARED" in json.dumps(report)


@pytest.mark.parametrize("language", ["javascript", "python"])
def test_custom_rule_receives_projected_calls_across_phases(tmp_path, language, toolchain):
    work = tmp_path / "study"
    js=language=='javascript'
    body='ctx.workflow.self();' if js else 'context.workflow.self()'
    _,config=sample(work/"app",language,body, local=["vibeflow.python_io",{"rule_id":"demo.probe"}])
    pkg=work/"app/plugins/demo"
    if js:
        write(pkg/"plugin.ts",'''import {definePlugin,defineRule} from "@vibeflow/plugin";
const probe=defineRule({id:"demo.probe",scope:"source",source:{kind:"file",ref:"rules/probe.ts",export:"check"}});
export const plugin=definePlugin({id:"demo",resources:[probe]});''')
        write(pkg/"rules/probe.ts",'''export function check(context,inputs,params){
if(!context.facts.call_sites.some(site=>site.origin==="context"&&site.chain.join(".")==="workflow.self"))
throw new Error("missing call_sites from "+context.phase);
return {};
}''')
    else:
        write(pkg/"plugin.py",'''from vibeflow.targets.python.sdk import Plugin,rule
probe=rule(id="demo.probe",scope="source",source={"kind":"file","ref":"rules/probe.py","export":"check"})
plugin=Plugin(id="demo",resources=[probe])''')
        write(pkg/"rules/probe.py",'''def check(context,inputs,params):
    if not any(site["origin"] == "context" and tuple(site["chain"]) == ("workflow","self") for site in context.facts["call_sites"]):
        raise ValueError("missing call_sites from "+context.phase)
    return {}
''')
    for command in ("validate", "build"):
        check(work, config, language, command)


@pytest.mark.parametrize("language", ["javascript", "python"])
def test_global_state_warning_is_an_optional_graph_rule(tmp_path, language, toolchain):
    work = tmp_path / "study"
    _, config = sample(work / "app", language, "", local=[],
                       extras={"node_type":"vibeflow.type.global_state"})
    code = "GRAPH.EXECUTION_LOCK.GLOBAL_STATE_UNCOORDINATED"
    assert code in json.dumps(check(work, config, language))
    data = json.loads(config.read_text(encoding="utf-8"))
    write(config, {**data, "rulesets":[]})
    assert code not in json.dumps(check(work, config, language))
    write(config, {**data, "rulesets":[{"rule_id":"vibeflow.workflow.global_state_lock"}]})
    assert code in json.dumps(check(work, config, language))


@pytest.mark.parametrize("language", ["javascript", "python"])
def test_ordinary_async_node_call_before_runtime(tmp_path, language, toolchain):
    work = tmp_path / "study"
    js = language == "javascript"
    body = ('await ctx.workflow.call({workflow:{root:"app",path:"other.jsonc"},launch:{kind:"in_process"}});'
            if js else 'await context.workflow.call({"workflow":{"root":"app","path":"other.jsonc"},"launch":{"kind":"in_process"}})')
    _, config = sample(work / "app", language, body)
    data = json.loads(config.read_text(encoding="utf-8"))
    data["pipeline"]["entry_mode"] = "async"
    write(config, data)
    file = work / ("app/nodes/steps.ts" if js else "app/nodes/steps.py")
    source = file.read_text(encoding="utf-8")
    write(file, source.replace("run(inputs:any", 'completion:"suspend",async run(inputs:any') if js else
          source.replace("def run_pure(self, inputs, params, context)", "async def run_pure(self, inputs, params, context)"))
    for command in ("validate", "quality-check", "build"):
        report = check(work, config, language, command, success=False)
        assert "WORKFLOW.OPERATION.UNDECLARED" in json.dumps(report)


@pytest.mark.parametrize("binding", ["run", "run: inspectRequest"])
def test_javascript_standalone_run_binding(tmp_path, toolchain, binding):
    work = tmp_path / "study"
    _, config = sample(work / "app", "javascript", "", local=[])
    file = work / "app/nodes/steps.ts"
    source = file.read_text(encoding="utf-8")
    declaration, _ = source.split(",run(inputs:any", 1)
    function = binding.split()[-1]
    implementation = f"""function {function}(inputs:any, params:any, ctx:any) {{
  ctx.workflow.send({{}});
  return {{}};
}}
"""
    write(file, implementation + declaration + "," + binding + "});\n")
    report = check(work, config, "javascript", success=False)
    finding = next(item for item in report["diagnostics"] if item["code"] == "WORKFLOW.OPERATION.UNDECLARED")
    assert finding["source_location"]["line"] == 2
    assert finding["details"]["definition_id"] == "demo.check"
    assert finding["details"]["operation"] == "send"
