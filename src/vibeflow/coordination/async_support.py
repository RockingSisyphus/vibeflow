"""Own Python work and preserve execution errors through asynchronous cleanup."""
import asyncio
from contextvars import copy_context
from threading import Thread


def cancel_once(task):
    """Request owned-task cancellation without interrupting its async finally again."""
    if not task.cancelling():
        task.cancel()


async def finish_cleanup(awaitable):
    task = asyncio.ensure_future(awaitable)
    cancelled = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            cancelled = cancelled or error
        except BaseException:
            break
    try:
        result = task.result()
    except BaseException as error:
        if cancelled is not None and not isinstance(error, asyncio.CancelledError):
            cancelled.cleanup_errors = [*getattr(cancelled, 'cleanup_errors', ()), error]
            raise cancelled
        raise
    if cancelled is not None:
        raise cancelled
    return result


def is_cancellation(error):
    return isinstance(error, asyncio.CancelledError) or getattr(error, 'code', '') == 'VF_ABORTED'


def attach_error(primary, error, *, cleanup=True):
    """Keep the original exception object; control cancellation is not a new failure."""
    if primary is error:
        return
    if is_cancellation(error):
        for secondary in getattr(error, 'cleanup_errors', ()):
            attach_error(primary, secondary)
        for secondary in getattr(error, 'execution_errors', ()):
            attach_error(primary, secondary, cleanup=False)
        return
    attribute = 'cleanup_errors' if cleanup else 'execution_errors'
    errors = list(getattr(primary, attribute, ()))
    if not any(item is error for name in ('cleanup_errors', 'execution_errors')
               for item in getattr(primary, name, ())):
        errors.append(error)
        setattr(primary, attribute, errors)


async def owned_thread(callback, *, name, on_cancel=None, on_error=None, executor=None):
    """Wait for the callback and join a dedicated thread. Pool owners join at scope exit."""
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    context = copy_context()

    def complete(value, error):
        if error is None:
            future.set_result(value)
        else:
            # asyncio futures cannot carry StopIteration as an exception.
            if isinstance(error, StopIteration):
                failure = RuntimeError("worker raised StopIteration")
                failure.__cause__ = error
                error = failure
            future.set_exception(error)

    def execute():
        try:
            value = context.run(callback)
        except BaseException as error:
            loop.call_soon_threadsafe(complete, None, error)
        else:
            loop.call_soon_threadsafe(complete, value, None)
    thread = submitted = None
    if executor is None:
        thread = Thread(target=execute, name=name)
        thread.start()
    else:
        submitted = executor.submit(execute)
    primary = None
    try:
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError as cancelled:
            if submitted is not None and submitted.cancel():
                # Removed from the queue before execute() could signal completion.
                future.cancel()
            if on_cancel is not None:
                on_cancel()
            try:
                await finish_cleanup(future)
            except BaseException as cleanup:
                if not isinstance(cleanup, asyncio.CancelledError) and getattr(cleanup, 'code', '') != 'VF_ABORTED':
                    raise cleanup from cancelled
                attach_error(cancelled, cleanup)
            raise
    except BaseException as error:
        primary = error
        if on_error is not None:
            on_error(error, cleanup=bool(asyncio.current_task().cancelling()))
        raise
    finally:
        async def join():
            # A worker's thread-local destructors can outlive its callback.
            # Keep the event loop responsive until the actual thread exits.
            while thread.is_alive():
                await asyncio.sleep(.001)
            thread.join(timeout=0)
        try:
            if thread is not None:
                if thread.is_alive():
                    await finish_cleanup(join())
                else:
                    thread.join(timeout=0)
        except BaseException as cleanup:
            if primary is None:
                raise
            attach_error(primary, cleanup)
