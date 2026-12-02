"""Report actual invocation completion; hosts retain their own lifetime."""
import inspect
from .client import WorkflowClient
from .protocol import error_record
from .async_support import is_cancellation


async def run_host(run, *, workflow=None, stop=None, url=None, identifier=None, entry=None):
    client = (await WorkflowClient.open(url,identifier=identifier,workflow=workflow,stop=stop,entry=entry)
              if url is not None else await WorkflowClient.from_environment(workflow=workflow,stop=stop,entry=entry))
    try:
        outputs=run(client)
        if inspect.isawaitable(outputs):outputs=await outputs
    except BaseException as error:
        state='cancelled' if is_cancellation(error) else 'failed'
        try:await client.finish(state=state,error=error_record(error))
        except BaseException as delivery:error.add_note(f'coordination completion could not be delivered: {delivery}')
        raise
    await client.finish(outputs=outputs)
    return outputs
