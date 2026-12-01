"""Selected Plugins can name flow behaviors that survive deployment."""

import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from .host_projects import javascript_project, python_input_project
from .support import ROOT, cli, command, findings, route, write


PYTHON_PLUGIN = """from vibeflow.core.compiler import GraphCompileError
from vibeflow.targets.python.sdk import FlowCompiler, FlowTopology, Plugin, data_schema, flow_kind, node_type

def boundaries(context):
    ids = {node.id for node in context.nodes}
    return FlowTopology(
        entries=frozenset(ids & {"start"}),
        exits=frozenset(ids & {"end"}),
    )

def routes(context):
    sources = frozenset(node.id for node in context.nodes)
    for edge in context.schedule_edges:
        if edge.source in sources and edge.when != "choice == true":
            raise GraphCompileError("route must select choice", "DEMO.FLOW.ROUTE_REQUIRED")
    return FlowTopology()

boundary_kind = flow_kind(id="demo.boundary", compiler=FlowCompiler(analyze_graph=boundaries))
route_kind = flow_kind(id="demo.route", compiler=FlowCompiler(analyze_graph=routes))
boundary_type = node_type(id="demo.boundary_type", flow_kind="demo.boundary")
route_type = node_type(id="demo.route_type", flow_kind="demo.route")
flag = data_schema(type_key="flag", schema={"type": "boolean"})
plugin = Plugin(id="demo.flow_kinds", resources=[boundary_kind, route_kind, boundary_type, route_type, flag])
"""

PYTHON_NODES = """from vibeflow.targets.python.sdk import node

@node(id="demo.boundary_node", node_type="demo.boundary_type", rulesets=[], contract={})
class Boundary:
    def run_pure(self, inputs, params):
        return {}

@node(id="demo.route_node", node_type="demo.route_type", rulesets=[],
    contract={"provides": [{"key": "choice", "type": "flag", "display_name": "Choice"}],
              "output_semantics": {"choice": ["Whether this route was selected"]}})
class Choose:
    def run_pure(self, inputs, params):
        return {"choice": True}
"""

JAVASCRIPT_PLUGIN = """import {defineFlowKind, definePlugin} from "@vibeflow/plugin";

export const plugin = definePlugin({id: "demo.js", resources: [defineFlowKind({id: "demo.marker"})]});
"""

JAVASCRIPT_NODES = """import {defineNode} from "@vibeflow/plugin";

export const boundary = defineNode({id: "demo.boundary_node", node_type: "demo.boundary_type",
    rulesets: [], contract: {}, run() { return {}; }});
export const choose = defineNode({id: "demo.route_node", node_type: "demo.route_type", rulesets: [],
    contract: {provides: [{key: "choice", type: "flag", display_name: "Choice"}],
               output_semantics: {choice: ["Whether this route was selected"]}},
    run() { return {choice: true}; }});
"""


def _configure_routes(data):
    data["rulesets"] = ["vibeflow.workflow"]
    calls = {"start": "demo.boundary_node", "choose": "demo.route_node", "end": "demo.boundary_node"}
    data["pipeline"] = {
        "entries": {"main": {"start": "start"}},
        "nodes": [{"id": name, "definition_id": definition, "display_name": name,
                   "description": f"Run {name}"} for name, definition in calls.items()],
        "edges": [route("start", "choose"), route("choose", "end")],
        "outputs": [{"type": "flag", "as": "result", "cardinality": "exactly_one", "display_name": "Result"}],
    }


def _architecture(project, args, path):
    cli(project, "export-architecture", *args, "--output", path)
    return json.loads("\n".join(line for line in path.read_text().splitlines() if not line.startswith("//")))


def _build_and_run(project, args, tmp_path, language, *, remove_source=False, entry_mode="sync"):
    bundle = tmp_path / "bundle"
    options = ("--target", "node", "--profile", "single-esm") if language == "javascript" else ()
    result = cli(project, "build", *args, "--out-dir", bundle, *options)
    if remove_source:
        shutil.rmtree(project)
    request = write(tmp_path / "request.json", {"initial": {}, "mode": entry_mode})
    if language == "python":
        run = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                      "bundle", bundle, request, tmp_path / "runs", cwd=tmp_path, env={"PYTHONPATH": None})
        output_key = "outputs"
    else:
        entry = json.loads(result.stdout)["entry"]
        run = command("node", ROOT / "tests/e2e/applications/javascript_run.mjs", entry, request, cwd=tmp_path)
        output_key = "output"
    payload = json.loads(next(line[7:] for line in run.stdout.splitlines() if line.startswith("RESULT ")))
    return payload[output_key]


def _with_execution(source, execution):
    return source.replace(
        "import FlowCompiler, FlowTopology",
        "import FlowCompiler, FlowExecution, FlowTopology",
    ).replace("route_kind =", execution + "\n\nroute_kind =").replace(
        "FlowCompiler(analyze_graph=routes)", "FlowCompiler(analyze_graph=routes, plan_execution=execution)",
    )


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_flow_execution_errors_apply_without_workflow_rules(tmp_path, toolchain, language):
    project = tmp_path / "project"
    plugin = _with_execution(PYTHON_PLUGIN, '''from vibeflow.core.findings import HealthFinding

def execution(context):
    return FlowExecution(findings=(HealthFinding(
        code="DEMO.FLOW.REFUSED", severity="error", message="FlowKind refuses execution",
        object_type="node", object_id=".".join(context.path), failure_layer="topology",
    ),))
''')
    if language == "python":
        workspace, config = python_input_project(project, PYTHON_NODES, plugin)
    else:
        workspace, config = javascript_project(project, JAVASCRIPT_NODES, JAVASCRIPT_PLUGIN)
        write(project / "plugins/demo/plugin.py", plugin)
    data = json.loads(config.read_text())
    if language == "javascript":
        data["plugins"].append({"source": {"kind": "file", "ref": "plugins/demo/plugin.py"}})
    _configure_routes(data)
    data["rulesets"] = []
    data["pipeline"]["edges"][1]["when"] = "choice == true"
    write(config, data)
    args = ("--workspace", workspace, "--config", config)
    target = ("--target", "node", "--profile", "single-esm") if language == "javascript" else ()
    bundle = tmp_path / "bundle"
    for action, options in (("validate", ("--json",)), ("build", ("--out-dir", bundle, *target))):
        rejected = cli(tmp_path, action, *args, *options, success=False)
        assert rejected.returncode == 1 and "DEMO.FLOW.REFUSED" in rejected.stdout
    assert not bundle.exists()
    if language == "python":
        driver = write(tmp_path / "compile.py", '''
from pathlib import Path
import sys
from vibeflow.block_compiler import compile_workflow
from vibeflow.core.compiler import GraphCompileError
from vibeflow.targets.python.project.compiler import GraphCompiler
from vibeflow.tooling.application.python.workspace_service import load_workspace_graph_for_export
from vibeflow.tooling.project.workspace_loader import load_workspace_config

workspace = load_workspace_config(Path(sys.argv[1]))
graph, _, registry, _, error = load_workspace_graph_for_export(Path(sys.argv[2]), workspace=workspace)
if error:
    raise RuntimeError(error.to_dict())
try:
    compile_workflow(GraphCompiler().compile_with_findings(graph, registry=registry))
except GraphCompileError as error:
    print(error.rule_id)
''')
        result = command(sys.executable, "-B", driver, workspace, config, cwd=tmp_path)
        assert result.stdout.strip() == "DEMO.FLOW.REFUSED"


