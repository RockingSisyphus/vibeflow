"""Shared execution semantics for Nodeset and Loop calls."""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
import time
from typing import TYPE_CHECKING

from vibeflow.core.contracts import RunResult
from vibeflow.targets.python.runtime.errors import DelegateCliExit, PipelineRuntimeError, preserve_failure
from vibeflow.targets.python.runtime.helpers import elapsed_ms
from vibeflow.targets.python.runtime.summaries import summarize_mapping
from vibeflow.targets.python.runtime.values import (
    _initial_loop_values, _loop_body_initial, _loop_outputs, _loop_should_stop,
    _nodeset_inputs_to_initial, _public_result_value, _update_loop_values,
)

if TYPE_CHECKING:
    from vibeflow.targets.python.runtime.engine import PipelineRuntime
    from vibeflow.targets.python.runtime.planning import NodeFrame


class RuntimeCompositeMixin:
    def _run_composite(self, frame: NodeFrame, inputs: Mapping[str, object]) -> Mapping[str, object]:
        call = _CompositeCall(self, frame, inputs)
        self._call_runtime_plugins(*call.enter())
        try:
            for path, initial in call.iterations():
                with call.child_trace(path, initial) as child:
                    result = child.run(initial)
                call.accept(path, result)
            outputs, hook = call.finish()
            self._call_runtime_plugins(*hook)
            return outputs
        except Exception as error:
            self._call_runtime_plugins(*call.fail(error), primary=error)
            raise

    async def _run_composite_async(self, frame: NodeFrame, inputs: Mapping[str, object]) -> Mapping[str, object]:
        call = _CompositeCall(self, frame, inputs)
        await self._call_runtime_plugins_async(*call.enter())
        try:
            for path, initial in call.iterations():
                with call.child_trace(path, initial) as child:
                    result = await child.run_async(initial)
                call.accept(path, result)
            outputs, hook = call.finish()
            await self._call_runtime_plugins_async(*hook)
            return outputs
        except Exception as error:
            await self._call_runtime_plugins_async(*call.fail(error), primary=error)
            raise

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


class _CompositeCall:
    def __init__(self, runtime: PipelineRuntime, frame: NodeFrame, inputs: Mapping[str, object]):
        self.runtime = runtime
        self.frame = frame
        self.inputs = inputs
        self.started = time.perf_counter()
        self.loop = frame.loop_spec if frame.is_loop else None
        self.kind = "loop" if frame.is_loop else "nodeset"
        self.subject = (frame.id, frame.definition_id)
        self.block_name = f"loop:{frame.id}" if self.loop and frame.subplan and not frame.subplan.block_trace_failure else ""
        self.iteration = 0
        self.outputs = {}

    def enter(self):
        if self.loop is None:
            self.runtime._record_runtime_event("nodeset_enter", *self.subject)
            return ("before_nodeset", *self.subject)
        summary = summarize_mapping(self.inputs)
        self.runtime._record_runtime_event("loop_enter", *self.subject, input_summary=summary, details=self.loop.to_dict())
        if self.block_name:
            self.runtime._record_runtime_event("loop_block_enter", *self.subject,
                details={"block": self.block_name, "body": self.loop.body})
        return ("before_node", *self.subject, summary)

    def iterations(self) -> Iterator[tuple[tuple[str, ...], Mapping[str, object]]]:
        frame, spec = self.frame, self.loop
        if frame.subplan is None:
            plan = "body execution plan" if spec is not None else "execution plan"
            raise PipelineRuntimeError(f"{self.kind} node '{frame.id}' has no {plan}")
        if spec is not None:
            self.values = _initial_loop_values(self.inputs, spec.carry)
        self.child = self.runtime._composite_runtime(frame)
        if spec is None:
            yield (frame.id,), _nodeset_inputs_to_initial(self.inputs, frame.subplan.block.inputs)
            return
        while spec.max_iterations is None or self.iteration < spec.max_iterations:
            yield (frame.id, f"iter_{self.iteration}"), _loop_body_initial(self.values, spec.carry)
            if _loop_should_stop(frame, self.values, self.iteration):
                return
        if spec.stop_after or spec.stop_when.source:
            raise PipelineRuntimeError(f"loop node '{frame.id}' exceeded max_iterations={spec.max_iterations}")

    @contextmanager
    def child_trace(self, path, initial):
        runtime, child = self.runtime, self.child
        qualified = runtime._trace_event_path(path)
        if self.loop is not None and runtime.runtime_options.trace == "full":
            runtime.trace.add_event({"kind": "loop_iteration", "node": self.frame.id,
                "type": self.frame.definition_id, "details": {
                    "iteration": self.iteration, "initial_keys": sorted(str(key) for key in initial),
                }}, qualified, runtime._trace_sink)
        previous_sink, previous_prefix = child._trace_sink, child._trace_path_prefix
        child._trace_sink, child._trace_path_prefix = runtime._trace_sink, qualified
        try:
            yield child
        except (Exception, DelegateCliExit) as error:
            with preserve_failure(error):
                runtime.trace.merge_child(path, child.trace)
            raise
        finally:
            child._trace_sink, child._trace_path_prefix = previous_sink, previous_prefix

    def accept(self, path: tuple[str, ...], result: RunResult) -> None:
        if self.loop is None:
            self.outputs = _nodeset_outputs(self.frame, result)
        self.runtime.trace.merge_child(path, self.child.trace)
        if self.loop is not None:
            _update_loop_values(self.values, result, self.loop.carry, self.loop.collect, self.frame.subplan.block.outputs)
            self.iteration += 1
            self.values["loop.iterations"] = self.iteration

    def finish(self):
        runtime = self.runtime
        outputs = self.outputs
        if self.loop is not None:
            outputs = runtime._validate_outputs(self.frame, _loop_outputs(self.frame, self.values), subject="loop node")
        runtime._mark_node_run(self.frame.id)
        summary = summarize_mapping(outputs)
        if self.block_name:
            runtime._record_runtime_event("loop_block_exit", *self.subject,
                output_summary=summary, details={"block": self.block_name})
        runtime._record_runtime_event(self.kind + "_exit", *self.subject, output_summary=summary,
                                      elapsed_ms=elapsed_ms(self.started))
        hook = ("after_node", *self.subject, summary) if self.loop is not None else ("after_nodeset", *self.subject)
        return outputs, hook

    def fail(self, error):
        event = self.kind + "_failed"
        input_details = {"input_summary": summarize_mapping(self.inputs)} if self.loop is not None else {}
        self.runtime._record_failure_event(event, *self.subject, **input_details,
            failure=str(error), elapsed_ms=elapsed_ms(self.started), error=error)
        hook = "node_failed" if self.loop is not None else "nodeset_failed"
        return (hook, *self.subject, str(error))


def _nodeset_outputs(frame: NodeFrame, result: RunResult) -> dict[str, object]:
    aliases = {output.type: output.as_key for output in frame.subplan.block.outputs}
    outputs = {}
    for provider in frame.provides:
        try:
            value = result.get(aliases.get(provider.type, provider.type))
        except KeyError as error:
            raise PipelineRuntimeError(
                f"nodeset instance '{frame.id}' provides type '{provider.type}' "
                f"for key '{provider.key}', but the nodeset body did not produce it"
            ) from error
        outputs[provider.key] = _public_result_value(value)
    return outputs
