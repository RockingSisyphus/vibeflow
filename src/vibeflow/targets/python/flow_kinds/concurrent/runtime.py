"""Invocation-local management for the task calls in a linked Nodeset."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from inspect import isawaitable

from vibeflow.coordination.async_support import cancel_once, finish_cleanup
from vibeflow.targets.python.runtime.errors import is_cancellation


@dataclass
class _Task:
    finished: asyncio.Future
    stop: object = None
    cancellation_requested: bool = False


class TaskControl:
    """Wait for settled outcomes and request cooperative cancellation by call ID."""

    def __init__(self, scope):
        self.__scope = scope

    async def wait(self, name, timeout_ms=None):
        return await self.wait_any((name,), timeout_ms)

    async def wait_any(self, names, timeout_ms=None):
        scope = self.__scope
        scope.require_active()
        futures = [scope.tasks[name].finished for name in names]
        if not futures:
            raise ValueError("wait_any requires at least one task")
        if timeout_ms is not None and (type(timeout_ms) not in (int, float)
                or not 0 <= timeout_ms <= 2_147_483_647):
            raise ValueError("timeout_ms must be between 0 and 2147483647")
        done, _ = await asyncio.wait(futures, timeout=None if timeout_ms is None else timeout_ms / 1000,
                                     return_when=asyncio.FIRST_COMPLETED)
        return next((dict(future.result()) for future in futures if future in done), None)

    def cancel(self, name):
        self.__scope.require_active()
        return self.__scope.cancel(name)

    def status(self, name):
        self.__scope.require_active()
        task = self.__scope.tasks[name]
        if task.finished.done():
            return task.finished.result()["state"]
        if task.cancellation_requested:
            return "stopping"
        return "running" if task.stop is not None else "pending"


class _Scope:
    def __init__(self, names, callback):
        self.loop = asyncio.get_running_loop()
        self.tasks = {name: _Task(self.loop.create_future()) for name in names}
        self.callback = callback
        self.active = False
        self.result = None

    def require_active(self):
        if not self.active or asyncio.get_running_loop() is not self.loop:
            raise RuntimeError("the task manager is no longer active in this invocation")

    def contains(self, name):
        return name in self.tasks

    def skipped(self, name):
        task = self.tasks.get(name)
        return task is not None and task.cancellation_requested and task.finished.done()

    def cancel(self, name):
        task = self.tasks[name]
        if task.finished.done() or task.cancellation_requested:
            return False
        task.cancellation_requested = True
        if task.stop is not None:
            task.stop("managed task cancelled")
        else:
            task.finished.set_result({"id": name, "state": "cancelled"})
        return True

    async def run_call(self, name, invoke, stop):
        task = self.tasks[name]
        if task.finished.done():
            return {}
        task.stop = stop
        outcome = {"id": name, "state": "cancelled"}
        outputs = {}
        try:
            returned = await invoke()
            if not task.cancellation_requested:
                outputs = returned
                outcome = {"id": name, "state": "succeeded", "outputs": dict(outputs)}
        except (asyncio.CancelledError, Exception) as error:
            if not task.cancellation_requested and isinstance(error, asyncio.CancelledError):
                raise
            if (not task.cancellation_requested or not is_cancellation(error)
                    or getattr(error, "cleanup_errors", ()) or getattr(error, "execution_errors", ())):
                outcome = {"id": name, "state": "failed", "error": error}
        finally:
            task.stop = None
        task.finished.set_result(outcome)
        return outputs

    async def manage(self, parent):
        self.active = True
        try:
            result = self.callback(TaskControl(self))
            if isawaitable(result):
                result = await result
            if not isinstance(result, Mapping):
                raise ValueError("Concurrent manage_tasks must return an object")
            return dict(result)
        except (asyncio.CancelledError, Exception) as error:
            if parent.aborted:
                parent.record_error(error, cleanup=True)
            elif not isinstance(error, asyncio.CancelledError):
                parent.fail(error)
            raise
        finally:
            self.active = False

    async def run_child(self, invoke, parent):
        body = asyncio.create_task(invoke())
        manager = asyncio.create_task(self.manage(parent))
        try:
            done, _ = await asyncio.wait((body, manager), return_when=asyncio.FIRST_COMPLETED)
            if manager in done:
                manager.result()
            outputs = await asyncio.shield(body)
            if any(not task.finished.done() for task in self.tasks.values()):
                raise RuntimeError("Concurrent Nodeset exited without settling all declared tasks")
            self.result = await asyncio.shield(manager)
            parent.throw_if_aborted()
            return outputs
        except Exception as error:
            if not parent.aborted:
                parent.fail(error)
            raise
        finally:
            for name in self.tasks:
                self.cancel(name)
            if not body.done() and parent.aborted:
                cancel_once(body)
            if not manager.done():
                cancel_once(manager)
            await finish_cleanup(asyncio.gather(body, manager, return_exceptions=True))


def execute_group(context):
    callback = context.options.get("manage_tasks")
    if not callable(callback):
        context.fail("Concurrent options must contain a manage_tasks callback")
    scope = _Scope(context.binding["tasks"], callback)
    body = yield from context.run_child(context.inputs, supervisor=scope)
    return {"body": body, "result": scope.result}