def test_unselected_entry_does_not_run_a_flow_execution_guard(tmp_path):
    project = tmp_path / "project"
    plugin = _with_execution(PYTHON_PLUGIN, '''def execution(context):
    if context.lock_key != "demo.required":
        raise GraphCompileError("requires a lock", "DEMO.FLOW.LOCK_REQUIRED")
    return FlowExecution()
''')
    workspace, config = python_input_project(project, PYTHON_NODES, plugin)
    write(project / "nodes/terminal.py", '''from vibeflow.targets.python.sdk import node

@node(id="demo.local_terminal", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Terminal:
    def run_pure(self, inputs, params):
        return {}
''')
    data = json.loads(config.read_text())
    _configure_routes(data)
    graph = data["pipeline"]
    graph["edges"][1]["when"] = "choice == true"
    graph["nodes"].append({
        "id": "local", "definition_id": "demo.local_terminal", "display_name": "Local", "description": "Run locally",
    })
    graph["edges"].append(route("local", "end", transfer=False))
    graph["entries"]["local"] = {"start": "local", "inputs": [], "outputs": []}
    graph["default_entry"] = "local"
    args = ("--workspace", workspace, "--config", config)
    write(project / "vibeflow_project.jsonc", {
        "project_target": "python",
        "architecture": {"documents": [{"workflow": "workflow.jsonc", "document": "ARCHITECTURE.jsonc"}]},
    })
    graph["execution_lock"] = {"key": "demo.required"}
    write(config, data)
    _architecture(project, args, project / "ARCHITECTURE.jsonc")
    del graph["execution_lock"]
    write(config, data)
    bundle = tmp_path / "bundle"
    runs = tmp_path / "runs"
    refused = (
        ("validate", "--json"),
        ("build", "--out-dir", bundle),
        ("run", "--entry", "main", "--run-root", runs, "--run-id", "main"),
    )
    for action, *options in refused:
        outcome = cli(tmp_path, action, *args, *options, success=False)
        assert outcome.returncode == 1 and "DEMO.FLOW.LOCK_REQUIRED" in outcome.stdout
    assert not bundle.exists()
    cli(tmp_path, "run", *args, "--run-root", runs, "--run-id", "local")
    report = json.loads((runs / "local/health_report.json").read_text())
    assert report["info"]["entry"] == "local" and not report["errors"]


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_plugin_flow_kinds_control_routes_and_named_boundaries(tmp_path, toolchain, language):
    project = tmp_path / "project"
    if language == "python":
        workspace, config = python_input_project(project, PYTHON_NODES, PYTHON_PLUGIN)
    else:
        workspace, config = javascript_project(project, JAVASCRIPT_NODES, JAVASCRIPT_PLUGIN)
    plugin_ref = "plugins/demo/plugin.py"
    plugin = project / plugin_ref
    data = json.loads(config.read_text())
    if language == "javascript":
        write(plugin, PYTHON_PLUGIN)
        data["plugins"].append({"source": {"kind": "file", "ref": plugin_ref}})
    _configure_routes(data)
    write(config, data)
    args = ("--workspace", workspace, "--config", config)
    invalid = cli(project, "validate", *args, "--json", success=False)
    assert invalid.returncode == 1
    expected = "DEMO.FLOW.ROUTE_REQUIRED"
    assert json.loads(invalid.stdout).get("code") == expected or any(
        item["code"] == expected for item in findings(invalid))

    data["pipeline"]["edges"][1]["when"] = "choice == true"
    write(config, data)
    declaration = plugin.read_text()
    reference = 'flow_kind="demo.route"'
    write(plugin, declaration.replace(reference, reference.replace("demo.route", "demo.unknown")))
    unknown = cli(project, "validate", *args, "--json", success=False)
    assert unknown.returncode == 1
    assert "missing FlowKind 'demo.unknown'" in json.loads(unknown.stdout).get("error", "") or any(
        "missing FlowKind 'demo.unknown'" in item["message"] for item in findings(unknown))

    write(plugin, declaration.replace('id="demo.route", compiler', 'id="terminal", compiler'))
    conflict = cli(project, "inspect-resources", *args, "--kind", "flow_kind", "--json", success=False)
    assert conflict.returncode == 1
    conflict_report = json.loads(conflict.stdout)
    assert conflict_report["code"] == "DESCRIPTOR.DUPLICATE"
    assert "duplicate flow_kind id 'terminal'" in conflict_report["error"]
    write(plugin, declaration)

    resources = cli(project, "inspect-resources", *args, "--kind", "flow_kind", "--json")
    kinds = {row["descriptor"]["id"]: row for row in json.loads(resources.stdout)["resources"]}
    assert kinds["demo.boundary"]["origin"]["owner"]["id"] == "demo.flow_kinds"
    assert "decision" not in kinds
    for kind in ("process", "terminal", "workflow", "global_state"):
        origin = kinds[kind]["origin"]
        assert origin["owner"]["id"] == f"vibeflow.flow_kind.{kind}"
        assert Path(origin["path"]).parent.parent.name == language
    if language == "javascript":
        assert kinds["demo.marker"]["origin"]["owner"]["id"] == "demo.js"
    document = _architecture(project, args, tmp_path / "architecture.jsonc")
    edges = {(edge["from"], edge["to"]): edge for edge in document["workflow"]["edges"]}
    assert edges[("choose", "end")]["when"] == "choice == true"
    assert edges[("start", "choose")]["when"] == ""

    assert _build_and_run(project, args, tmp_path, language, remove_source=True) == {"result": True}


