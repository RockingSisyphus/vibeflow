from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Mapping

from vibeflow.targets.python.runtime.block_observation import execute_graph
from vibeflow.core.contracts import RunResult
from vibeflow.targets.python.runtime.planning import ExecutionPlan, build_execution_plan
from vibeflow.core.flow import GraphConfig
from vibeflow.targets.python.project.plugins import PluginRegistry, plugin_lifetime
from vibeflow.targets.python.project.registry import NodeRegistry
from vibeflow.targets.python.runtime.errors import preserve_failure
from vibeflow.targets.python.runtime.options import RuntimeOptions, runtime_hook_plan, runtime_options as normalize_runtime_options
from vibeflow.targets.python.runtime.trace import RuntimeTrace, RuntimeTraceSink

from vibeflow.targets.python.runtime.composites import RuntimeCompositeMixin
from vibeflow.targets.python.runtime.node_mixin import RuntimeNodeMixin
from vibeflow.targets.python.runtime.output_mixin import RuntimeOutputMixin
from vibeflow.targets.python.runtime.trace_mixin import RuntimeTraceMixin
from vibeflow.targets.python.runtime.execution_lock_mixin import RuntimeExecutionLockMixin
from vibeflow.targets.python.runtime.support.contract_mixin import RuntimeContractMixin
from vibeflow.targets.python.runtime.types import _RuntimeState
from .async_execution import AsyncPipelineRuntime
from .run_execution import RunExecution
from vibeflow.targets.python.runtime.observation import RunObservation, observe_run
from vibeflow.targets.python.runtime.run_resources import RuntimeResources
from vibeflow.targets.python.sdk.loading import source_paths

_call_signal = ContextVar("vibeflow_call_signal", default=None)


