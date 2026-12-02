"""Target-owned Runtime adapters for HTTP and in-process coordination."""
from functools import partial

from vibeflow.coordination.async_support import owned_thread
from vibeflow.coordination.host import run_host
from .lifecycle import CancellationSignal


def bind_workflow(coordinator, descriptor, runtime_factory):
    def execute(inputs, options):
        runtime=runtime_factory(entry=options.get('entry'),
            workflow_session=options.get('workflow_session'),workflow_instance_id=options['workflow_instance_id'])
        if descriptor['entry_mode']=='sync':
            from .observation import independent_observation
            with independent_observation():
                return runtime.run(inputs, signal=options.get("signal")).public_outputs()
        async def run():
            return (await runtime.run_async(inputs)).public_outputs()
        return run()
    return coordinator.bind(descriptor, execute, sync_signal_factory=CancellationSignal)


async def run_connected(runtime_factory, *, workflow=None, initial=None, entry=None, url=None, identifier=None):
    signal=CancellationSignal()
    async def execute(client):
        runtime=runtime_factory(entry=client.entry if client.entry is not None else entry,
            workflow_session=client.session(),workflow_instance_id=client.id)
        inputs = {**(initial or {}), **client.inputs}
        if runtime.entry_mode == "async":
            result = await runtime.run_async(inputs, signal=signal)
        else:
            result = await owned_thread(partial(runtime.run, inputs, signal=signal),
                name="vibeflow-workflow", on_cancel=signal.request_stop)
        return result.public_outputs()

    return await run_host(execute, workflow=workflow, stop=signal.request_stop, url=url,
                          identifier=identifier, entry=entry)