def _nodeset_project(project, plugin, language, *, export_result=True):
    if language == "python":
        workspace, config = python_input_project(project, PYTHON_NODES, plugin)
    else:
        workspace, config = javascript_project(project, JAVASCRIPT_NODES, JAVASCRIPT_PLUGIN)
        write(project / "plugins/demo/plugin.py", plugin)
    data = json.loads(config.read_text())
    if language == "javascript":
        data["plugins"].append({"source": {"kind": "file", "ref": "plugins/demo/plugin.py"}})
    _configure_routes(data)
    body = data["pipeline"]
    body["edges"][1]["when"] = "choice == true"
    start, _, end = body["nodes"]
    parent_start = {**start, "definition_id": "demo.outer_terminal"}
    parent_end = {**end, "definition_id": "demo.outer_terminal"}
    if language == "python":
        write(project / "nodes/outer.py", """from vibeflow.targets.python.sdk import node

@node(
    id="demo.outer_terminal", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Outer:
    def run_pure(self, inputs, params):
        return {}
""")
    else:
        write(project / "nodes/outer.ts", """import {defineNode} from "@vibeflow/plugin";
export const outer = defineNode({id: "demo.outer_terminal", node_type: "vibeflow.type.terminal",
    rulesets: [], contract: {}, run() { return {}; }});
""")
    del body["entries"]
    if not export_result:
        body["outputs"] = []
    write(project / "group.jsonc", {
        "type_key": "demo.group", "display_name": "Group", "description": "Run the protected step",
        "rulesets": [], "requires": [], "expand": True,
        "provides": [{"key": "result", "type": "flag", "display_name": "Result"}] if export_result else [],
        "pipeline": body,
    })
    data.update(nodeset_imports=[{"path": "group.jsonc"}], pipeline={
        "nodes": [parent_start, {"id": "group", "definition_id": "demo.group", "display_name": "Group",
                                 "description": "Invoke the protected step"}, parent_end],
        "edges": [route("start", "group"), route("group", "end")],
        "execution_lock": {"key": "demo.inherited"},
        "outputs": body["outputs"],
    })
    return workspace, config, data


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_flow_kind_can_require_a_lock_inherited_by_a_nodeset(tmp_path, toolchain, language):
    project = tmp_path / "project"
    plugin = _with_execution(PYTHON_PLUGIN, """def execution(context):
    if context.lock_key != "demo.inherited":
        raise GraphCompileError("requires the inherited lock", "DEMO.FLOW.LOCK_REQUIRED")
    return FlowExecution()
""")
    workspace, config, data = _nodeset_project(project, plugin, language)
    write(config, data)
    args = ("--workspace", workspace, "--config", config)
    cli(project, "validate", *args, "--json")
    architecture = _architecture(project, args, tmp_path / "architecture.jsonc")
    assert architecture["workflow"]["terminal_nodes"] == ["end"]
    assert _build_and_run(project, args, tmp_path, language) == {"result": True}
    del data["pipeline"]["execution_lock"]
    write(config, data)
    rejected = cli(project, "validate", *args, "--json", success=False)
    assert rejected.returncode == 1 and "DEMO.FLOW.LOCK_REQUIRED" in rejected.stdout


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_shared_nodeset_displays_execution_facts_for_each_call(tmp_path, toolchain, browser_runtime, language):
    project = tmp_path / "project"
    plugin = _with_execution(PYTHON_PLUGIN, """def execution(context):
    features = ("global_state",) if context.lock_key == "demo.scope" else ()
    return FlowExecution(required_features=features)
""")
    workspace, config, data = _nodeset_project(project, plugin, language, export_result=False)
    start, group, end = data["pipeline"]["nodes"]
    locked = {**group, "id": "locked", "execution_lock": {"key": "demo.scope"}}
    unlocked = {**group, "id": "unlocked"}
    data["rulesets"] = []
    data["pipeline"] = {
        "nodes": [start, locked, unlocked, end],
        "edges": [route("start", "locked"), route("locked", "unlocked"), route("unlocked", "end")],
    }
    args = ("--workspace", workspace, "--config", config)
    path = tmp_path / "architecture.jsonc"
    write(config, data)
    before = _architecture(project, args, path)
    data["pipeline"]["nodes"] = [start, unlocked, locked, end]
    write(config, data)
    after = _architecture(project, args, path)
    assert after["nodeset_types"] == before["nodeset_types"]
    body = after["nodeset_types"]["demo.group"]["body"]
    assert body["contains_global_state"] is None
    assert body["summary"]["contains_global_state"] is None
    assert all(row["contains_global_state"] is None for row in body["nodes"])
    for document in (before, after):
        root_calls = {row["id"]: row for row in document["workflow"]["nodes"]}
        assert root_calls["locked"]["contains_global_state"] is True
        assert root_calls["unlocked"]["contains_global_state"] is False
        actual = document["call_execution"]
        assert actual['["locked","choose"]'] == {
            "contains_global_state": True,
            "effective_execution_lock": {"key": "demo.scope", "scope": "block", "inherited": True},
        }
        assert actual['["unlocked","choose"]'] == {
            "contains_global_state": False, "effective_execution_lock": None,
        }
    write(project / "vibeflow_project.jsonc", {
        "project_target": language,
        "architecture": {"documents": [{"workflow": "workflow.jsonc", "document": "ARCHITECTURE.jsonc"}]},
    })
    preview = tmp_path / "preview"
    cli(project, "review", *args, "--preview-root", preview)
    command("node", ROOT / "tests/e2e/browser/call_execution.cjs", browser_runtime / "package.json",
            preview / "vibeflow-preview.html", cwd=tmp_path)


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_dispatch_conditions_drive_review_and_architecture(tmp_path, toolchain, browser_runtime, language):
    project = tmp_path / "project"
    if language == "python":
        nodes = '''from vibeflow.targets.python.sdk import node

@node(id="demo.start", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Start:
    def run_pure(self, inputs, params):
        return {}

@node(id="demo.choose", node_type="vibeflow.type.process", rulesets=[], contract=CONTRACT)
class Choose:
    def run_pure(self, inputs, params):
        return {"choice": True, "alternate": False}

@node(id="demo.side", node_type="vibeflow.type.process", rulesets=[], contract={})
class Side(Start):
    pass

@node(id="demo.end", node_type="vibeflow.type.terminal", rulesets=[], contract=END_CONTRACT)
class End:
    def run_pure(self, inputs, params):
        return {"hint": "done"}
'''
    else:
        nodes = '''import {defineNode} from "@vibeflow/plugin";
export const start = defineNode({id: "demo.start", node_type: "vibeflow.type.terminal",
    rulesets: [], contract: {}, run() { return {}; }});
export const choose = defineNode({id: "demo.choose", node_type: "vibeflow.type.process",
    rulesets: [], contract: CONTRACT, run() { return {choice: true, alternate: false}; }});
export const side = defineNode({id: "demo.side", node_type: "vibeflow.type.process",
    rulesets: [], contract: {}, run() { return {}; }});
export const end = defineNode({id: "demo.end", node_type: "vibeflow.type.terminal",
    rulesets: [], contract: END_CONTRACT, run() { return {hint: "done"}; }});
'''
    contract = {
        "provides": [{"key": key, "type": key, "display_name": key} for key in ("choice", "alternate")],
        "output_semantics": {"choice": ["Choose the main route"], "alternate": ["Choose a second route"]},
        "requires": [{"type": "hint", "cardinality": "optional_one", "display_name": "Hint"}],
        "input_semantics": {"hint": ["An optional status hint"]},
    }
    end_contract = {
        "provides": [{"key": "hint", "type": "hint", "display_name": "Hint"}],
        "output_semantics": {"hint": ["Status after completing the route"]},
    }
    render = repr if language == "python" else json.dumps
    nodes = nodes.replace("END_CONTRACT", render(end_contract)).replace("CONTRACT", render(contract))
    if language == "python":
        plugin = '''from vibeflow.targets.python.sdk import Plugin, data_schema
plugin = Plugin(id="demo.fields", resources=[
    data_schema(type_key="choice", schema={"type": "boolean"}),
    data_schema(type_key="alternate", schema={"type": "boolean"}),
    data_schema(type_key="hint", schema={"type": "string"}),
])
'''
        workspace, config = python_input_project(project, nodes, plugin)
    else:
        plugin = '''import {defineDataSchema, definePlugin} from "@vibeflow/plugin";
export const plugin = definePlugin({id: "demo.fields", resources: [
    defineDataSchema({type_key: "choice", schema: {type: "boolean"}}),
    defineDataSchema({type_key: "alternate", schema: {type: "boolean"}}),
    defineDataSchema({type_key: "hint", schema: {type: "string"}}),
]});
'''
        workspace, config = javascript_project(project, nodes, plugin)
    write(project / "vibeflow_project.jsonc", {
        "project_target": language,
        "architecture": {"documents": [{"workflow": "workflow.jsonc", "document": "ARCHITECTURE.jsonc"}]},
    })
    data = json.loads(config.read_text())
    data["rulesets"] = ["vibeflow.workflow"]
    data["pipeline"] = {
        "nodes": [{"id": name, "definition_id": f"demo.{definition}", "display_name": name,
                   "description": f"Run {name}"} for name, definition in
                  [("start", "start"), ("choose", "choose"), ("side", "side"), ("end", "end")]],
        "edges": [route("start", "choose", transfer=False),
                  route("choose", "side", transfer=False, when="choice == true"),
                  route("choose", "end", transfer=False, when="choice == false"),
                  route("side", "end", transfer=False),
                  route("end", "choose", schedule=False, when='hint == "done"')],
    }
    args = ("--workspace", workspace, "--config", config)
    cases = [
        ("choice == false", "exclusive", None),
        ("", "parallel", "GRAPH.MAINLINE.UNDECLARED_SYNC_FANOUT"),
        ("alternate == true", "possible", "GRAPH.MAINLINE.POSSIBLY_CONCURRENT_FANOUT"),
        (None, None, None),
    ]
    routes = data["pipeline"]["edges"][:]
    previews = []
    for condition, edge_kind, code in cases:
        data["pipeline"]["edges"] = (
            [*routes[:2], {**routes[2], "when": condition}, *routes[3:]]
            if condition is not None else [*routes[:2], *routes[3:]]
        )
        write(config, data)
        workflow = _architecture(project, args, project / "ARCHITECTURE.jsonc")["workflow"]
        reviewed = cli(project, "validate", *args, "--json")
        warnings = json.loads(reviewed.stdout)["warnings"]
        unused_outputs = {row["object_id"] for row in warnings if row["code"] == "GRAPH.DATA.UNCONSUMED_PROVIDER"
                          and row["details"]["node"] == "choose"}
        assert unused_outputs == (set() if condition == "alternate == true" else {"alternate"})
        branch_findings = [row for row in warnings if row["code"].startswith("GRAPH.MAINLINE.")]
        if code is None:
            assert branch_findings == []
        else:
            finding, = branch_findings
            assert finding["code"] == code and finding["severity"] == "warning"
            assert {edge["to"] for edge in finding["details"]["branch_edges"]} == {"side", "end"}
        assert workflow["entry_nodes"] == ["start"] and workflow["terminal_nodes"] == ["end"]
        classified = {(edge["from"], edge["to"]): edge for edge in workflow["edges"]}
        assert classified["choose", "side"]["dispatch"] == edge_kind
        if condition is not None:
            assert classified["choose", "end"]["dispatch"] == edge_kind
        data_edge = classified["end", "choose"]
        assert data_edge["when"] == 'hint == "done"'
        assert data_edge["dispatch"] is None and data_edge["schedule"] is False
        preview = tmp_path / f"preview-{edge_kind or 'single'}"
        cli(project, "review", *args, "--preview-root", preview)
        previews.append(preview / "vibeflow-preview.html")

    base = data["pipeline"]
    other_nodes = [
        {"id": name, "definition_id": "demo.start", "display_name": name, "description": f"Run {name}"}
        for name in ("other_start", "notify")
    ]
    data["pipeline"] = {
        **base,
        "entries": {"main": {"start": "start"}, "other": {"start": "other_start"}},
        "nodes": [*base["nodes"], *other_nodes],
        "edges": [route("other_start", "end", transfer=False), *routes,
                  route("choose", "notify", transfer=False)],
    }
    write(config, data)
    mixed = _architecture(project, args, project / "ARCHITECTURE.jsonc")["workflow"]
    pairs = {
        frozenset((mixed["edges"][left]["to"], mixed["edges"][right]["to"])): relation
        for left, right, relation in mixed["dispatch_pairs"]
    }
    assert pairs == {
        frozenset(("side", "end")): "exclusive",
        frozenset(("side", "notify")): "parallel",
        frozenset(("end", "notify")): "parallel",
    }
    preview = tmp_path / "preview-mixed"
    cli(project, "review", *args, "--preview-root", preview)
    previews.append(preview / "vibeflow-preview.html")
    command("node", ROOT / "tests/e2e/browser/dispatch.cjs", browser_runtime / "package.json", *previews, cwd=tmp_path)

    data["pipeline"] = base
    data["pipeline"]["edges"] = [edge for edge in routes if edge["from"] != "side"]
    write(config, data)
    rejected = cli(project, "validate", *args, "--json", success=False)
    assert rejected.returncode == 1 and any(
        item["code"] == "GRAPH.FLOW.CANNOT_REACH_END" and item["object_id"] == "side"
        for item in findings(rejected)
    ), rejected.stdout


