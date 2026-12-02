"""Actual Python/Node subprocess hosts and cross-target workflow calls."""
import asyncio
import json
from pathlib import Path
import sys
from time import sleep
import pytest
from tests.e2e.async_cases import async_case
from tests.e2e.host_projects import python_project,node_module,register
from tests.e2e.support import ROOT, cli, example, write
from vibeflow.coordination import Coordinator, WorkflowClient, WorkflowServer

@pytest.fixture(scope="module",autouse=True)
def prepared_javascript_dependencies(toolchain):
    return toolchain


@pytest.mark.parametrize("kind", ["missing", "malformed"])
def test_source_service_rejects_an_invalid_explicit_configuration(tmp_path, kind):
    root = tmp_path / "app"
    workspace = register(root, "python")
    config = root / "configs/workflow.jsonc"
    if kind == "malformed":
        write(config, '{"pipeline": {"nodes": [}')
    result = cli(tmp_path, "coordination", "serve", "--workspace", workspace, "--config", config,
                 "--port", "0", success=False, timeout=8)
    error = json.loads(result.stdout)
    assert result.returncode == 1 and error["code"].startswith("CONFIG."), error
    assert "url" not in error


@async_case
async def test_source_host_runs_an_imported_nodeset_and_reports_a_missing_import(tmp_path):
    project = example(tmp_path / "app", "python/minimal")
    config = project / "project/configs/config_with_imports.jsonc"
    data = json.loads(config.read_text(encoding="utf-8"))
    data["nodeset_imports"][0]["path"] = "nodeset_types/missing.jsonc"
    invalid = write(config.with_name("missing_import.jsonc"), data)
    launches = []
    for path in (config, invalid):
        command = [
            sys.executable, "-B", "-m", "vibeflow.coordination", "run-python",
            "--workspace", str(project / "vibeflow_config.jsonc"), "--config", str(path),
            "--run-root", str(tmp_path / "runs"), "--preview-root", str(tmp_path / "preview"),
        ]
        launches.append({
            "workflow": {"root": "minimal", "path": f"configs/{path.name}"},
            "launch": {"kind": "process", "command": command, "cwd": str(tmp_path)},
        })

    with WorkflowServer(launches=launches) as server:
        caller = await WorkflowClient.open(server.url)
        try:
            results = []
            for registration in launches:
                child = await caller.call(registration["workflow"], launch=registration["launch"], timeout=10)
                results.append(await caller.wait(child["id"], timeout=15))
            success, failure = results
            assert success["state"] == "succeeded" and success["outputs"] == {"value.out": 5}, success
            assert failure["state"] == "failed" and "missing.jsonc" in failure["error"]["message"], failure
        finally:
            await caller.finish()


def _sync_stop_project(root, evidence):
    from tests.e2e.host_projects import python_input_project
    from tests.e2e.support import route

    source = '''
from pathlib import Path
from threading import get_ident
from time import monotonic, sleep

from vibeflow.targets.python.sdk import node

@node(id="syncstop.boundary", node_type="vibeflow.type.terminal", rulesets=[], contract={})
class Boundary:
    def run_pure(self, inputs, params):
        return {}

@node(id="syncstop.work", node_type="vibeflow.type.process", rulesets=[], contract={
    "requires": [{"type": "hold", "cardinality": "exactly_one", "display_name": "Hold"}],
    "provides": [{"key": "thread", "type": "thread", "display_name": "Thread"}],
    "input_semantics": {"hold": ["Whether the job waits for a stop request"]},
    "output_semantics": {"thread": ["Thread that ran the calculation"]},
    "params_schema": {"folder": {"type": "string"}}, "params_defaults": {"folder": "."},
})
class Work:
    def run_pure(self, inputs, params, context):
        if inputs["hold"]["value"]:
            folder = Path(params["folder"])
            (folder / "started").write_text(context.workflow.self()["id"])
            if context.signal.wait(4):
                (folder / "cleaning").write_text("stopping")
                deadline = monotonic() + 6
                while not (folder / "release").exists() and monotonic() < deadline:
                    sleep(.01)
                (folder / "cleaned").write_text("closed")
            (folder / "returned").write_text("returned")
        return {"thread": get_ident()}
'''
    plugin = '''
from vibeflow.targets.python.sdk import Plugin, data_schema

plugin = Plugin(id="syncstop", resources=[
    data_schema(type_key="hold", schema={"type": "boolean"}),
    data_schema(type_key="thread", schema={"type": "integer"}),
])
'''
    workspace, config = python_input_project(root, source, plugin)
    data = json.loads(config.read_text())
    data["pipeline"] = {
        "nodes": [
            {"id": "start", "definition_id": "syncstop.boundary", "display_name": "Start", "description": "Start"},
            {"id": "work", "definition_id": "syncstop.work", "display_name": "Work", "description": "Run work",
             "config": {"folder": str(evidence)}},
            {"id": "end", "definition_id": "syncstop.boundary", "display_name": "End", "description": "End"},
        ],
        "edges": [route("start", "work"), route("work", "end")],
        "inputs": [{"key": "hold", "type": "hold", "required": True, "display_name": "Hold"}],
        "outputs": [{"type": "thread", "as": "thread", "cardinality": "exactly_one", "display_name": "Thread"}],
    }
    return workspace, write(config, data)