class PipelineRuntime(
    AsyncPipelineRuntime, RuntimeContractMixin,
    RuntimeCompositeMixin, RuntimeNodeMixin, RuntimeOutputMixin, RuntimeTraceMixin, RuntimeExecutionLockMixin,
):
    def __init__(
        self,
        graph: GraphConfig,
        *,
        registry: NodeRegistry,
        plugin_registry: PluginRegistry | None = None,
        run_dir: str | Path | None = None,
        node_config_overrides: Mapping[str, Mapping[str, object]] | None = None,
        global_config: Mapping[str, Any] | None = None,
        runtime_options: RuntimeOptions | Mapping[str, object] | None = None,
        delegate_cli: bool = False,
        workflow_session: object | None = None,
        workflow_instance_id: str | None = None,
        entry: str | None = None,
        _execution_plan: ExecutionPlan | None = None,
        _resources: RuntimeResources | None = None,
    ) -> None:
        self.runtime_options = normalize_runtime_options(runtime_options)
        self.delegate_cli = bool(delegate_cli)
        self.registry = registry
        self._resources = _resources
        self._instances_bound = _resources is None
        self._set_plugins(plugin_registry)
        if _execution_plan is None:
            _execution_plan = build_execution_plan(
                graph, registry=registry,
                node_config_overrides=node_config_overrides, global_config=global_config,
                runtime_options=self.runtime_options, plugin_registry=plugin_registry,
                entry=entry, instantiate=self._instances_bound,
            )
        self._plan = _execution_plan
        self.graph = _execution_plan.graph
        self.trace = RuntimeTrace(retain_details=self.runtime_options.trace != "off")
        self._node_runs: dict[str, int] = {name: 0 for name in self._plan.order}
        self._frames = self._plan.frames
        self._composite_runtimes: dict[str, PipelineRuntime] = {}
        self._run_dir = Path(run_dir) if run_dir is not None else Path("runs") / "vibeflow"
        self._trace_sink: RuntimeTraceSink | None = None
        self._trace_path_prefix: tuple[str, ...] = ()
        self._workflow_session = workflow_session
        from vibeflow.core.workflows.identity import WorkflowIdentity
        self.workflow = WorkflowIdentity(workflow_instance_id) if workflow_instance_id is not None else WorkflowIdentity()
        from .lifecycle import CancellationSignal
        self._signal = CancellationSignal()
        self._owns_run = True
        self._flow_scopes = None
        self._has_run = False
        self._session_observer = None
        self._reset_execution_lock_state()

    @classmethod
    def _from_plan(cls, parent: "PipelineRuntime", plan: ExecutionPlan) -> "PipelineRuntime":
        runtime = cls.__new__(cls)
        runtime.graph = plan.graph
        runtime.registry = parent.registry
        runtime._plugin_registry = parent._plugin_registry
        runtime._runtime_plugins = parent._runtime_plugins
        runtime._hook_plan = parent._hook_plan
        runtime._resources = None
        runtime._plan = plan
        runtime.trace = RuntimeTrace(retain_details=parent.runtime_options.trace != "off")
        runtime._node_runs = {name: 0 for name in plan.order}
        runtime._frames = plan.frames
        runtime._composite_runtimes = {}
        runtime._run_dir = parent._run_dir
        runtime._trace_sink = parent._trace_sink
        runtime._trace_path_prefix = parent._trace_path_prefix
        runtime.runtime_options = parent.runtime_options
        runtime.delegate_cli = parent.delegate_cli
        runtime._workflow_session = parent._workflow_session
        runtime.workflow = parent.workflow
        runtime._signal = parent._signal
        runtime._owns_run = False
        runtime._flow_scopes = None
        runtime._reset_execution_lock_state()
        return runtime

    def request_stop(self, reason=None):
        """Request cooperative cancellation; run() returns only after actual cleanup."""
        self._signal.request_stop(reason)

    @property
    def _signal(self):
        scope = _call_signal.get()
        return scope[1] if scope is not None and scope[0] is self else self._base_signal

    @_signal.setter
    def _signal(self, signal):
        self._base_signal = signal

    @contextmanager
    def _with_call_signal(self, signal):
        token = _call_signal.set((self, signal))
        try:
            yield
        finally:
            _call_signal.reset(token)

    @property
    def entry_mode(self):
        return self._plan.workflow_plan.entry_mode

    @property
    def output_specs(self):
        return self._plan.block.outputs

    def run(self, initial: Mapping[str, Any] | None = None, *, signal=None) -> RunResult:
        self._assert_entry_mode("sync")
        if not self._owns_run:
            return self._run_observed(initial)
        with self._observe_invocation(signal):
            return self._run_observed(initial)

    @contextmanager
    def _runtime_plugin_scope(self):
        resources = self._resources if self._owns_run else None
        if resources is None:
            yield
            return
        with source_paths(resources.source_roots):
            plugins = resources.create_plugins(None)
            with plugin_lifetime(plugins, signal=self._signal), self._active_plugins(plugins):
                self._assert_entry_mode("sync")
                yield

    def _set_plugins(self, plugins):
        self._plugin_registry = plugins
        self._runtime_plugins = plugins.runtime_plugins() if plugins is not None else ()
        self._hook_plan = runtime_hook_plan(self._runtime_plugins, self.runtime_options)

    @contextmanager
    def _active_plugins(self, plugins):
        from .preparation import bind_node_instances

        resources = self._resources
        self._set_plugins(plugins)
        try:
            if resources.plugins_ready is not None:
                resources.plugins_ready(plugins)
            if not self._instances_bound:
                self._plan = resources.bind_nodes(lambda: bind_node_instances(self._plan, self.registry))
                self._frames = self._plan.frames
                self._instances_bound = True
            yield
        finally:
            self._set_plugins(None)
            self._composite_runtimes.clear()

    @contextmanager
    def session(self):
        """Share logs and heartbeat across sequential calls. Each call owns its plugins."""
        if not self._owns_run or self._session_observer is not None or self._trace_sink is not None:
            raise RuntimeError("runtime session requires an idle root runtime")
        options = self.runtime_options
        with RunObservation(self._run_dir, interval=options.status_interval, status_file=options.status_file).scope() as observer:
            self._session_observer = observer
            try:
                yield self
            finally:
                self._session_observer = None

    @contextmanager
    def _observe_invocation(self, parent_signal):
        session = self._session_observer
        if session is not None:
            if self._trace_sink is not None or session.result["status"] == "failed":
                raise RuntimeError("runtime session requires sequential calls and stops on failure")
            session.update_info([])
        if self._has_run:
            from .lifecycle import CancellationSignal
            self._signal = CancellationSignal()
        self._has_run = True
        scope = session.activate() if session is not None else observe_run(self._run_dir, self.runtime_options)
        with scope as observer:
            observer.transition("running")
            unsubscribe = self._signal.subscribe(lambda reason: observer.transition("stopping"))
            unlink = parent_signal.subscribe(self.request_stop) if parent_signal is not None else None
            try:
                self._signal.throw_if_aborted()
                yield
                self._signal.raise_callback_errors()
            except BaseException as failure:
                if session is not None:
                    with preserve_failure(failure):
                        session.transition("failed", str(failure) or type(failure).__name__)
                with preserve_failure(failure):
                    self._signal.raise_callback_errors()
                raise
            finally:
                unsubscribe()
                if unlink is not None:
                    unlink()

    def _run_observed(self, initial: Mapping[str, Any] | None = None) -> RunResult:
        with RunExecution(self, initial) as run:
            self._begin_execution_lease()
            run.lease_started = True
            with self._runtime_plugin_scope():
                try:
                    run.start()
                    if self._owns_run:
                        if self._hook_plan.before_run:
                            self._call_runtime_plugins("before_run", dict(run.inputs))
                        self._signal.throw_if_aborted()
                    execute_graph(self, run.state)
                    run.publish_outputs()
                    if self._owns_run and self._hook_plan.after_run:
                        self._call_runtime_plugins("after_run", *run.after_run_args())
                except BaseException as error:
                    failure = run.record_error(error)
                    if failure is not None:
                        with preserve_failure(failure):
                            if args := run.failure_hook_args():
                                self._call_runtime_plugins("run_failed", *args, primary=failure)
                        if failure is error:
                            raise
                        raise failure
        return run.result

    def _assert_entry_mode(self, mode):
        from .lifecycle import NodeContractError
        if self.entry_mode != mode:
            raise NodeContractError("VF_ENTRY_MODE_MISMATCH", f"{self.entry_mode} workflow requires {'run_async' if self.entry_mode == 'async' else 'run'}()")
        if mode == "sync":
            from vibeflow.core.workflows.coordination import synchronous_violation
            for block in self._plan.workflow_plan.blocks:
                for call in block.nodes:
                    problem = synchronous_violation(call.completion)
                    if problem:
                        raise NodeContractError("VF_ENTRY_MODE_SUSPEND_IN_SYNC", f"{call.id}: {problem}")
            for descriptor in self._resources.descriptors if self._resources is not None else ():
                if any(item.completion == 'suspend' for item in descriptor.implementations):
                    raise NodeContractError("VF_ENTRY_MODE_PLUGIN_SUSPEND_IN_SYNC", "sync workflow declares asynchronous runtime lifecycle")
            import inspect
            for plugin in self._runtime_plugins:
                if any(inspect.iscoroutinefunction(getattr(plugin, name, None)) for name in (*self._hook_plan.__dataclass_fields__, "dispose")):
                    raise NodeContractError("VF_ENTRY_MODE_PLUGIN_SUSPEND_IN_SYNC", "sync workflow has asynchronous runtime lifecycle")

    def _reset_run_state(self) -> None:
        self.trace = RuntimeTrace(trace_path=str(self._trace_file_path()), retain_details=self.runtime_options.trace != "off")
        self._node_runs = {name: 0 for name in self._plan.order}

    def _trace_file_path(self) -> Path:
        if self._trace_sink is not None:
            return self._trace_sink.path
        return self._run_dir / "runtime_trace.jsonl"

    def _condition_values(self, node_name: str, outputs: Mapping[str, object], state: _RuntimeState) -> dict[str, object]:
        values = dict(outputs)
        for value in state.last_inputs.get(node_name, {}).values():
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, Mapping):
                        values[str(item.get("key", ""))] = item.get("value")
            elif isinstance(value, Mapping):
                values[str(value.get("key", ""))] = value.get("value")
        return values
__all__ = ["PipelineRuntime"]