RUNTIME_PLUGIN = PYTHON_PLUGIN.replace(
    "import FlowCompiler, FlowTopology, Plugin, data_schema, flow_kind, node_type",
    "import FlowCompiler, FlowExecution, FlowTopology, Plugin, SourceLocator, data_schema, flow_kind, node_type",
).replace(
    "route_kind =",
    """def execution(context):
    return FlowExecution(runtime=SourceLocator("file", __file__.replace("plugin.py", "hooks.py"), "scope"))

route_kind =""",
).replace("FlowCompiler(analyze_graph=routes)", "FlowCompiler(analyze_graph=routes, plan_execution=execution)")

RUNTIME_SCOPE = """from contextlib import contextmanager

@contextmanager
def scope(context):
    context.emit("demo_scope_enter", context.node, context.definition_id, boundary=True)
    def report(failed_context, reason):
        failed_context.emit("demo_scope_failure", context.node, context.definition_id,
                            failure=reason, boundary=True)
    context.on_failure("demo.scope", report)
    try:
        yield
    finally:
        context.emit("demo_scope_exit", context.node, context.definition_id, boundary=True)
"""


def test_javascript_flow_scope_validates_and_awaits_cleanup(tmp_path, toolchain):
    project = tmp_path / "project"
    nodes = JAVASCRIPT_NODES.replace("return {choice: true};", 'console.log("choice evaluated"); return {choice: true};')
    workspace, config = javascript_project(project, nodes, JAVASCRIPT_PLUGIN)
    plugin = _with_execution(PYTHON_PLUGIN, '''from pathlib import Path
from vibeflow.targets.python.sdk import SourceLocator

def execution(context):
    return FlowExecution(runtime=SourceLocator("file", str(Path(__file__).with_name("scope.mjs")), "scope"))
''')
    write(project / "plugins/demo/plugin.py", plugin)
    data = json.loads(config.read_text())
    data["plugins"].append({"source": {"kind": "file", "ref": "plugins/demo/plugin.py"}})
    _configure_routes(data)
    data["pipeline"]["edges"][1]["when"] = "choice == true"
    data["pipeline"]["nodes"][1]["execution_lock"] = {"key": "demo.scope"}
    args = ("--workspace", workspace, "--config", config)
    target = ("--target", "node", "--profile", "single-esm")
    scope = project / "plugins/demo/scope.mjs"
    bundle = tmp_path / "bundle"

    async_cleanup = '''export function scope({emit}) {
  emit("demo_scope_open");
  return async (failed) => {
    await new Promise(resolve => setTimeout(resolve, 20));
    emit("demo_scope_closed", {failed});
  };
}
'''
    for source, message in [
        ("export function scope() { return 17; }", "must return a cleanup function"),
        (async_cleanup, "requires synchronous cleanup"),
    ]:
        write(config, data)
        write(scope, source)
        for action, options in [("validate", ("--json",)), ("build", (*target, "--out-dir", bundle))]:
            rejected = cli(project, action, *args, *options, success=False)
            assert rejected.returncode == 1 and "VF_AOT_FLOW_RUNTIME" in rejected.stdout
            assert message in rejected.stdout
        assert not bundle.exists()

    write(scope, '''/** @type {import("@vibeflow/plugin").FlowRuntime} */
export const scope = ({emit}) => failed => { emit("demo_scope_closed", {failed}); };
''')
    assert _build_and_run(project, args, tmp_path / "sync", "javascript") == {"result": True}

    data["pipeline"]["entry_mode"] = "async"
    write(config, data)
    write(scope, async_cleanup)
    cli(project, "validate", *args)
    built = json.loads(cli(project, "build", *args, *target, "--out-dir", bundle).stdout)
    request = write(tmp_path / "request.json", {
        "mode": "async", "observe_business": True, "options": {"trace": "full"},
    })
    runner = ["node", ROOT / "tests/e2e/applications/javascript_run.mjs", built["entry"], request]
    run = command(*runner, cwd=tmp_path)
    payload = json.loads(next(line[7:] for line in run.stdout.splitlines() if line.startswith("RESULT ")))
    assert payload["output"] == {"result": True}
    events = [item["kind"] for item in payload["events"]]
    assert events.index("demo_scope_open") < events.index("demo_scope_closed") < events.index("lock_released")
    assert events.index("lock_released") < events.index("run_end")

    write(scope, async_cleanup.replace('emit("demo_scope_closed", {failed});',
                                       'throw new Error("could not close scope");'))
    failed = json.loads(cli(project, "build", *args, *target, "--out-dir", tmp_path / "failed").stdout)
    run = command(runner[0], runner[1], failed["entry"], request, cwd=tmp_path, success=False)
    payload = json.loads(next(line[8:] for line in run.stdout.splitlines() if line.startswith("FAILURE ")))
    assert run.returncode == 1 and payload["code"] == "VF_AOT_FLOW_RUNTIME"
    assert payload["cause"] == "could not close scope"
    assert any(item["kind"] == "lock_released" for item in payload["events"])

    write(scope, 'export function scope() { return JSON.parse("17"); }')
    malformed = json.loads(cli(project, "build", *args, *target, "--out-dir", tmp_path / "malformed").stdout)
    run = command(runner[0], runner[1], malformed["entry"], request, cwd=tmp_path, success=False)
    payload = json.loads(next(line[8:] for line in run.stdout.splitlines() if line.startswith("FAILURE ")))
    assert run.returncode == 1 and payload["code"] == "VF_AOT_FLOW_RUNTIME" and payload["nodePath"] == "choose"
    assert "cleanup function" in payload["cause"] and "choice evaluated" not in run.stdout