@pytest.mark.parametrize("host", ["source", "bundle", "connected", "in_process"])
@async_case
async def test_sync_cooperative_host_delivers_stop_and_waits_for_cleanup(tmp_path, host):
    from threading import get_ident
    from vibeflow.targets.python.runtime.workflow_host import bind_workflow
    from vibeflow.tooling.application.python import load_bundle

    evidence = tmp_path / "evidence"
    evidence.mkdir()
    workspace, config = _sync_stop_project(tmp_path / "worker", evidence)
    reference = {"root": "worker", "path": "workflow.jsonc"}
    bundle_path = tmp_path / "bundle"
    if host != "source":
        cli(tmp_path, "build", "--workspace", workspace, "--config", config, "--out-dir", bundle_path)

    async def wait_until_written(name, *, stop_on_return=False):
        async with asyncio.timeout(8):
            path = evidence / name
            while not path.is_file() or not path.read_text():
                if stop_on_return and (evidence / "returned").is_file():
                    pytest.fail("workflow ended without receiving the stop signal")
                await asyncio.sleep(.01)

    if host == "in_process":
        scope = Coordinator()
        bundle = load_bundle(bundle_path)
        bind_workflow(scope, bundle.workflow_descriptor, lambda **options: bundle.create_runtime(
            run_dir=tmp_path / "runs" / options["workflow_instance_id"], **options))
        stop = None
        try:
            assert scope.invoke_sync({"workflow": reference, "inputs": {"hold": False}})["thread"] == get_ident()
            running = asyncio.create_task(scope.run(reference, {"hold": True}))
            await wait_until_written("started")
            identity = (evidence / "started").read_text()
            stop = asyncio.create_task(scope.session(identity).kill({"id": identity, "workflow": reference}))
            await wait_until_written("cleaning", stop_on_return=True)
            assert not stop.done() and not running.done()
            write(evidence / "release", "close")
            ended = await asyncio.wait_for(stop, timeout=8)
            assert ended == await running
        finally:
            write(evidence / "release", "close")
            await scope.aclose()
            if stop is not None and not stop.done():
                await asyncio.gather(stop, return_exceptions=True)
    else:
        if host == "connected":
            runner = write(tmp_path / "connect.py", '''
import asyncio
from pathlib import Path
from vibeflow.targets.python.runtime.workflow_host import run_connected
from vibeflow.tooling.application.python import load_bundle

bundle = load_bundle(Path("bundle"))
def runtime(**options):
    return bundle.create_runtime(run_dir=Path("runs") / options["workflow_instance_id"], **options)
asyncio.run(run_connected(runtime, workflow=bundle.workflow_descriptor["workflow"]))
''')
            command = [sys.executable, "-B", str(runner)]
        else:
            command = [sys.executable, "-B", "-m", "vibeflow.coordination", "run-python",
                       "--run-root", str(tmp_path / "runs"), "--preview-root", str(tmp_path / "preview")]
            command += (["--bundle", str(bundle_path)] if host == "bundle" else
                        ["--workspace", str(workspace), "--config", str(config)])
        launch = {"kind": "process", "command": command, "cwd": str(tmp_path)}
        with WorkflowServer(launches=[{"workflow": reference, "launch": launch}]) as server:
            caller = await WorkflowClient.open(server.url)
            child = await caller.call(reference, launch=launch, inputs={"hold": True}, timeout=10)
            identity = child["id"]
            try:
                await wait_until_written("started")
                await caller.request("kill", {"id": identity, "workflow": reference})
                await wait_until_written("cleaning", stop_on_return=True)
                assert (await caller.request("status", {"id": identity}))["state"] == "stopping"
                write(evidence / "release", "close")
                ended = await caller.wait(identity, timeout=8)
            finally:
                write(evidence / "release", "close")
                await caller.wait(identity, timeout=8)
                await caller.finish()

    assert ended["state"] == "cancelled" and ended["outputs"] is None, ended
    assert (evidence / "cleaned").read_text() == "closed"


