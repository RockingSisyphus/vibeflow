"""Public contracts for large graphs and opt-in Python runtime policies."""
import asyncio
from itertools import combinations
import json
from threading import Event, get_ident

import pytest

from .async_cases import async_case
from .support import cli, findings, route, workspace, write
from vibeflow.tooling.application.python import load_bundle, run_workspace_checked_async
from vibeflow.tooling.project.workspace_loader import load_workspace_config


BOUNDARY = '''from vibeflow.targets.python.sdk import node

@node(id="perf.boundary", node_type="vibeflow.type.terminal", contract={})
class Boundary:
    def run_pure(self, inputs, params):
        return {}
'''


def chain(names, inner="perf.boundary"):
    return {
        "max_steps": len(names) + 1,
        "nodes": [{"id": name, "display_name": name, "description": "Run " + name,
                   "definition_id": "perf.boundary" if name in (names[0], names[-1]) else inner}
                  for name in names],
        "edges": [route(a, b) for a, b in zip(names, names[1:])],
    }


def test_node_frame_preserves_positional_global_config():
    from vibeflow.targets.python.runtime import NodeFrame

    args = ("step", "demo.step", None, (), (), {}, (), (), False, "", None, "implemented",
            "unconstrained", 8, "", None, {}, None, None, False, "", "", "", {}, "immediate",
            {"batch_size": 64})
    frame = NodeFrame(*args)
    assert frame.invocation_params() == {"_global": {"batch_size": 64}}
    assert frame.async_dispatch == "thread"
    assert NodeFrame(*args, async_dispatch="inline").async_dispatch == "inline"


def test_long_chain_and_back_edge(tmp_path):
    app = workspace(tmp_path, BOUNDARY)
    names = [f"step{i:04}" for i in range(1204)]
    pipeline = chain(names)
    path = app / "configs/long.jsonc"
    args = ["validate", "--workspace", tmp_path / "vibeflow_config.jsonc", "--config", path, "--json"]
    write(path, {"rulesets": [], "pipeline": pipeline})
    cli(tmp_path, *args)
    pipeline["edges"].append(route(names[-2], names[1]))
    write(path, {"rulesets": [], "pipeline": pipeline})
    failed = cli(tmp_path, *args, success=False)
    assert "GRAPH.CYCLE.FORBIDDEN" in {item["code"] for item in findings(failed)}


def test_first_mandatory_merge_determines_join_warning(tmp_path):
    app = workspace(tmp_path, BOUNDARY)
    names = ["start", "left", "right", "merge", "later", "end"]
    pipeline = chain(names)
    pipeline["edges"] = [route("start", "left"), route("start", "right"),
                         route("left", "merge"), route("right", "merge"),
                         route("merge", "later"), route("later", "end")]
    pipeline["nodes"][4]["join_policy"] = "all"

    def mainline():
        config = write(app / "configs/join.jsonc", {"rulesets": ["vibeflow.workflow"], "pipeline": pipeline})
        result = cli(tmp_path, "validate", "--workspace", tmp_path / "vibeflow_config.jsonc",
                     "--config", config, "--json")
        return [item for item in json.loads(result.stdout)["warnings"]
                if item["code"].startswith("GRAPH.MAINLINE.")]

    warning, = mainline()
    assert warning["details"]["mainline_path"] == ["start", "left", "merge", "later", "end"]
    pipeline["nodes"][3]["join_policy"] = "all"
    assert not mainline()


def test_duplicate_rule_keeps_pairs_and_group_details(tmp_path):
    app = workspace(tmp_path, BOUNDARY)
    names = ["a", "b", "c", "d", "z"]
    pipeline = chain(names)

    def warnings(rulesets):
        config = write(app / "configs/duplicates.jsonc", {"rulesets": rulesets, "pipeline": pipeline})
        result = cli(tmp_path, "validate", "--workspace", tmp_path / "vibeflow_config.jsonc",
                     "--config", config, "--json")
        return [item for item in json.loads(result.stdout)["warnings"]
                if item["code"] == "GRAPH.SMELL.DUPLICATE_LOGIC"]

    pairs = list(combinations(names, 2))
    for index in (1, 2):
        pipeline["nodes"][index]["similar_to"] = {
            "node": "a", "relationship": "copy", "reason": "Deliberately repeated boundary"}
    reported = warnings(["vibeflow.workflow"])
    assert [tuple(item["details"]["nodes"]) for item in reported] == [
        pair for pair in pairs if pair[1] not in ("b", "c")]
    for item in reported:
        assert item["details"]["duplicate_group"] == names
        assert item["object_id"] == ",".join(item["details"]["nodes"])
    assert not warnings([])


WORKER = '''
@node(id="perf.worker", node_type="vibeflow.type.process", rulesets=[], DISPATCH
      contract={"requires":[{"type":"raw","display_name":"Raw","cardinality":"exactly_one"}],
                "provides":[{"key":"result","type":"result","display_name":"Result"}],
                "input_semantics":{"raw":["Callback"]},"output_semantics":{"result":["Result"]}})
class Worker:
    def run_pure(self, inputs, params):
        return {"result": inputs["raw"]["value"]["invoke"]()}
'''
SCHEMAS = '''from vibeflow.targets.python.sdk import Plugin, data_schema
plugin = Plugin(id="perf.schemas", resources=[data_schema(type_key=k, schema={}) for k in ("raw", "result")])
'''