@pytest.mark.parametrize("locator", ["file", "module", "external_package", "local_venv"])
def test_python_flow_scope_runs_from_a_relocated_bundle(tmp_path, monkeypatch, locator):
    project = tmp_path / "workspace" / "project"
    plugin, hook = RUNTIME_PLUGIN, project / "plugins/demo/hooks.py"
    interpreter = sys.executable
    if locator != "file":
        plugin = plugin.replace('SourceLocator("file", __file__.replace("plugin.py", "hooks.py"), "scope")',
                                'SourceLocator("module", "scope_hooks", "scope")')
        hook = project / "scope_hooks.py"
    installed = tmp_path / "installed"
    if locator == "external_package":
        hook = installed / "scope_hooks/__init__.py"
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join((os.environ.get("PYTHONPATH", ""), str(installed))))
    elif locator == "local_venv":
        installed = project.parent / ".venv"
        command(sys.executable, "-B", "-m", "venv", "--without-pip", "--system-site-packages",
                installed, cwd=tmp_path)
        interpreter = installed / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        purelib = command(interpreter, "-B", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))",
                          cwd=tmp_path).stdout.strip()
        hook = Path(purelib) / "scope_hooks/__init__.py"
    workspace, config = python_input_project(project, PYTHON_NODES, plugin)
    data = json.loads(config.read_text())
    _configure_routes(data)
    data["pipeline"]["edges"][1]["when"] = "choice == true"
    write(config, data)
    arguments = ("--workspace", workspace, "--config", config)
    bundle = tmp_path / "bundle"

    def manage(action, *options, success=True):
        return command(interpreter, "-B", "-m", "vibeflow", action, *arguments, *options,
                       cwd=tmp_path, success=success)

    for action, options in (("validate", ("--json",)), ("build", ("--out-dir", bundle))):
        invalid = manage(action, *options, success=False)
        assert invalid.returncode == 1 and not bundle.exists()
        assert any(row["code"] == "FLOW.RUNTIME.BINDING" and row["object_id"] == "choose"
                   and ("hooks" if locator == "file" else "scope_hooks") in row["message"]
                   for row in findings(invalid)), invalid.stdout
    if locator in {"external_package", "local_venv"}:
        write(hook, "from scope_hooks.observer import scope\n")
        write(hook.with_name("observer.py"), RUNTIME_SCOPE)
    else:
        write(hook, RUNTIME_SCOPE)
    manage("validate", "--json")
    request = write(tmp_path / "request.json", {
        "workspace": str(workspace), "runtime_options": {"trace": "boundary"},
    })

    def check(mode, path, env=None):
        run = command(interpreter if mode == "source" else sys.executable, "-B",
                      ROOT / "tests/e2e/applications/python_run.py",
                      mode, path, request, tmp_path / "runs", cwd=tmp_path, env=env)
        result = json.loads(next(line[7:] for line in run.stdout.splitlines() if line.startswith("RESULT ")))
        assert result["outputs"] == {"result": True}
        trace = Path(result["run_dir"]) / "runtime_trace.jsonl"
        events = [json.loads(line) for line in trace.read_text().splitlines()]
        scope_events = [(event["kind"], event["path"]) for event in events if event["kind"].startswith("demo_scope_")]
        assert scope_events == [("demo_scope_enter", ["choose"]), ("demo_scope_exit", ["choose"])]

    check("source", config)
    manage("build", "--out-dir", bundle)
    shutil.rmtree(project)
    if locator in {"external_package", "local_venv"}:
        shutil.rmtree(installed)
    check("bundle", bundle.rename(tmp_path / "relocated"), {"PYTHONPATH": None})


def test_python_flow_scope_observes_a_failure_once(tmp_path):
    project = tmp_path / "project"
    nodes = PYTHON_NODES.replace('return {"choice": True}', 'raise RuntimeError("choice unavailable")')
    workspace, config = python_input_project(project, nodes, RUNTIME_PLUGIN)
    write(project / "plugins/demo/hooks.py", RUNTIME_SCOPE)
    data = json.loads(config.read_text())
    _configure_routes(data)
    data["pipeline"]["edges"][1]["when"] = "choice == true"
    write(config, data)
    request = write(tmp_path / "request.json", {
        "workspace": str(workspace), "runtime_options": {"trace": "boundary"},
    })
    runs = tmp_path / "runs"
    run = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                  "source", config, request, runs, cwd=tmp_path, success=False)
    failure = json.loads(next(line[8:] for line in run.stdout.splitlines() if line.startswith("FAILURE ")))
    assert "choice unavailable" in failure["message"]
    trace, = runs.glob("*/runtime_trace.jsonl")
    events = [json.loads(line) for line in trace.read_text().splitlines()]
    scope_events = [event["kind"] for event in events if event["kind"].startswith("demo_scope_")]
    assert scope_events == ["demo_scope_enter", "demo_scope_exit", "demo_scope_failure"]


