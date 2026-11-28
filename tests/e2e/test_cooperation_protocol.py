from tests.e2e.async_cases import async_case
import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import pytest
from vibeflow.coordination import CoordinationError, WorkflowClient, WorkflowServer
from vibeflow.targets.python.sdk import CancellationSignal
from .support import ROOT, command, write


@contextmanager
def _delay_first_send(upstream):
    held, release = Event(), Event()

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/send" and json.loads(body)["payload"] == {"sequence": 1}:
                held.set()
                if not release.wait(4):
                    self.send_error(504)
                    return
            request = Request(upstream + self.path, data=body, headers={"Content-Type": "application/json"})
            try:
                response = urlopen(request, timeout=4)
            except HTTPError as error:
                response = error
            with response:
                forwarded = response.read()
                self.send_response(response.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(forwarded)))
                self.end_headers()
                self.wfile.write(forwarded)

    with ThreadingHTTPServer(("127.0.0.1", 0), Proxy) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", held, release
        finally:
            release.set()
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("cancel_first_flush", [False, True])
@async_case
async def test_concurrent_flush_and_finish_keep_sends_in_order(cancel_first_flush):
    with WorkflowServer() as server, _delay_first_send(server.url) as (proxy, held, release):
        sender = await WorkflowClient.open(proxy)
        receiver = await WorkflowClient.open(server.url)
        flushing = finishing = None
        try:
            sender.send(receiver.id, "updates", {"sequence": 1})
            flushing = asyncio.create_task(sender.flush())
            assert await asyncio.to_thread(held.wait, 3)
            if cancel_first_flush:
                flushing.cancel()
            sender.send(receiver.id, "updates", {"sequence": 2})
            finishing = asyncio.create_task(sender.finish())
            with pytest.raises(CoordinationError) as inbox:
                await receiver.receive("updates", timeout=.15)
            assert inbox.value.code == "VF_WAIT_TIMEOUT"
            with pytest.raises(CoordinationError) as unfinished:
                await receiver.wait(sender.id, timeout=0)
            assert unfinished.value.code == "VF_WAIT_TIMEOUT"
        finally:
            release.set()
            if flushing is not None:
                result, = await asyncio.gather(flushing, return_exceptions=True)
            if finishing is not None:
                await finishing
            else:
                await sender.finish()
            if flushing is not None:
                if cancel_first_flush:
                    assert isinstance(result, asyncio.CancelledError)
                else:
                    assert result is None
        try:
            messages = [await receiver.receive("updates", timeout=2) for _ in range(2)]
            assert [message["payload"]["sequence"] for message in messages] == [1, 2]
            assert (await receiver.wait(sender.id, timeout=0))["state"] == "succeeded"
        finally:
            await receiver.finish()

@async_case
async def test_early_messages_ids_and_repeatable_terminal_results():
    with WorkflowServer() as server:
        a, b = (await WorkflowClient.open(server.url), await WorkflowClient.open(server.url))
        try:
            assert a.id != b.id
            a.send(b.id, 'requests', {'request': 42, 'reply_to': a.id})
            await a.flush()
            message = await b.receive('requests', timeout=2)
            assert message == {'sender': a.id, 'port': 'requests', 'payload': {'request': 42, 'reply_to': a.id}}
            await b.finish(outputs={'answer': 84})
            assert (await a.wait(b.id, timeout=2))['outputs'] == {'answer': 84}
            assert (await a.wait(b.id, timeout=2))['state'] == 'succeeded'
            with pytest.raises(CoordinationError, match=b.id):
                await a.kill(b.id + 'stale', timeout=1)
        finally:
            await a.finish()
            await b.finish()

@async_case
async def test_cancel_receive_does_not_stop_peer_and_kill_confirms_exit():
    with WorkflowServer() as server:
        a = await WorkflowClient.open(server.url)
        b = await WorkflowClient.open(server.url, stop=lambda: b.finish(state='cancelled'))
        try:
            signal = CancellationSignal()
            signal.request_stop('cancel local wait')
            with pytest.raises(Exception, match='VF_ABORTED'):
                await a.session().receive({}, signal=signal)
            assert (await a.request('status', {'id': b.id}))['state'] == 'running'
            assert (await a.kill(b.id, timeout=2))['state'] == 'cancelled'
        finally:
            await a.finish()
            await b.finish()


