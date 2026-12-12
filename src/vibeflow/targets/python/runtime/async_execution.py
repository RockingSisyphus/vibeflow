"""Native asynchronous engine."""
from __future__ import annotations

from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any, Mapping

from vibeflow.coordination.async_support import finish_cleanup, owned_thread
from vibeflow.targets.python.runtime.block_observation import execute_graph_async
from vibeflow.core.contracts import RunResult
from vibeflow.targets.python.runtime.errors import PipelineRuntimeError
from vibeflow.targets.python.project.plugins import create_plugins_async, plugin_lifetime_async
from vibeflow.targets.python.sdk.loading import source_paths
from .completion import suspended
from .errors import preserve_failure
from .run_execution import RunExecution

# One lazy executor per root invocation. Child graphs inherit its context.
_workers = ContextVar("vibeflow_workers")


class _Workers:
    def __init__(self):
        self.pool = None

    def executor(self):
        if self.pool is None:
            from concurrent.futures import ThreadPoolExecutor
            self.pool = ThreadPoolExecutor(thread_name_prefix="vibeflow-worker")
        return self.pool


@asynccontextmanager
async def _worker_scope():
    workers = _Workers()
    token = _workers.set(workers)
    primary = None
    try:
        yield
    except BaseException as error:
        primary = error
        raise
    finally:
        _workers.reset(token)
        if workers.pool is not None:
            with preserve_failure(primary):
                await finish_cleanup(owned_thread(workers.pool.shutdown, name="vibeflow-worker-shutdown"))


class AsyncPipelineRuntime:
    def _worker_pool(self):
        return _workers.get().executor()

    async def run_async(self, initial: Mapping[str, Any] | None = None, *, signal=None) -> RunResult:
        self._assert_entry_mode("async")
        if not self._owns_run:
            return await self._run_observed_async(initial)
        with self._observe_invocation(signal):
            return await self._run_observed_async(initial)

    @asynccontextmanager
    async def _runtime_plugin_scope_async(self):
        resources = self._resources if self._owns_run else None
        if resources is None:
            yield
            return
        with source_paths(resources.source_roots):
            plugins = await create_plugins_async(resources.create_plugins)
            async with plugin_lifetime_async(plugins, signal=self._signal):
                with self._active_plugins(plugins):
                    yield

    async def _call_runtime_plugins_async(self, hook, *args, primary=None):
        for name, method in self._hook_plan.for_hook(hook):
            with preserve_failure(primary):
                await self._call_runtime_plugin_async(name, method, hook, args)

    async def _call_runtime_plugin_async(self, name, method, hook, args):
        try:
            value = method(*args)
            if self._plugin_registry.completion(next(plugin for plugin in self._runtime_plugins if plugin.name == name)) == 'immediate':
                from .completion import immediate
                immediate(value)
            else:
                await suspended(value)
        except Exception as cause:
            raise PipelineRuntimeError(f"runtime plugin '{name}' {hook} failed: {cause}") from cause

    async def _run_observed_async(self, initial: Mapping[str, Any] | None = None, *, supervisor=None) -> RunResult:
        with RunExecution(self, initial) as run:
            await self._begin_execution_lease_async()
            run.lease_started = True
            async with self._runtime_plugin_scope_async():
                try:
                    run.start()
                    if self._owns_run:
                        if self._hook_plan.before_run:
                            await self._call_runtime_plugins_async("before_run", dict(run.inputs))
                        self._signal.throw_if_aborted()
                    if self._owns_run:
                        async with _worker_scope():
                            await execute_graph_async(self, run.state, supervisor=supervisor)
                    else:
                        await execute_graph_async(self, run.state, supervisor=supervisor)
                    run.publish_outputs()
                    if self._owns_run and self._hook_plan.after_run:
                        await self._call_runtime_plugins_async("after_run", *run.after_run_args())
                except BaseException as error:
                    failure = run.record_error(error)
                    if failure is not None:
                        with preserve_failure(failure):
                            if args := run.failure_hook_args():
                                await self._call_runtime_plugins_async("run_failed", *args, primary=failure)
                        if failure is error:
                            raise
                        raise failure
        return run.result