@pytest.mark.parametrize("nested_state", [False, True])
def test_python_global_state_failure_reports_where_the_state_node_ran(tmp_path, nested_state):
    project = tmp_path / "project"
    workspace, config = python_input_project(project, '''from vibeflow.targets.python.sdk import node

@node(id="demo.terminal", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Terminal:
    def run_pure(self, inputs, params):
        return {}

@node(id="demo.ambient", node_type="vibeflow.type.global_state", rulesets=[], contract={})
class Ambient:
    def run_pure(self, inputs, params):
        return {}

@node(id="demo.fail", node_type="vibeflow.type.process", rulesets=[], contract={})
class Failure:
    def run_pure(self, inputs, params):
        raise RuntimeError("example failure")
''', '''from vibeflow.targets.python.sdk import Plugin
plugin = Plugin(id="demo.failure", resources=[])
''')
    def graph(*calls):
        names = ("start", *calls, "end")
        return {
            "nodes": [{"id": name, "definition_id": "demo." + ("terminal" if name in {"start", "end"} else name),
                       "display_name": name, "description": f"Run {name}"} for name in names],
            "edges": [route(left, right, transfer=False) for left, right in zip(names, names[1:])],
        }

    write(project / "group.jsonc", {
        "type_key": "demo.group", "display_name": "Group", "description": "Run a nested failing operation",
        "rulesets": [], "requires": [], "provides": [],
        "pipeline": graph(*(("ambient", "fail") if nested_state else ("fail",))),
    })
    data = json.loads(config.read_text())
    data.update(rulesets=["vibeflow.workflow"], nodeset_imports=[{"path": "group.jsonc"}],
                pipeline=graph(*(("group",) if nested_state else ("ambient", "group"))))
    data["pipeline"]["execution_lock"] = {"key": "demo.lock"}
    write(config, data)
    request = write(tmp_path / "request.json", {
        "workspace": str(workspace), "runtime_options": {"trace": "boundary"},
    })
    runs = tmp_path / "runs"
    run = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                  "source", config, request, runs, cwd=tmp_path, success=False)
    assert run.returncode == 1 and "example failure" in run.stdout
    trace, = runs.glob("*/runtime_trace.jsonl")
    events = [json.loads(line) for line in trace.read_text().splitlines()]
    entered, = [event for event in events if event["kind"] == "global_state_enter"]
    reported, = [event for event in events if event["kind"] == "global_state_may_have_changed"]
    path = ["group", "ambient"] if nested_state else ["ambient"]
    assert entered["path"] == reported["path"] == path
    assert reported["details"]["nodes"] == [".".join(path)]


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_linked_calls_expand_and_run_in_their_own_scope(tmp_path, toolchain, browser_runtime, language):
    project = tmp_path / "project"
    if language == "python":
        workspace, config = python_input_project(project, '''from vibeflow.targets.python.sdk import node

@node(id="demo.boundary", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Boundary:
    def run_pure(self, inputs, params):
        return {}

@node(id="demo.step", node_type="vibeflow.type.process", rulesets=[], contract=FLAG)
class Step:
    def run_pure(self, inputs, params):
        return {"found": [item["value"] for item in inputs["count"]] == [5, 6], "found.value": False}

@node(id="demo.report", node_type="vibeflow.type.process", rulesets=[], contract=REPORT)
class Report:
    def run_pure(self, inputs, params):
        return {"found": True, "depth": 7}

@node(id="demo.delegate", node_type="vibeflow.type.process", rulesets=[], contract=DELEGATE, link_adapter=True)
class Delegate:
    def run_pure(self, inputs, params):
        raise RuntimeError("Delegate call should execute its linked Node")

    def link_inputs(self, inputs, params):
        if not params["offset"]:
            return {}
        start = inputs["count"]["value"] + params["offset"]
        return {"count": [start, start + 1]}

    def link_outputs(self, outputs, params):
        expected = False if params["offset"] else 7
        return {"found": outputs["found"] is True and outputs["found.value"] == expected}

@node(id="demo.repeat", node_type="vibeflow.type.loop", contract=COUNT, link_adapter=True)
class Repeat:
    def run_pure(self, inputs, params):
        attempts = params["attempts"]
        return params.get("options_override") or {"max_iterations": attempts, "stop_after": attempts}

    def link_inputs(self, inputs, params):
        return {}

    def link_outputs(self, outputs, params):
        return {"loop.iterations": outputs["loop.iterations"]}
'''.replace('contract=FLAG', "contract=" + repr(_LINK_FLAG)).replace('contract=REPORT', "contract=" + repr(_LINK_REPORT)).replace('contract=DELEGATE', "contract=" + repr(_LINK_DELEGATE)).replace('contract=COUNT', "contract=" + repr(_LINK_COUNT)),
            '''from vibeflow.targets.python.sdk import Plugin, data_schema
plugin = Plugin(id="demo.fields", resources=[
    data_schema(type_key="flag", schema={"type":"boolean"}),
    data_schema(type_key="count", schema={"type":"integer"}),
])
''')
    else:
        workspace, config = javascript_project(project, '''import {defineNode} from "@vibeflow/plugin";
export const boundary = defineNode({id:"demo.boundary",node_type:"vibeflow.type.terminal",
    rulesets:[],contract:{},run(){return {};}});
export const step = defineNode({id:"demo.step",node_type:"vibeflow.type.process",
    rulesets:[],contract:FLAG,run(inputs){return {found:inputs.count.map(item=>item.value).join(",")==="5,6","found.value":false};}});
export const report = defineNode({id:"demo.report",node_type:"vibeflow.type.process",
    rulesets:[],contract:REPORT,run(){return {found:true,depth:7};}});
export const delegate = defineNode({id:"demo.delegate",node_type:"vibeflow.type.process",
    rulesets:[],contract:DELEGATE,run(){throw new Error("Delegate call should execute its linked Node");},
    link_inputs(inputs,params){if(!params.offset)return {};const start=inputs.count.value+params.offset; return {count:[start,start+1]};},
    link_outputs(outputs,params){return {found:outputs.found===true&&outputs["found.value"]===(params.offset?false:7)};}});
export const repeat = defineNode({id:"demo.repeat",node_type:"vibeflow.type.loop",contract:COUNT,
    run(inputs,params){const attempts=params.attempts; return Object.keys(params.options_override ?? {}).length ? params.options_override : {max_iterations:attempts,stop_after:attempts};},
    link_inputs(){return {};},
    link_outputs(outputs){return {"loop.iterations":outputs["loop.iterations"]};}});
'''.replace('contract:FLAG', "contract:" + json.dumps(_LINK_FLAG)).replace('contract:REPORT', "contract:" + json.dumps(_LINK_REPORT)).replace('contract:DELEGATE', "contract:" + json.dumps(_LINK_DELEGATE)).replace('contract:COUNT', "contract:" + json.dumps(_LINK_COUNT)),
            '''import {definePlugin,defineDataSchema} from "@vibeflow/plugin";
export const plugin = definePlugin({id:"demo.fields",resources:[
    defineDataSchema({type_key:"flag",schema:{type:"boolean"}}),
    defineDataSchema({type_key:"count",schema:{type:"integer"}}),
]});
''')
    write(project / "vibeflow_project.jsonc", {"project_target": language,
        "architecture": {"documents": [{"workflow": "workflow.jsonc", "document": "ARCHITECTURE.jsonc"}]}})
    data = json.loads(config.read_text())
    data["rulesets"] = ["vibeflow.workflow"]
    data["nodeset_imports"] = [{"path": "body.jsonc"}]

    def call(id, definition_id, **options):
        return {"id": id, "definition_id": definition_id, "display_name": id,
                "description": "Run " + id, **options}

    write(project / "body.jsonc", {"type_key": "demo.body", "display_name": "Search body",
        "description": "Runs a search step", "requires": [], "provides": [], "rulesets": [],
        "pipeline": {"nodes": [call("begin", "demo.boundary"), call("step", "demo.boundary"), call("done", "demo.boundary")],
            "edges": [route("begin", "step"), route("step", "done")]}})
    data["pipeline"] = {
        "nodes": [call("start", "demo.boundary"),
            call("retry", "demo.repeat", link={"kind": "nodeset", "ref": "demo.body"},
                 config={"attempts": 3, "loop": {"outputs": [{"from": "unused", "as": "loop.iterations"}]}}),
            call("single", "demo.delegate", link={"kind": "node", "ref": "demo.step"}, config={"offset": 2}),
            call("end", "demo.boundary")],
        "edges": [route("start", "retry"), route("retry", "single"), route("single", "end")],
        "outputs": [{"type": key, "as": key, "cardinality": "exactly_one", "display_name": key}
                    for key in ("count", "flag")],
    }
    write(config, data)
    args = ("--workspace", workspace, "--config", config)
    inventory = cli(project, "inspect-resources", *args, "--kind", "node", "--json")
    records = json.loads(inventory.stdout)["resources"]
    assert any(row["descriptor"]["id"] == "demo.repeat" for row in records)
    assert all(row["origin"]["owner"]["id"] != "vibeflow.flow_kind.loop" for row in records)
    document = _architecture(project, args, tmp_path / "architecture.jsonc")
    calls = {row["id"]: row for row in document["workflow"]["nodes"]}
    assert calls["retry"]["node_type"] == "vibeflow.type.loop"
    assert calls["retry"]["link"] == {"kind": "nodeset", "ref": "demo.body"}
    assert calls["single"]["link"] == {"kind": "node", "ref": "demo.step"}
    body = document["linked_nodes"][calls["single"]["invokes"]["target"]]
    linked, = body["nodes"]
    assert linked["definition_id"] == "demo.step"
    preview = tmp_path / "preview"
    cli(project, "review", *args, "--preview-root", preview)
    command("node", ROOT / "tests/e2e/browser/call_links.cjs", browser_runtime / "package.json",
            preview / "vibeflow-preview.html", cwd=tmp_path)
    assert _build_and_run(project, args, tmp_path, language) == {"count": 3, "flag": True}

    aliases = {"type_key": "demo.aliases", "display_name": "Report", "description": "Return two values",
        "requires": [], "provides": _LINK_REPORT["provides"], "rulesets": [],
        "pipeline": {
            "nodes": [call("begin", "demo.boundary"), call("report", "demo.report"), call("done", "demo.boundary")],
            "edges": [route("begin", "report"), route("report", "done")],
            "outputs": [
                {"type": "flag", "as": "found", "cardinality": "exactly_one", "display_name": "Found"},
                {"type": "count", "as": "found.value", "cardinality": "exactly_one", "display_name": "Depth"},
            ],
        }}
    write(project / "aliases.jsonc", aliases)
    data["nodeset_imports"].append({"path": "aliases.jsonc"})
    single = data["pipeline"]["nodes"][2]
    original_call = dict(single)
    single.update(link={"kind": "nodeset", "ref": "demo.aliases"}, config={})
    write(config, data)
    cli(project, "export-architecture", *args, "--output", project / "ARCHITECTURE.jsonc")
    assert _build_and_run(project, args, tmp_path / "aliases", language) == {"count": 3, "flag": True}
    single.update(original_call)
    data["nodeset_imports"].pop()
    write(config, data)

    body_path = project / "body.jsonc"
    body = json.loads(body_path.read_text())
    write(body_path, {**body, "expand": False})
    collapsed = tmp_path / "collapsed-preview"
    cli(project, "review", *args, "--preview-root", collapsed)
    command("node", ROOT / "tests/e2e/browser/call_links.cjs", browser_runtime / "package.json",
            collapsed / "vibeflow-preview.html", "collapsed", cwd=tmp_path)

    retry = data["pipeline"]["nodes"][1]
    retry["config"]["options_override"] = {"max_iterations": 3, "stop_aftr": 1}
    write(config, data)
    cli(project, "export-architecture", *args, "--output", project / "ARCHITECTURE.jsonc")
    with pytest.raises(AssertionError, match=r"Loop options\.stop_aftr is not allowed"):
        _build_and_run(project, args, tmp_path / "typo", language)

    single = data["pipeline"]["nodes"][2]
    single["definition_id"] = "demo.step"
    single["config"] = {}
    write(config, data)
    result = cli(project, "validate", *args, success=False)
    assert result.returncode != 0 and "must declare a link adapter" in result.stdout + result.stderr

    single.update(original_call)
    data["rulesets"] = []
    write(project / "collision.jsonc", {**body, "type_key": "demo.step"})
    data["nodeset_imports"].append({"path": "collision.jsonc"})
    write(config, data)
    build_options = ("--target", "node", "--profile", "single-esm") if language == "javascript" else ()
    for command_name, options in (("validate", ("--json",)), ("build", ("--out-dir", tmp_path / "collision", *build_options))):
        result = cli(project, command_name, *args, *options, success=False)
        assert result.returncode != 0 and "NODE.DEFINITION.CONFLICT" in result.stdout + result.stderr