@pytest.mark.parametrize("host", ["python", "node"])
@async_case
async def test_registered_process_exit_without_completion_becomes_terminal(tmp_path, host):
    reference = {"root": "worker", "path": "workflow.jsonc"}
    if host == "python":
        app = write(tmp_path / "worker.py", '''
import asyncio
from vibeflow.coordination import WorkflowClient
asyncio.run(WorkflowClient.from_environment())
raise SystemExit(7)
''')
        command = [sys.executable, "-B", str(app)]
    else:
        module = ROOT / "src/vibeflow/targets/javascript/resources/coordination/workflow_client.mjs"
        app = write(tmp_path / "worker.mjs", f'import {{WorkflowClient}} from {json.dumps(module.as_uri())};\n' + '''
await WorkflowClient.open(process.env.VIBEFLOW_COORDINATION_URL, {id: process.env.VIBEFLOW_INSTANCE_ID});
process.exitCode = 7;
''')
        command = ["node", str(app)]
    launch = {"kind": "process", "command": command, "cwd": str(tmp_path)}
    with WorkflowServer(launches=[{"workflow": reference, "launch": launch}]) as server:
        caller = await WorkflowClient.open(server.url)
        try:
            identity = (await caller.call(reference, launch=launch, timeout=4))["id"]
            ended = await caller.wait(identity, timeout=2)
            assert ended["state"] == "failed" and ended["error"]["code"] == "VF_HOST_EXITED", ended
            assert "code 7" in ended["error"]["message"]
        finally:
            await caller.finish()


@pytest.mark.parametrize('target', ['python-source', 'python-aot', 'node'])
@async_case
async def test_instances_exchange_messages_and_kill_confirms_actual_workflow_end(tmp_path, target):
    resources = Path(__file__).resolve().parents[2] / 'src/vibeflow/targets/javascript/resources'
    if target.startswith('python'):
        workspace, config = python_project(tmp_path)
        command = [sys.executable, '-B', '-m', 'vibeflow.coordination', 'run-python', '--run-root', str(tmp_path / 'runs'), '--preview-root', str(tmp_path / 'preview')]
        if target == 'python-aot':
            
            built = json.loads(cli(tmp_path,"build","--workspace",workspace,"--config",config,"--out-dir",tmp_path / "bundle").stdout)
            command += ['--bundle', str(built['out_dir'])]
        else:
            command += ['--config', str(config), '--workspace', str(workspace)]
    else:
        command = ['node', str(resources / 'coordination' / 'workflow_node.mjs'), str(node_module(tmp_path))]
    reference = {'root': tmp_path.name if target.startswith('python') else 'peer', 'path': 'workflow.jsonc'}
    launch = {'kind': 'process', 'command': command, 'cwd': str(tmp_path)}
    with WorkflowServer(launches=[{'workflow': reference, 'launch': launch}]) as server:
        caller = await WorkflowClient.open(server.url)
        instances = []
        try:
            for value in (7, 11):
                identity = (await caller.call(reference, launch=launch, timeout=15))['id']
                instances.append(identity)
                caller.send(identity, 'request', {'value': value})
            await caller.flush()
            replies = [await caller.receive('reply', timeout=15) for _ in instances]
            assert {reply['payload']['self'] for reply in replies} == set(instances)
            assert sorted((reply['payload']['value'] for reply in replies)) == [21, 33]
            for identity in instances:
                result = await caller.wait(identity, timeout=15)
                assert result['state'] == 'succeeded', result
                assert result['outputs']['result'] in (21, 33)
            waiting = (await caller.call(reference, launch=launch, timeout=15))['id']
            instances.append(waiting)
            stopped = await caller.kill(waiting, workflow=reference, timeout=15)
            assert stopped['state'] == 'cancelled', stopped
        finally:
            for identity in instances:
                if (await caller.request('status', {'id': identity}))['state'] not in {'succeeded', 'failed', 'cancelled'}:
                    await caller.kill(identity, timeout=15)
            await caller.finish()

