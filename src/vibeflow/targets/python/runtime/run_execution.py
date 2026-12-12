"""Own the outcome, trace and finalizers of a Python graph invocation."""
from __future__ import annotations

from vibeflow.targets.python.runtime.flow_plugins import FlowRunState
from vibeflow.core.contracts import DataEnvelope
from .errors import DelegateCliExit, finish_actions, preserve_failure
from .trace import RuntimeTraceSink


class RunExecution:
    def __init__(self, runtime, initial):
        self.runtime = runtime
        self.inputs = initial or {}
        self.owns_trace = runtime._trace_sink is None
        self.lease_started = False
        self.primary = None

    def __enter__(self):
        runtime = self.runtime
        runtime._reset_run_state()
        self.state = runtime._new_state(self.inputs)
        if self.owns_trace:
            # An unsuccessful __enter__ gets no __exit__. Publish the sink
            # only once it is open so the runtime can be reused after failure.
            sink = RuntimeTraceSink(runtime._trace_file_path())
            sink.open()
            runtime._trace_path_prefix = ()
            runtime._trace_sink = sink
        if runtime._owns_run:
            runtime._flow_scopes = FlowRunState(runtime._record_runtime_event)
        return self

    def __exit__(self, exc_type, exc, traceback):
        runtime = self.runtime
        replacement = None
        try:
            if exc is not None and self.primary is None and not isinstance(exc, DelegateCliExit):
                replacement = self._record_failure(runtime._signal.fail(exc))
            try:
                with preserve_failure(self.primary or exc):
                    if self.lease_started:
                        runtime._end_execution_lease()
                    if exc is None and runtime.trace.stop_reason != "business_exit":
                        self.finish()
            except BaseException as error:
                replacement = self._record_failure(runtime._signal.fail(error))
        finally:
            try:
                if runtime._owns_run and self.primary is not None:
                    failure = runtime.trace.exception
                    finish_actions((
                        lambda: runtime._flow_scopes.report_failure(failure),
                        lambda: runtime._record_runtime_event("run_failed", "pipeline", "pipeline",
                                                               failure=failure, boundary=True),
                    ), primary=self.primary)
                runtime._finish_run_trace(self.state, owns_trace_sink=self.owns_trace, primary=self.primary)
            finally:
                if runtime._owns_run:
                    runtime._flow_scopes = None
        if replacement is not None and replacement is not exc:
            raise replacement

    @property
    def result(self):
        return self.state.result

    def start(self):
        runtime = self.runtime
        runtime._validate_public_inputs(self.inputs)
        runtime._record_run_boundary("run_start")
        if runtime._owns_run:
            runtime._signal.throw_if_aborted()

    def publish_outputs(self):
        runtime = self.runtime
        runtime._signal.throw_if_aborted()
        runtime._finalize_pipeline_outputs(self.state)
        runtime._write_trace(self.result)

    def finish(self):
        runtime = self.runtime
        if runtime._owns_run:
            runtime._signal.raise_callback_errors()
            runtime._signal.throw_if_aborted()
        runtime._record_run_boundary("run_end")
        runtime.trace.stop_reason = runtime.trace.stop_reason or "completed"

    def record_error(self, error):
        runtime = self.runtime
        if isinstance(error, DelegateCliExit):
            try:
                runtime._signal.record_error(error)
                runtime._signal.request_stop("business exit")
            except BaseException as cleanup:
                cleanup.business_exit = {"exit_code": error.exit_code, "source": error.source}
                return self._record_failure(cleanup, force_node_failed=True)
            runtime.trace.stop_reason = "business_exit"
            runtime.trace.exception = ""
            if not self.owns_trace:
                return error
            runtime._record_runtime_event("business_exit", error.source, "delegate_cli",
                                          details={"exit_code": error.exit_code})
            self.result.set_output("cli.exit_code", DataEnvelope(
                key="cli.exit_code", type="cli.exit_code", value=error.exit_code,
                source_node=error.source,
            ))
            runtime._write_trace(self.result)
            return None
        return self._record_failure(runtime._signal.fail(error))

    def _record_failure(self, error, *, force_node_failed=False):
        self.primary = error
        runtime = self.runtime
        trace = runtime.trace
        if force_node_failed or trace.stop_reason in {"completed", "business_exit"}:
            trace.stop_reason = "node_failed"
        else:
            trace.stop_reason = trace.stop_reason or "node_failed"
        with preserve_failure(error):
            trace.exception = str(error)
            runtime._write_trace(self.result)
        return error

    def after_run_args(self):
        return self.result.to_dict(), self.runtime.trace.to_dict()

    def failure_hook_args(self):
        if self.primary is not None and self.runtime._owns_run:
            return (*self.after_run_args(), str(self.primary))
