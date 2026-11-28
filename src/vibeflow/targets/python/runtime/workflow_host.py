"""Target-owned Runtime adapters for HTTP and in-process coordination."""
from vibeflow.coordination.host import run_host
from .lifecycle import CancellationSignal
from .values import _public_result_value


def bind_workflow(coordinator, descriptor, runtime_factory):
    def execute(inputs, options):
        runtime=runtime_factory(entry=options.get('entry'),
            workflow_session=options.get('workflow_session'),workflow_instance_id=options['workflow_instance_id'])
        if descriptor['entry_mode']=='sync':
            from .observation import independent_observation
            with independent_observation():
                return _public_outputs(runtime, runtime.run(inputs))
        async def run():
            return _public_outputs(runtime, await runtime.run_async(inputs))
        return run()
    return coordinator.bind(descriptor,execute)


async def run_connected(runtime_factory, *, workflow=None, initial=None, entry=None, url=None, identifier=None):
    signal=CancellationSignal()
    async def execute(client):
        runtime=runtime_factory(entry=client.entry if client.entry is not None else entry,
            workflow_session=client.session(),workflow_instance_id=client.id)
        inputs = {**(initial or {}), **client.inputs}
        result = (await runtime.run_async(inputs, signal=signal) if runtime.entry_mode == "async"
                  else runtime.run(inputs, signal=signal))
        return _public_outputs(runtime, result)

    return await run_host(execute, workflow=workflow, stop=signal.request_stop, url=url,
                          identifier=identifier, entry=entry)


def _public_outputs(runtime, result):
    return {spec.as_key: _public_result_value(result.get(spec.as_key))
            for spec in runtime.output_specs if result.exists(spec.as_key)}
