"""Primary business failures and lifecycle cleanup through deployed hosts."""
import asyncio
import json
import shutil
import sys

import pytest

from vibeflow.coordination import Coordinator
from vibeflow.targets.python.runtime.workflow_host import bind_workflow
from vibeflow.tooling.application.python import load_bundle

from .async_cases import async_case
from .support import ROOT, cli, command, workspace, write, route


@pytest.mark.parametrize("mode", ["sync", "async"])
@pytest.mark.parametrize("host", ["source", "bundle"])
def test_cleanup_failure_settles_global_state_and_trace(tmp_path, mode, host):
    app = workspace(tmp_path / "source", '''from vibeflow.targets.python.sdk import node

@node(id="cleanup.terminal", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Terminal:
    def run_pure(self, inputs, params):
        return {}

@node(id="cleanup.ambient", node_type="vibeflow.type.global_state", rulesets=[], contract={})
class Ambient:
    def run_pure(self, inputs, params):
        return {}
''', plugin='''from vibeflow.targets.python.sdk import Plugin, lifecycle

class Cleanup:
    def dispose(self):
        raise RuntimeError("cleanup refused")

@lifecycle(id="cleanup.hook", type="runtime", rulesets=[])
def create(context):
    return Cleanup()

plugin = Plugin(id="cleanup", resources=[create])
''')
    project = app.parent / "vibeflow_config.jsonc"
    config = write(app / "workflow.jsonc", {
        "rulesets": [],
        "plugins": [{"source": {"kind": "file", "ref": "plugins/example/plugin.py"}}],
        "pipeline": {
            "entry_mode": mode,
            "execution_lock": {"key": "cleanup.lock"},
            "nodes": [{"id": name, "definition_id": "cleanup." + definition, "display_name": name,
                       "description": f"Run {name}"} for name, definition in
                      (("start", "terminal"), ("ambient", "ambient"), ("end", "terminal"))],
            "edges": [route("start", "ambient"), route("ambient", "end")],
        },
    })
    path = config
    if host == "bundle":
        path = tmp_path / "bundle"
        cli(tmp_path, "build", "--workspace", project, "--config", config, "--out-dir", path)
    request = write(tmp_path / "request.json", {
        "workspace": str(project), "runtime_options": {"trace": "boundary"}, "mode": mode,
    })
    runs = tmp_path / "runs"
    failed = command(sys.executable, "-B", ROOT / "tests/e2e/applications/python_run.py",
                     host, path, request, runs, cwd=tmp_path, success=False)
    assert failed.returncode == 1 and "cleanup refused" in failed.stdout + failed.stderr
    failure = json.loads(next(line[8:] for line in failed.stdout.splitlines() if line.startswith("FAILURE ")))
    trace, = runs.glob("*/runtime_trace.jsonl")
    events = [json.loads(line) for line in trace.read_text().splitlines()]
    kinds = [item["kind"] for item in events]
    assert "run_end" not in kinds and kinds.count("run_failed") == 1
    observed, = [item for item in events if item["kind"] == "global_state_may_have_changed"]
    assert observed["path"] == ["ambient"] and observed["failure"] == failure["message"]
    assert kinds.index("lock_released") < kinds.index("global_state_may_have_changed") < kinds.index("run_failed")


@pytest.fixture(scope="module")
def failure_bundle(tmp_path_factory):
    root=tmp_path_factory.mktemp("failure-application")
    app=workspace(root / "source",'''from vibeflow.targets.python.sdk import node
@node(id="failure.boundary",node_type="vibeflow.type.terminal",rulesets=[],contract={})
class Boundary:
    def run_pure(self,inputs,params):return {}
@node(id="failure.work",node_type="vibeflow.type.process",rulesets=[],contract={
 "params_schema":{"fail":{"type":"boolean"}},"params_defaults":{"fail":False},
 "provides":[{"key":"answer","type":"answer","display_name":"Answer"}],"output_semantics":{"answer":["Computed value"]}})
class Work:
    def run_pure(self,inputs,params):
        if params["fail"]:
            raise ValueError("business input is invalid")
        return {"answer":7}
''',plugin='''from vibeflow.targets.python.sdk import Plugin,lifecycle,data_schema
class Audit:
    def node_failed(self,*args):
        print("failure observer executed",flush=True)
        raise RuntimeError("failure observer could not write")
    def dispose(self):
        print("application cleanup finished",flush=True)
@lifecycle(id="failure.audit",type="runtime",rulesets=[])
def create(context):return Audit()
plugin=Plugin(id="failure",resources=[create,data_schema(type_key="answer",schema={"type":"number"})])
''')
    config=write(app / "configs/main.jsonc",{"rulesets":[],"plugins":[{"source":{"kind":"file","ref":"plugins/example/plugin.py"}}],
        "pipeline":{"nodes":[{"id":name,"definition_id":"failure.work" if name=="work" else "failure.boundary",
            "display_name":name,"description":"Failure application "+name} for name in ("start","work","end")],
            "edges":[route("start", "work"),route("work", "end")],"outputs":[{"type":"answer","as":"result","cardinality":"exactly_one","display_name":"Result"}]}})
    cli(app.parent,"build","--workspace",app.parent / "vibeflow_config.jsonc","--config",config,"--out-dir",root / "bundle")
    shutil.rmtree(app.parent)
    return load_bundle(root / "bundle")