_LINK_FLAG = {
    "requires": [{"type": "count", "cardinality": "all", "display_name": "Search counts"}],
    "provides": [{"key": "found", "type": "flag", "display_name": "Found"},
                 {"key": "found.value", "type": "flag", "display_name": "Cached"}],
    "input_semantics": {"count": ["Number of candidates to search"]},
    "output_semantics": {"found": ["The search succeeded"], "found.value": ["A stored result was used"]},
}
_LINK_REPORT = {
    "provides": [{"key": "found", "type": "flag", "display_name": "Found"},
                 {"key": "depth", "type": "count", "display_name": "Depth"}],
    "output_semantics": {"found": ["Whether the search succeeded"], "depth": ["Search depth"]},
}
_LINK_DELEGATE = {
    "requires": [{"type": "count", "cardinality": "exactly_one", "display_name": "Iteration count"}],
    "input_semantics": {"count": ["Completed search attempts"]},
    "provides": [{"key": "found", "type": "flag", "display_name": "Found"}],
    "output_semantics": {"found": ["The search found a fresh result"]},
    "params_schema": {"offset": {"type": "integer"}},
    "params_defaults": {"offset": 0},
}
_LINK_COUNT = {
    "provides": [{"key": "loop.iterations", "type": "count", "display_name": "Iterations"}],
    "output_semantics": {"loop.iterations": ["How many searches ran"]},
    "params_schema": {"attempts": {"type": "integer"}, "loop": {"type": "object"},
                      "options_override": {"type": "object"}},
    "params_defaults": {"attempts": 1, "loop": {}, "options_override": {}},
}


def _python_composite_project(project, entry_mode):
    return python_input_project(project, '''
from vibeflow.targets.python.sdk import node

@node(id="demo.boundary", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Boundary:
    def run_pure(self, inputs, params):
        return {}

count_input = {"type":"count", "cardinality":"exactly_one", "display_name":"Count"}

@node(id="demo.increment", node_type="vibeflow.type.process", rulesets=[], contract={
    "requires":[count_input], "input_semantics":{"count":["Current count"]},
    "provides":[{"key":"next","type":"count","display_name":"Next count"}],
    "output_semantics":{"next":["Incremented count"]},
})
class Increment:
    ASYNC def run_pure(self, inputs, params):
        return {"next": inputs["count"]["value"] + 1}

@node(id="demo.composite", node_type="demo.composite_type", rulesets=[], link_adapter=True, contract={
    "provides":[{"key":"result","type":"count","display_name":"Result"}],
    "output_semantics":{"result":["Computed result"]},
    "params_schema":{"repeats":{"type":"integer"},"bad_output":{"type":"boolean"}},
    "params_defaults":{"repeats":2,"bad_output":False},
})
class Composite:
    ASYNC def run_pure(self, inputs, params):
        return {"repeats": params["repeats"]}

    def link_inputs(self, inputs, params):
        return {"count": 3}

    def link_outputs(self, outputs, params):
        key = "undeclared" if params["bad_output"] else "result"
        return {key: outputs["total"] * 2}

@node(id="demo.observe", node_type="vibeflow.type.process", rulesets=[], contract={
    "requires":[count_input], "input_semantics":{"count":["Result from the composite"]},
    "provides":[{"key":"text","type":"summary","display_name":"Summary"}],
    "output_semantics":{"text":["Observed result"]},
})
class Observe:
    def run_pure(self, inputs, params):
        return {"text": "Observed " + str(inputs["count"]["value"])}
'''.replace("ASYNC ", "async " if entry_mode == "async" else ""), '''
from vibeflow.targets.python.sdk import Plugin, data_schema
plugin = Plugin(id="demo.fields", resources=[
    data_schema(type_key="count", schema={"type":"integer"}),
    data_schema(type_key="summary", schema={"type":"string"}),
])
''')


