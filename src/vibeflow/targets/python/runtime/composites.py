"""Run native Nodesets and linked calls under Target-owned lifecycles."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from copy import deepcopy
import time
from types import GeneratorType
from typing import TYPE_CHECKING

from vibeflow.core.contracts import RunResult
from vibeflow.targets.python.runtime.completion import drive_immediate, drive_suspended, immediate
from vibeflow.targets.python.runtime.errors import DelegateCliExit, PipelineRuntimeError, preserve_failure
from vibeflow.targets.python.runtime.helpers import elapsed_ms
from vibeflow.targets.python.runtime.summaries import summarize_mapping
from vibeflow.targets.python.runtime.values import _InitialValues, _nodeset_inputs_to_initial
from vibeflow.targets.python.sdk.composites import CompositeContext, _ChildRequest

if TYPE_CHECKING:
    from vibeflow.targets.python.runtime.engine import PipelineRuntime
    from vibeflow.targets.python.runtime.planning import NodeFrame


class RuntimeCompositeMixin:
    def _run_composite(self, frame: NodeFrame, inputs: Mapping[str, object]) -> Mapping[str, object]:
        call = _CompositeInvocation(self, frame, inputs)
        return drive_immediate(call.lifecycle(
            self._call_runtime_plugins, self._execute_pure_outputs, _execute_child_sync,
        ))

    async def _run_composite_async(self, frame: NodeFrame, inputs: Mapping[str, object]) -> Mapping[str, object]:
        call = _CompositeInvocation(self, frame, inputs)
        return await drive_suspended(call.lifecycle(
            self._call_runtime_plugins_async, self._execute_pure_outputs_async,
            _execute_child_async,
        ))

    def _composite_runtime(self, frame: NodeFrame) -> PipelineRuntime:
        runtime = self._composite_runtimes.get(frame.id)
        if runtime is None:
            runtime = type(self)._from_plan(self, frame.subplan)
            self._composite_runtimes[frame.id] = runtime
        runtime._signal = self._signal
        runtime._plugin_registry = self._plugin_registry
        runtime._runtime_plugins = self._runtime_plugins
        runtime._hook_plan = self._hook_plan
        return runtime


def _execute_child_sync(child, values, supervisor):
    if supervisor is not None:
        raise PipelineRuntimeError("supervised linked calls require async execution")
    return child.run(values)


async def _execute_child_async(child, values, supervisor):
    if supervisor is None:
        return await child.run_async(values)
    child._assert_entry_mode("async")
    return await supervisor.run_child(
        lambda: child._run_observed_async(values, supervisor=supervisor), child._signal)


class _CompositeInvocation:
    def __init__(self, runtime, frame, inputs):
        self.runtime = runtime
        self.frame = frame
        self.inputs = inputs
        self.started = time.perf_counter()
        self.subject = (frame.id, frame.definition_id)
        self.path = (frame.id,)
        if frame.subplan is None:
            raise PipelineRuntimeError(f"node '{frame.id}' has no child execution plan")

    def lifecycle(self, hook, execute, execute_child):
        frame = self.frame
        linked = bool(frame.link_kind)
        kind = "link" if linked else "nodeset"
        hook_kind = "node" if linked else "nodeset"
        try:
            self.runtime._record_runtime_event(kind + "_enter", *self.subject, boundary=True)
            if self.runtime._hook_plan.for_hook("before_" + hook_kind):
                before = (summarize_mapping(self.inputs),) if linked else ()
                yield hook("before_" + hook_kind, *self.subject, *before)
            if linked:
                outputs = yield from self._linked(execute, execute_child)
            else:
                initial = _nodeset_inputs_to_initial(self.inputs, frame.subplan.block.inputs)
                result = yield from self._run_child(execute_child, initial, self.path)
                outputs = _nodeset_outputs(frame, result)
            self.runtime._mark_node_run(frame.id)
            if linked:
                summary = self.runtime._record_node_output(
                    "link_exit", *self.subject, outputs=outputs, elapsed_ms=elapsed_ms(self.started), boundary=True)
                if summary is not None:
                    yield hook("after_node", *self.subject, summary)
            else:
                self.runtime._record_runtime_event(
                    "nodeset_exit", *self.subject, outputs=outputs, elapsed_ms=elapsed_ms(self.started), boundary=True)
                if self.runtime._hook_plan.for_hook("after_nodeset"):
                    yield hook("after_nodeset", *self.subject)
            return outputs
        except Exception as error:
            self.runtime._record_failure_event(
                kind + "_failed", *self.subject, failure=str(error),
                elapsed_ms=elapsed_ms(self.started), error=error, boundary=True,
            )
            yield hook(hook_kind + "_failed", *self.subject, str(error), primary=error)
            raise

    def _linked(self, execute, execute_child):
        frame = self.frame
        strategy = frame.composite_strategy
        options = None
        if strategy is not None:
            options = yield execute(frame, self.inputs, validate=False)
            if not isinstance(options, Mapping):
                raise PipelineRuntimeError(f"node '{frame.id}' must return an object containing composite options")
        mapped = immediate(frame.node.link_inputs(self.inputs, frame.invocation_params()))
        if not isinstance(mapped, Mapping):
            raise PipelineRuntimeError(f"node '{frame.id}'.link_inputs must return an object")
        mapped = dict(mapped)
        if strategy is None:
            values = yield from self._run_linked_child(execute_child, mapped)
        else:
            context = CompositeContext(
                binding=deepcopy(frame.composite_options), options=options, inputs=mapped,
                child_input_keys=frame.subplan.block.link_inputs.keys, trace=self._trace,
            )
            values = yield from self._run_strategy(strategy(context), execute_child)
            if not isinstance(values, Mapping):
                raise PipelineRuntimeError("linked FlowKind runtime must return an object for link_outputs")
        outputs = immediate(frame.node.link_outputs(values, frame.invocation_params()))
        return self.runtime._validate_outputs(frame, outputs)

    def _run_strategy(self, steps, execute_child):
        if not isinstance(steps, GeneratorType):
            immediate(steps)
            raise PipelineRuntimeError("linked FlowKind runtime must return a synchronous generator")
        try:
            request = next(steps)
            while True:
                if not isinstance(request, _ChildRequest):
                    immediate(request)
                    raise PipelineRuntimeError("linked FlowKind runtime must yield child requests using run_child")
                outputs = yield from self._run_linked_child(
                    execute_child, request.inputs, request.segment, supervisor=request.supervisor)
                request = steps.send(outputs)
        except StopIteration as done:
            return done.value
        except BaseException as error:
            with preserve_failure(error):
                steps.close()
            raise

    def _run_linked_child(self, execute_child, values, segment=None, *, supervisor=None):
        if not isinstance(values, Mapping):
            raise PipelineRuntimeError("linked child inputs must be an object")
        initial = values
        multiple = self.frame.subplan.block.link_inputs.multiple
        if multiple:
            initial = _InitialValues()
            initial.update(values)
            for key in multiple:
                if key not in values:
                    continue
                items = values[key]
                if not isinstance(items, list):
                    raise PipelineRuntimeError(f"linked Node input '{key}' must be an array")
                initial.multiple[key] = items
        path = self.path if segment is None else (*self.path, segment)
        result = yield from self._run_child(execute_child, initial, path, supervisor=supervisor)
        return result.public_outputs()

    def _run_child(self, execute_child, initial, path, *, supervisor=None):
        self.runtime._signal.throw_if_aborted()
        with self._child_trace(path) as child:
            return (yield execute_child(child, initial, supervisor))

    def _trace(self, kind, details=None, *, boundary=False, segment=None):
        path = self.path if segment is None else (*self.path, segment)
        self.runtime._record_runtime_event(
            kind, *self.subject, details=details, boundary=boundary, path=self.runtime._trace_event_path(path),
        )

    @contextmanager
    def _child_trace(self, path):
        runtime = self.runtime
        child = runtime._composite_runtime(self.frame)
        qualified = runtime._trace_event_path(path)
        previous = child._trace_sink, child._trace_path_prefix, child._flow_scopes
        child._trace_sink, child._trace_path_prefix, child._flow_scopes = runtime._trace_sink, qualified, runtime._flow_scopes
        try:
            yield child
        except (Exception, DelegateCliExit) as error:
            with preserve_failure(error):
                runtime.trace.merge_child(path, child.trace)
            raise
        else:
            runtime.trace.merge_child(path, child.trace)
        finally:
            child._trace_sink, child._trace_path_prefix, child._flow_scopes = previous


def _nodeset_outputs(frame: NodeFrame, result: RunResult) -> dict[str, object]:
    aliases = {output.type: output.as_key for output in frame.subplan.block.outputs}
    values = result.public_outputs()
    outputs = {}
    for provider in frame.provides:
        try:
            outputs[provider.key] = values[aliases.get(provider.type, provider.type)]
        except KeyError as error:
            raise PipelineRuntimeError(
                f"nodeset instance '{frame.id}' provides type '{provider.type}' "
                f"for key '{provider.key}', but the nodeset body did not produce it"
            ) from error
    return outputs