@pytest.mark.parametrize("execution",["plan","block","compiled"])
@pytest.mark.parametrize("fails",[False,True])
@async_case
async def test_host_preserves_business_error_and_actual_cleanup(failure_bundle,tmp_path,execution,fails,capsys):
    bundle=failure_bundle
    scope=Coordinator()
    def create(**options):
        return bundle.create_runtime(run_dir=tmp_path / options["workflow_instance_id"],node_config_overrides={"work":{"fail":fails}},
            runtime_options={"execution":execution},**options)
    bind_workflow(scope,bundle.workflow_descriptor,create)
    capsys.readouterr()
    try:
        ended=await asyncio.wait_for(scope.run(bundle.workflow_descriptor["workflow"]),15)
        output=capsys.readouterr().out
        assert "application cleanup finished" in output
        if fails:
            assert ended["state"]=="failed" and ended["error"]["code"]=="ValueError",ended
            assert ended["error"]["message"]=="business input is invalid",ended
            assert "failure observer executed" in output
            assert any("failure observer could not write" in item["message"] for item in ended["error"]["cleanup_errors"]),ended
        else:assert ended["state"]=="succeeded" and ended["outputs"]=={"result":7},ended
    finally:await scope.aclose()


def test_source_and_aot_honor_stop_during_final_plugin_work(tmp_path):
    app = workspace(tmp_path / "source", '''
from vibeflow.targets.python.sdk import node
@node(id="publication.boundary", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Boundary:
    def run_pure(self, inputs, params): return {}
''', plugin='''
import asyncio
import os
from pathlib import Path
from vibeflow.targets.python.sdk import Plugin, lifecycle

class Publication:
    async def publish(self, phase):
        if phase != os.environ["PUBLICATION_PHASE"]:
            return
        folder = Path(os.environ["PUBLICATION_FOLDER"])
        (folder / "ready").write_text(phase)
        while not (folder / "reply").exists():
            await asyncio.sleep(.01)
        print("publication finished " + phase)
        if phase == "dispose":
            raise OSError("archive could not close")

    async def after_run(self, outputs, trace):
        await self.publish("after_run")

    async def dispose(self):
        await self.publish("dispose")
        print("archive closed")

@lifecycle(id="publication.runtime", type="runtime", rulesets=[], completion="suspend")
def create(context):
    print("publication resources opened")
    return Publication()

plugin = Plugin(id="publication", resources=[create])
''')
    config = write(app / "configs/workflow.jsonc", {
        "rulesets": [], "plugins": [{"source": {"kind": "file", "ref": "plugins/example/plugin.py"}}],
        "pipeline": {"entry_mode": "async", "nodes": [
            {"id": name, "definition_id": "publication.boundary", "display_name": name, "description": name}
            for name in ("start", "end")
        ], "edges": [route("start", "end")]},
    })
    project = app.parent / "vibeflow_config.jsonc"
    bundle = tmp_path / "bundle"
    cli(tmp_path, "build", "--workspace", project, "--config", config, "--out-dir", bundle)
    driver = write(tmp_path / "publish.py", '''
import asyncio
import json
import os
from pathlib import Path
import sys
import traceback
from vibeflow.targets.python.sdk import CancellationSignal
from vibeflow.tooling.application.python import load_bundle, run_workspace_checked_async
from vibeflow.tooling.project.workspace_loader import load_workspace_config

async def main():
    mode, source, location, folder = sys.argv[1:]
    folder = Path(folder)
    if mode == "source":
        signal = CancellationSignal()
        request_stop = signal.request_stop
        run = run_workspace_checked_async(source, workspace=load_workspace_config(Path(location)),
            signal=signal, run_id="publication", run_root=folder / "runs", preview_root=folder / "preview")
    else:
        runtime = load_bundle(location).create_runtime(run_dir=folder / "runs/publication")
        request_stop = runtime.request_stop
        run = runtime.run_async()

    async def stop():
        while not (folder / "ready").is_file():
            await asyncio.sleep(.01)
        request_stop("user stopped the publication")
        (folder / "reply").touch()

    async with asyncio.TaskGroup() as tasks:
        if os.environ["PUBLICATION_PHASE"] == "before":
            request_stop("user stopped before publication")
        else:
            tasks.create_task(stop())
        try:
            await run
        except Exception as error:
            print(json.dumps({"code": getattr(error, "code", ""), "cleanup": [
                "".join(traceback.format_exception(item)) for item in getattr(error, "cleanup_errors", ())]}))
        else:
            print(json.dumps({"code": "succeeded"}))

asyncio.run(asyncio.wait_for(main(), 10))
''')
    for mode, location in (("source", project), ("aot", bundle)):
        for phase in ("before", "after_run", "dispose"):
            folder = tmp_path / f"{mode}-{phase}"
            folder.mkdir()
            result = command(sys.executable, "-B", driver, mode, config, location, folder, cwd=tmp_path,
                             env={"PUBLICATION_PHASE": phase, "PUBLICATION_FOLDER": folder})
            lines = result.stdout.splitlines()
            outcome = json.loads(lines[-1])
            assert outcome["code"] == "VF_ABORTED", outcome
            if phase == "before":
                assert "publication resources opened" not in lines, lines
            elif phase == "dispose":
                assert f"publication finished {phase}" in lines
                assert "archive could not close" in outcome["cleanup"][0], outcome
            else:
                assert f"publication finished {phase}" in lines
                assert "archive closed" in lines and not outcome["cleanup"], outcome