def _javascript_composite_project(project, entry_mode):
    return javascript_project(project, '''import {defineNode} from "@vibeflow/plugin";
export const boundary = defineNode({id:"demo.boundary",node_type:"vibeflow.type.terminal",
    rulesets:[],contract:{},run(){return {};}});
const countInput = {type:"count",cardinality:"exactly_one",display_name:"Count"};
export const increment = defineNode({id:"demo.increment",node_type:"vibeflow.type.process",rulesets:[],
    contract:{requires:[countInput],input_semantics:{count:["Current count"]},
        provides:[{key:"next",type:"count",display_name:"Next count"}],output_semantics:{next:["Incremented count"]}},
    COMPLETION run(inputs){return {next:inputs.count.value + 1};}});
export const composite = defineNode({id:"demo.composite",node_type:"demo.composite_type",rulesets:[],
    contract:{provides:[{key:"result",type:"count",display_name:"Result"}],output_semantics:{result:["Computed result"]},
        params_schema:{repeats:{type:"integer"},bad_output:{type:"boolean"}},params_defaults:{repeats:2,bad_output:false}},
    COMPLETION run(inputs,params){return {repeats:params.repeats};},
    link_inputs(){return {count:3};},
    link_outputs(outputs,params){return {result:params.bad_output ? String(outputs.total) : outputs.total * 2};}});
export const observe = defineNode({id:"demo.observe",node_type:"vibeflow.type.process",rulesets:[],
    contract:{requires:[countInput],input_semantics:{count:["Result from the composite"]},
        provides:[{key:"text",type:"summary",display_name:"Summary"}],output_semantics:{text:["Observed result"]}},
    run(inputs){return {text:`Observed ${inputs.count.value}`};}});
'''.replace("COMPLETION", 'completion:"suspend", async' if entry_mode == "async" else ""),
        '''import {definePlugin,defineDataSchema} from "@vibeflow/plugin";
export const plugin = definePlugin({id:"demo.fields",resources:[
    defineDataSchema({type_key:"count",schema:{type:"integer"}}),
    defineDataSchema({type_key:"summary",schema:{type:"string"}}),
]});
''')


@pytest.mark.parametrize("language", ["python", "javascript"])
@pytest.mark.parametrize("entry_mode", ["sync", "async"])
def test_file_flow_kind_executes_its_child_through_link_mappers(tmp_path, toolchain, language, entry_mode):
    project = tmp_path / "project"
    folder = project / "plugins/composite"
    if language == "python":
        workspace, config = _python_composite_project(project, entry_mode)
        runtime = write(folder / "runtime.py", '''
from vibeflow.targets.python.sdk import CompositeContext

def execute_composite(context: CompositeContext):
    count = context.inputs["count"]
    for iteration in range(context.options["repeats"]):
        result = yield from context.run_child({"count": count}, f"iter_{iteration}")
        count = result["next"]
    return {"total": count + 5}
''')
        export = "execute_composite"
        output_error = "output keys must exactly match provides"
        direct_return = "def execute_composite(context): return {'result': 99}"
        invalid_request = "def execute_composite(context): yield None"
    else:
        workspace, config = _javascript_composite_project(project, entry_mode)
        write(folder / "value.mjs", "export const adjustment = 5;")
        runtime = write(folder / "runtime.mjs", '''import {adjustment} from "./value.mjs";
export function* executeComposite({inputs, options, runChild}) {
    let count = inputs.count;
    for (let iteration = 0; iteration < options.repeats; iteration++) {
        const {next} = yield* runChild({count}, `iter_${iteration}`);
        count = next;
    }
    return {total: count + adjustment};
}
''')
        export = "executeComposite"
        output_error = r"VF_OUTPUT_SCHEMA.*output 'result'"
        direct_return = "export function executeComposite() { return {result: 99}; }"
        invalid_request = "export function* executeComposite() { yield Promise.resolve(); }"
    write(project / "plugins/composite/plugin.py", '''from pathlib import Path
from vibeflow.targets.python.sdk import CompositeBinding, FlowCompiler, Plugin, SourceLocator, flow_kind, node_type

def bind(call, child, descriptor):
    return CompositeBinding()

source = SourceLocator("file", str(Path(__file__).with_name(RUNTIME_FILE)), RUNTIME_EXPORT)
kind = flow_kind(id="demo.composite", compiler=FlowCompiler(bind_composite=bind, composite_runtime=source))
plugin = Plugin(id="demo.runtime", resources=[kind, node_type(id="demo.composite_type", flow_kind="demo.composite")])
'''.replace("RUNTIME_FILE", repr(runtime.name)).replace("RUNTIME_EXPORT", repr(export)))
    data = json.loads(config.read_text())
    data["plugins"].append({"source": {"kind": "file", "ref": "plugins/composite/plugin.py"}})

    def call(id, definition_id, **options):
        return {"id": id, "definition_id": definition_id, "display_name": id, "description": "Run " + id, **options}

    data["pipeline"] = {
        "entry_mode": entry_mode,
        "nodes": [call("start", "demo.boundary"),
            call("work", "demo.composite", link={"kind": "node", "ref": "demo.increment"}, config={"repeats": 4}),
            call("observe", "demo.observe"),
            call("end", "demo.boundary")],
        "edges": [route("start", "work"), route("work", "observe"), route("observe", "end")],
        "outputs": [{"type": "summary", "as": "text", "cardinality": "exactly_one", "display_name": "Summary"}],
    }
    write(config, data)
    args = ("--workspace", workspace, "--config", config)
    cli(project, "validate", *args)
    assert _build_and_run(project, args, tmp_path / "first", language, entry_mode=entry_mode) == {
        "text": "Observed 24",
    }

    data["pipeline"]["nodes"][1]["config"]["bad_output"] = True
    write(config, data)
    with pytest.raises(AssertionError, match=output_error):
        _build_and_run(project, args, tmp_path / "bad-output", language, entry_mode=entry_mode)

    if entry_mode == "async":
        return

    write(runtime, direct_return)
    with pytest.raises(AssertionError, match="must return a synchronous generator"):
        _build_and_run(project, args, tmp_path / "invalid-strategy", language)

    write(runtime, invalid_request)
    with pytest.raises(AssertionError, match="must yield child requests"):
        _build_and_run(project, args, tmp_path / "invalid-request", language)

    if language == "python":
        return

    for text, detail in (
        ("export function unrelated() {}", "executeComposite"),
        (None, "expected a JavaScript or TypeScript runtime file"),
    ):
        if text is None:
            runtime.unlink()
        else:
            write(runtime, text)
        for action, options in (
            ("validate", ("--json",)),
            ("build", ("--target", "node", "--profile", "single-esm", "--out-dir", tmp_path / "invalid")),
        ):
            result = cli(project, action, *args, *options, success=False)
            assert result.returncode and "VF_AOT_FLOW_RUNTIME" in result.stdout and detail in result.stdout