@pytest.mark.parametrize('caller_target', ['python-source', 'python-aot', 'node'])
@async_case
async def test_ordinary_workflow_node_calls_other_target_sends_receives_and_waits(tmp_path, caller_target):
    """The caller is a real Node implementation, rather than a raw test client."""
    resources = Path(__file__).resolve().parents[2] / 'src/vibeflow/targets/javascript/resources'
    caller_root, peer_root = (tmp_path / 'caller', tmp_path / 'peer')
    caller_root.mkdir()
    peer_root.mkdir()

    def python_command(root, *, caller=False, aot=False, peer=None):
        workspace, config = python_project(root)
        if caller:
            plugin = root / 'nodes/steps.py'
            source = plugin.read_text().replace('[{"operation":"send"},{"operation":"receive"}]', '[{"operation":"send"},{"operation":"receive"},{"operation":"call"},{"operation":"wait"}]')
            source = source.replace('        message=await api.receive({"port":"request"})', '        peer=await api.call({"workflow":params["workflow"],"launch":params["launch"]})\n        api.send({"id":peer["id"],"port":"request","payload":{"value":7}})\n        message=await api.receive({"port":"reply"})\n        await api.wait({"id":peer["id"]})')
            source = source.replace('        api.send({"id":message["sender"],"port":"reply","payload":{"value":value,"self":context.workflow.self()["id"]}})\n', '')
            plugin.write_text(source)
            declaration = json.loads(config.read_text())
            declaration['pipeline']['nodes'][1]['config'] = peer
            config.write_text(json.dumps(declaration))
        command = [sys.executable, '-B', '-m', 'vibeflow.coordination', 'run-python', '--run-root', str(root / 'runs'), '--preview-root', str(root / 'preview')]
        if aot:
            
            built = json.loads(cli(root,"build","--workspace",workspace,"--config",config,"--out-dir",root / "bundle").stdout)
            return command + ['--bundle', str(built['out_dir'])]
        return command + ['--workspace', str(workspace), '--config', str(config)]
    if caller_target == 'node':
        peer_command = python_command(peer_root, aot=True)
    else:
        peer_command = ['node', str(resources / 'coordination/workflow_node.mjs'), str(node_module(peer_root))]
    peer = {'workflow': {'root': 'peer', 'path': 'workflow.jsonc'}, 'launch': {'kind': 'process', 'command': peer_command, 'cwd': str(tmp_path)}}
    caller_command = ['node', str(resources / 'coordination/workflow_node.mjs'), str(node_module(caller_root, caller=True, peer=peer))] if caller_target == 'node' else python_command(caller_root, caller=True, aot=caller_target.endswith('aot'), peer=peer)
    reference = {'root': 'caller', 'path': 'workflow.jsonc'}
    launch = {'kind': 'process', 'command': caller_command, 'cwd': str(tmp_path)}
    with WorkflowServer(launches=[peer, {'workflow': reference, 'launch': launch}]) as server:
        client = await WorkflowClient.open(server.url)
        try:
            identity = (await client.call(reference, launch=launch, timeout=20))['id']
            result = await client.wait(identity, timeout=30)
            assert result['state'] == 'succeeded', result
            assert result['outputs'] == {'result': 63}
        finally:
            for instance in await client.request('instances', {}):
                if instance['id'] != client.id and instance['state'] not in {'succeeded', 'failed', 'cancelled'}:
                    await client.kill(instance['id'], timeout=15)
            await client.finish()

@async_case
async def test_launcher_and_caller_exit_do_not_end_the_registered_workflow(tmp_path):
    resources = Path(__file__).resolve().parents[2] / 'src/vibeflow/targets/javascript/resources'
    command = ['node', str(resources / 'coordination' / 'workflow_node.mjs'), str(node_module(tmp_path))]
    wrapper = tmp_path / 'launch.py'
    wrapper.write_text('import subprocess\nsubprocess.Popen(' + repr(command) + ')\n')
    reference = {'root': 'peer', 'path': 'workflow.jsonc'}
    launch = {'kind': 'process', 'command': [sys.executable, str(wrapper)], 'cwd': str(tmp_path)}
    with WorkflowServer(launches=[{'workflow': reference, 'launch': launch}]) as server:
        caller = await WorkflowClient.open(server.url)
        observer = await WorkflowClient.open(server.url)
        identity = None
        try:
            identity = (await caller.call(reference, launch=launch, timeout=15))['id']
            await caller.finish()
            sleep(0.1)
            assert (await observer.request('status', {'id': identity}))['state'] == 'running'
            observer.send(identity, 'request', {'value': 9})
            assert (await observer.receive('reply', timeout=10))['payload']['value'] == 27
            assert (await observer.wait(identity, timeout=10))['state'] == 'succeeded'
        finally:
            if identity and (await observer.request('status', {'id': identity}))['state'] not in {'succeeded', 'failed', 'cancelled'}:
                await observer.kill(identity, workflow=reference, timeout=10)
            await observer.finish()
            await caller.finish()