@pytest.mark.parametrize("host", ["python", "node"])
@async_case
async def test_cancelling_a_live_http_receive_preserves_the_next_message(tmp_path, host):
    with WorkflowServer() as server:
        if host == "node":
            module = ROOT / "src/vibeflow/targets/javascript/resources/coordination/workflow_client.mjs"
            app = write(tmp_path / "receive.mjs", f'import {{WorkflowClient}} from {json.dumps(module.as_uri())};\n' + '''
const url = process.argv[2];
const sender = await WorkflowClient.open(url);
const receiver = await WorkflowClient.open(url);
try {
  const controller = new AbortController();
  const wait = receiver.receive("inbox", {signal: controller.signal, timeout: 3})
    .then(() => "received", error => error.name);
  await new Promise(resolve => setTimeout(resolve, 80));
  controller.abort();
  const cancelled = await wait;
  sender.send(receiver.id, "inbox", {value: 11});
  await sender.flush();
  const next = await receiver.receive("inbox", {timeout: 2});
  console.log(JSON.stringify({cancelled, value: next.payload.value}));
} finally {
  await sender.finish();
  await receiver.finish();
}
''')
            result = await asyncio.to_thread(command, "node", app, server.url, cwd=tmp_path, timeout=10)
            assert json.loads(result.stdout) == {"cancelled": "AbortError", "value": 11}
        else:
            sender, receiver = await WorkflowClient.open(server.url), await WorkflowClient.open(server.url)
            try:
                waiting = asyncio.create_task(receiver.receive("inbox", timeout=3))
                await asyncio.sleep(.08)
                waiting.cancel()
                # Send while the previous HTTP poll could still be on the wire.
                sender.send(receiver.id, "inbox", {"value": 11})
                await sender.flush()
                with pytest.raises(asyncio.CancelledError):
                    await waiting
                assert (await receiver.receive("inbox", timeout=2))["payload"] == {"value": 11}
            finally:
                await sender.finish()
                await receiver.finish()


@async_case
async def test_node_and_python_use_the_same_wire_protocol(tmp_path):
    module = Path(__file__).resolve().parents[2] / 'src/vibeflow/targets/javascript/resources/coordination/workflow_client.mjs'
    with WorkflowServer() as server:
        a = await WorkflowClient.open(server.url)
        script = f'\nimport {{WorkflowClient}} from {json.dumps(module.as_uri())};\nconst client=await WorkflowClient.open({json.dumps(server.url)});\ntry {{\n  client.send({json.dumps(a.id)},"requests",{{text:"中文",reply_to:client.id}});\n  const reply=await client.receive("reply",{{timeout:3}});\n  if(reply.payload.answer!==42)throw new Error("wrong reply");\n  await client.finish({{outputs:reply.payload}});\n}} finally {{await client.finish();}}\n'
        process = subprocess.Popen(['node', '--input-type=module', '-e', script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            message = await a.receive('requests', timeout=3)
            assert message['payload']['text'] == '中文'
            a.send(message['sender'], 'reply', {'answer': 42})
            await a.flush()
            stdout, stderr = process.communicate(timeout=5)
            assert process.returncode == 0, stdout + stderr
            assert (await a.wait(message['sender'], timeout=2))['outputs'] == {'answer': 42}
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            await a.finish()

@async_case
async def test_unsupported_stop_and_cancelled_wait_preserve_peer_identity():
    with WorkflowServer() as server:
        a, b = (await WorkflowClient.open(server.url), await WorkflowClient.open(server.url))
        try:
            with pytest.raises(CoordinationError) as unsupported:
                await a.kill(b.id, timeout=1)
            assert unsupported.value.code == 'VF_STOP_UNSUPPORTED'
            with pytest.raises(CoordinationError) as timeout:
                await a.wait(b.id, timeout=0.02)
            assert timeout.value.code == 'VF_WAIT_TIMEOUT'
            assert (await a.request('status', {'id': b.id}))['state'] == 'running'
            await b.finish(outputs={'value': 7})
            assert (await a.wait(b.id))['outputs'] == {'value': 7}
        finally:
            await a.finish()
            await b.finish()

@pytest.mark.parametrize('host', ['python', 'node'])
@async_case
async def test_invalid_json_outputs_report_failed_instead_of_leaving_a_running_instance(tmp_path, host):
    with WorkflowServer() as server:
        observer = await WorkflowClient.open(server.url)
        try:
            if host == 'python':
                from vibeflow.coordination.host import run_host
                with pytest.raises(TypeError):
                    await run_host(lambda client: object(), workflow='bad-result', url=server.url)
                identity = next((item['id'] for item in await observer.request('instances', {}) if item['workflow'] == 'bad-result'))
            else:
                module = Path(__file__).resolve().parents[2] / 'src/vibeflow/targets/javascript/resources/coordination/workflow_client.mjs'
                result = subprocess.run(['node', '--input-type=module', '-e', f'\nimport {{WorkflowClient}} from {json.dumps(module.as_uri())};\nconst client=await WorkflowClient.open({json.dumps(server.url)});\nlet rejected=false;\ntry {{await client.finish({{outputs:{{bad:NaN}}}});}}catch(error){{rejected=error instanceof TypeError;}}\nif(!rejected)throw new Error("non-JSON result accepted");\nconsole.log(JSON.stringify({{id:client.id}}));\n'], text=True, capture_output=True, timeout=10)
                assert result.returncode == 0, result.stderr
                identity = json.loads(result.stdout)['id']
            status = await observer.wait(identity, timeout=2)
            assert status['state'] == 'failed'
            assert status['error']['code'] == 'VF_RESULT_NOT_JSON'
        finally:
            await observer.finish()