@pytest.fixture(scope="module", params=["thread", "inline", "pool"])
def async_workflow(tmp_path_factory, request):
    mode = request.param
    return build_worker(tmp_path_factory.mktemp(mode), mode, SCHEMAS)


def build_worker(root, mode, plugin):
    dispatch = "" if mode == "thread" else f'async_dispatch="{mode}",'
    app = workspace(root, BOUNDARY + WORKER.replace("DISPATCH", dispatch), plugin=plugin)
    pipeline = chain(["start", "worker", "end"], "perf.worker")
    pipeline.update(entry_mode="async",
                    inputs=[{"key": "raw", "type": "raw", "display_name": "Raw", "required": True}],
                    outputs=[{"type": "result", "as": "out", "display_name": "Result", "cardinality": "exactly_one"}])
    config = write(app / "configs/async.jsonc", {"rulesets": [], "pipeline": pipeline,
                   "plugins": [{"source": {"kind": "file", "ref": "plugins/example/plugin.py"}}]})
    work = root / "vibeflow_config.jsonc"
    cli(root, "build", "--workspace", work, "--config", config, "--out-dir", root / "bundle")
    return mode, work, config, load_bundle(root / "bundle")


@async_case
async def test_trace_and_hook_share_one_output_scan(tmp_path):
    plugin = '''from vibeflow.targets.python.sdk import Plugin, data_schema, lifecycle
class Observer:
    def after_node(self, node, definition, summary):
        if node == "worker":
            keys = summary["result"]["keys"]
            assert keys == ["a", "b"]
            keys.clear()
            print("observed worker keys")

@lifecycle(id="perf.observe", type="runtime", rulesets=[])
def observer(context):
    return Observer()

plugin = Plugin(id="perf.schemas", resources=[observer, data_schema(type_key="raw", schema={}),
                                             data_schema(type_key="result", schema={})])
'''
    _, _, _, bundle = build_worker(tmp_path, "inline", plugin)

    class Payload(dict):
        scans = 0

        def keys(self):
            self.scans += 1
            return super().keys()

    for options in ({}, {"summary_keys": False}, {"trace": "off"}):
        data = Payload(b=1, a=2)
        result = await bundle.run_async({"raw": {"invoke": lambda: data}}, run_root=tmp_path,
                                        runtime_options=options)
        assert data.scans == 1
        assert "observed worker keys" in (result.run_dir / "business.log").read_text(encoding="utf-8")
        if options.get("trace") != "off":
            events = (result.run_dir / "runtime_trace.jsonl").read_text(encoding="utf-8").splitlines()
            event = next(e for e in map(json.loads, events) if e["kind"] == "node" and e["node"] == "worker")
            assert event["output_summary"]["result"].get("keys") == (["a", "b"] if not options else None)


@async_case
async def test_dispatch_and_summary_policy(tmp_path, async_workflow):
    mode, work, config, bundle = async_workflow
    caller = get_ident()

    def probe():
        return {"same_thread": get_ident() == caller}

    initial = {"raw": {"invoke": probe}}
    for compact in (False, True):
        options = {"summary_keys": False} if compact else {}
        for result in (
            await run_workspace_checked_async(config, workspace=load_workspace_config(work),
                                              run_root=tmp_path, initial=initial, runtime_options=options),
            await bundle.run_async(initial, run_root=tmp_path, runtime_options=options),
        ):
            assert result.public_outputs == {"out": {"same_thread": mode == "inline"}}
            inputs = json.loads((result.run_dir / "input_summary.json").read_text(encoding="utf-8"))
            assert inputs["raw"].get("keys") == (None if compact else ["invoke"])
            events = (result.run_dir / "runtime_trace.jsonl").read_text(encoding="utf-8").splitlines()
            worker = next(e for e in map(json.loads, events) if e["kind"] == "node" and e["node"] == "worker")
            summary = worker["output_summary"]["result"]
            assert summary["size"] == 1
            assert summary.get("keys") == (None if compact else ["same_thread"])

    class LazyMapping(dict):
        def keys(self):
            raise RuntimeError("enumerating this payload is expensive")

    payload = LazyMapping(large=1)
    runtime = bundle.create_runtime(run_dir=tmp_path / "boundary", runtime_options={"trace": "boundary"})
    result = await runtime.run_async({"raw": {"invoke": lambda: payload}})
    assert result.public_outputs()["out"] is payload
    if mode == "pool":
        await check_cancellation(bundle, tmp_path / "cancelled")


async def check_cancellation(bundle, directory):
    runtime = bundle.create_runtime(run_dir=directory)
    loop = asyncio.get_running_loop()
    entered, release, finished = asyncio.Event(), Event(), Event()

    def block():
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(10)
        finished.set()
        return {}

    with runtime.session():
        task = asyncio.create_task(runtime.run_async({"raw": {"invoke": block}}))
        try:
            await asyncio.wait_for(entered.wait(), 10)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert finished.is_set()
    assert json.loads((directory / "status.json").read_text(encoding="utf-8"))["state"] == "failed"
    assert (await runtime.run_async({"raw": {"invoke": dict}})).public_outputs() == {"out": {}}
