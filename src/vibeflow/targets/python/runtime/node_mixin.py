"""Leaf execution policy shared by the synchronous and asynchronous engines."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Mapping

from vibeflow.targets.python.project.registry import NodeRegistryError
from vibeflow.targets.python.runtime.errors import PipelineRuntimeError, attach_error, normalize_delegate_cli_system_exit
from vibeflow.targets.python.runtime.helpers import elapsed_ms
from vibeflow.targets.python.runtime.support.planned import load_stub_callable, resolve_stub_module_path, signature_is_run_stub
from vibeflow.targets.python.runtime.summaries import summarize_mapping

if TYPE_CHECKING:
    from vibeflow.targets.python.runtime.planning import NodeFrame


@dataclass(frozen=True)
class _NodeFailure:
    error: Exception
    cause: BaseException | None = None


def _node_result(outcome):
    if isinstance(outcome, _NodeFailure):
        # Raising outside the step generator preserves a business StopIteration.
        if outcome.cause is not None:
            raise outcome.error from outcome.cause
        raise outcome.error
    return outcome


class RuntimeNodeMixin:
    def _execute_frame(self, frame: NodeFrame, inputs: Mapping[str, object]) -> Mapping[str, object]:
        self._signal.throw_if_aborted()
        with self._frame_execution_scope(frame):
            if not frame.is_planned_stub and (frame.is_loop or frame.is_nodeset):
                return self._run_composite(frame, inputs)
            steps = self._leaf_lifecycle(frame, inputs, self._call_runtime_plugins, self._execute_pure_outputs)
            value = None
            try:
                while True:
                    value = steps.send(value)
            except StopIteration as done:
                outcome = done.value
            return _node_result(outcome)

    async def _execute_frame_async(self, frame: NodeFrame, inputs: Mapping[str, object]) -> Mapping[str, object]:
        self._signal.throw_if_aborted()
        async with self._frame_execution_scope_async(frame):
            if not frame.is_planned_stub and (frame.is_loop or frame.is_nodeset):
                return await self._run_composite_async(frame, inputs)
            steps = self._leaf_lifecycle(frame, inputs, self._call_runtime_plugins_async, self._execute_pure_outputs_async)
            try:
                operation = next(steps)
                while True:
                    try:
                        value = await operation
                    except BaseException as error:
                        operation = steps.throw(error)
                    else:
                        operation = steps.send(value)
            except StopIteration as done:
                outcome = done.value
            return _node_result(outcome)

    def _leaf_lifecycle(self, frame, inputs, hook, execute):
        """Run one observation sequence; yield at operations that can suspend."""
        started = time.perf_counter()
        stub = frame.is_planned_stub
        subject = "planned python_stub node" if stub else "node"
        try:
            if not stub and frame.node is None:
                raise PipelineRuntimeError(f"node '{frame.id}' has no bound callable")
            yield hook("before_node", frame.id, frame.definition_id, summarize_mapping(inputs))
            if stub:
                outputs = self._execute_planned_stub_outputs(frame, inputs)
                details = {"stub_module": frame.planned_stub_module, "stub_path": frame.planned_stub_path,
                    "stub_sha256": frame.planned_stub_hash, "input_types": list(inputs), "output_keys": list(outputs)}
            else:
                outputs = yield execute(frame, inputs)
                details = None
            self._mark_node_run(frame.id)
            self._record_runtime_event(
                "planned_stub" if stub else "node", frame.id, frame.definition_id,
                input_summary=summarize_mapping(inputs), output_summary=summarize_mapping(outputs),
                elapsed_ms=elapsed_ms(started), details=details,
            )
            yield hook("after_node", frame.id, frame.definition_id, summarize_mapping(outputs))
            return outputs
        except (SystemExit, Exception) as error:
            failure, cause = error, None
            details = {}
            if isinstance(error, SystemExit):
                failure = self._node_system_exit(frame, subject, error)
                cause = error
            elif not stub and isinstance(error, NodeRegistryError):
                failure = PipelineRuntimeError(str(error))
                cause = error
            if stub or not isinstance(error, NodeRegistryError):
                details["input_summary"] = summarize_mapping(inputs)
            self._record_failure_event(
                "node_failed", frame.id, frame.definition_id, error=failure,
                failure=str(failure), elapsed_ms=elapsed_ms(started), **details,
            )
            yield hook("node_failed", frame.id, frame.definition_id, str(failure), primary=failure)
            return _NodeFailure(failure, cause)

    def _node_system_exit(self, frame, subject, error):
        if not self.delegate_cli:
            return PipelineRuntimeError(f"{subject} '{frame.id}' attempted SystemExit outside delegate CLI mode")
        try:
            exit_signal = normalize_delegate_cli_system_exit(error, source=frame.id, effect_scope=frame.effect_scope)
        except PipelineRuntimeError as failure:
            return failure
        raise exit_signal from error

    def _execute_pure_outputs(self, frame: NodeFrame, inputs: Mapping[str, object]) -> Mapping[str, object]:
        node = frame.node
        if node is None:
            raise PipelineRuntimeError(f"node '{frame.id}' has no bound callable")
        params = frame.invocation_params()
        from .lifecycle import NodeRunContext
        context = NodeRunContext(self, frame) if frame.accepts_context else None
        primary = None
        try:
            outputs = node.run_pure(inputs, params, context) if context else node.run_pure(inputs, params)
            from .completion import immediate
            outputs = immediate(outputs)
        except BaseException as exc:
            primary = exc
            self._signal.fail(exc)
            raise
        finally:
            if context:
                try:
                    context.close()
                except BaseException as cleanup:
                    if primary is None:
                        raise
                    primary.add_note(str(cleanup))
                    attach_error(primary, cleanup)
        self._signal.throw_if_aborted()
        return self._validate_outputs(frame, outputs)

    async def _execute_pure_outputs_async(self, frame, inputs):
        from .lifecycle import NodeRunContext
        from .completion import immediate
        from .async_support import owned_thread, finish_cleanup
        params = frame.invocation_params()
        context = NodeRunContext(self, frame) if frame.accepts_context else None
        primary = None

        def invoke():
            return frame.node.run_pure(inputs, params, context) if context else frame.node.run_pure(inputs, params)
        try:
            if frame.completion == 'suspend':
                outputs = await invoke()
            else:
                outputs = immediate(await owned_thread(invoke, context.signal if context else self._signal,
                                                      name=f"vibeflow-node:{frame.id}", on_error=self._signal.fail))
            self._signal.throw_if_aborted()
            return self._validate_outputs(frame, outputs)
        except BaseException as error:
            primary = error
            import asyncio
            self._signal.fail(error, cleanup=bool(asyncio.current_task().cancelling()))
            raise
        finally:
            if context:
                try:
                    await finish_cleanup(context.close_async())
                except BaseException as cleanup:
                    if primary is None:
                        raise
                    attach_error(primary, cleanup)

    def _execute_planned_stub_outputs(self, frame: NodeFrame, inputs: Mapping[str, object]) -> Mapping[str, object]:
        if not self.runtime_options.allow_planned_stub:
            raise PipelineRuntimeError(f"planned python_stub node '{frame.id}' requires allow_planned_stub")
        if frame.is_nodeset:
            self._assert_planned_stub_nodeset_contract(frame)
        try:
            path = Path(frame.planned_stub_path) if frame.planned_stub_path else resolve_stub_module_path(frame.planned_stub_module, self.graph.project_root)
            run_stub = load_stub_callable(path)
        except Exception as exc:
            raise PipelineRuntimeError(f"planned python_stub '{frame.id}' failed to load stub: {exc}") from exc
        if not signature_is_run_stub(run_stub):
            raise PipelineRuntimeError(f"planned python_stub '{frame.id}' must expose run_stub(inputs, params)")
        outputs = run_stub(dict(inputs), frame.invocation_params())
        return self._validate_outputs(frame, outputs, subject="planned python_stub")

    def _validate_outputs(self, frame: NodeFrame, outputs: object, *, subject: str = "node") -> Mapping[str, object]:
        if not isinstance(outputs, Mapping):
            raise PipelineRuntimeError(f"{subject} '{frame.id}' must return a mapping")
        actual = {str(key) for key in outputs}
        expected = set(frame.provide_keys)
        if actual != expected:
            raise PipelineRuntimeError(f"{subject} '{frame.id}' output keys must exactly match provides: expected {sorted(expected)}, got {sorted(actual)}")
        return {str(key): value for key, value in outputs.items()}

    def _assert_planned_stub_nodeset_contract(self, frame: NodeFrame) -> None:
        nodeset = self.graph.nodeset_types.get(frame.nodeset_type_id)
        if nodeset is None:
            raise PipelineRuntimeError(f"unknown planned python_stub nodeset: {frame.nodeset_type_id}")
        if set(frame.requires) != set(nodeset.requires):
            raise PipelineRuntimeError(f"planned python_stub nodeset instance '{frame.id}' requires must match nodeset '{nodeset.type_key}' requires")
        if set(frame.provides) != set(nodeset.provides):
            raise PipelineRuntimeError(f"planned python_stub nodeset instance '{frame.id}' provides must match nodeset '{nodeset.type_key}' provides")


__all__ = ["RuntimeNodeMixin"]
