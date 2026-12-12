from __future__ import annotations

from typing import Mapping
import json

from vibeflow.core.contracts import DataEnvelope, DataRequirement, RunResult
from vibeflow.targets.python.runtime.errors import PipelineRuntimeError, normalize_delegate_cli_system_exit
from .summaries import summarize_mapping
from .errors import finish_actions, preserve_failure


class RuntimeTraceMixin:
    def _record_type_resolution(self, frame: NodeFrame, requirement: DataRequirement, matches: list[DataEnvelope]) -> None:
        if self.runtime_options.trace == "off":
            return
        self._record_runtime_event(
            "type_resolve",
            frame.id,
            frame.definition_id,
            details={
                "consumer": frame.id,
                "required_type": requirement.type,
                "cardinality": requirement.cardinality,
                "matched_count": len(matches),
                "resolved_source_keys": [match.key for match in matches],
                "source_nodes": [match.source_node for match in matches],
            },
        )

    def _write_trace(self, result: RunResult) -> None:
        payload = self.trace.to_dict()
        result.set("runtime.exec_order", payload["exec_order"])
        result.set("runtime.edge_executions", payload["edge_executions"])
        result.set("runtime.step_count", payload["step_count"])
        result.set("runtime.node_runs", payload["node_runs"])
        result.set("runtime.qualified_exec_order", payload["qualified_exec_order"])
        result.set("runtime.qualified_edge_executions", payload["qualified_edge_executions"])
        result.set("runtime.qualified_node_runs", payload["qualified_node_runs"])
        result.set("runtime.total_step_count", payload["total_step_count"])
        result.set("runtime.stop_reason", payload["stop_reason"])
        result.set("runtime.current_node", payload["current_node"])
        result.set("runtime.exception", payload["exception"])
        result.set("runtime.event_count", payload["event_count"])
        result.set("runtime.trace_path", payload["trace_path"])
        result.set("runtime.events_streamed", payload["events_streamed"])

    def _call_runtime_plugins(self, hook: str, *args, primary=None) -> None:
        methods = self._hook_plan.for_hook(hook)
        if not methods:
            return
        for plugin_name, method in methods:
            with preserve_failure(primary):
                self._call_runtime_plugin(plugin_name, method, hook, args)

    def _call_runtime_plugin(self, plugin_name, method, hook, args):
        try:
            from .completion import immediate
            immediate(method(*args))
        except SystemExit as exc:
            if not self.delegate_cli:
                raise PipelineRuntimeError(
                    f"runtime plugin '{plugin_name}' {hook} attempted SystemExit outside delegate CLI mode"
                ) from exc
            if hook.endswith("_failed"):
                raise PipelineRuntimeError(
                    f"runtime plugin '{plugin_name}' {hook} cannot replace an existing runtime failure with SystemExit"
                ) from exc
            raise normalize_delegate_cli_system_exit(exc, source=f"plugin:{plugin_name}") from exc
        except Exception as exc:
            raise PipelineRuntimeError(f"runtime plugin '{plugin_name}' {hook} failed: {exc}") from exc

    def _record_failure_event(self, kind, node_name, definition_id, *, error, **details):
        self._signal.fail(error)
        with preserve_failure(error):
            self._record_runtime_event(kind, node_name, definition_id, **details)

    def _finish_run_trace(self, state, *, owns_trace_sink, primary):
        actions = [lambda: self._write_trace(state.result)]
        if owns_trace_sink and self._trace_sink is not None:
            sink = self._trace_sink
            actions.extend((lambda: sink.write_summary(self.trace), sink.close))
        try:
            finish_actions(actions, primary=primary)
        finally:
            if owns_trace_sink:
                self._trace_sink = None

    def _record_node_output(self, kind, node_name, definition_id, *, outputs, **event):
        """Return a full summary only when an after_node hook will use it."""
        if not self._hook_plan.after_node:
            self._record_runtime_event(kind, node_name, definition_id, outputs=outputs, **event)
            return None

        summary = summarize_mapping(outputs)
        # The trace is serialized synchronously before the hook gets ownership.
        trace_summary = summary
        if not self.runtime_options.summary_keys:
            trace_summary = {port: {k: v for k, v in item.items() if k != "keys"}
                             for port, item in summary.items()}
        self._record_runtime_event(kind, node_name, definition_id, output_summary=trace_summary, **event)
        return summary

    def _record_runtime_event(
        self,
        kind: str,
        node_name: str,
        definition_id: str,
        *,
        input_summary: Mapping[str, object] | None = None,
        output_summary: Mapping[str, object] | None = None,
        inputs: Mapping[str, object] | None = None,
        outputs: Mapping[str, object] | None = None,
        elapsed_ms: float | None = None,
        failure: str = "",
        details: Mapping[str, object] | None = None,
        boundary: bool = False,
        path: tuple[str, ...] | None = None,
    ) -> None:
        if self.runtime_options.trace == "off":
            return
        if self.runtime_options.trace == "boundary" and not boundary and kind not in {"run_start", "run_end", "business_exit", "nodeset_enter", "nodeset_exit", "nodeset_failed", "node_failed", "planned_stub", "block_enter", "block_exit", "block_failed", "type_resolve", "lock_wait", "lock_acquired", "lock_released"}:
            return
        event: dict[str, object] = {"kind": kind, "node": node_name, "type": definition_id}
        # Filter first. Even a discarded summary can sort millions of keys.
        keys = self.runtime_options.summary_keys
        if input_summary is not None:
            event["input_summary"] = dict(input_summary)
        if output_summary is not None:
            event["output_summary"] = dict(output_summary)
        if inputs is not None:
            event["input_summary"] = summarize_mapping(inputs, include_mapping_keys=keys)
        if outputs is not None:
            event["output_summary"] = summarize_mapping(outputs, include_mapping_keys=keys)
        if elapsed_ms is not None:
            event["elapsed_ms"] = elapsed_ms
        if failure:
            event["failure"] = failure
        if details is not None:
            event["details"] = dict(details)
        self.trace.add_event(event, self._trace_event_path((node_name,)) if path is None else path, self._trace_sink)
        from vibeflow.targets.python.runtime.observation import current_observation
        observer = current_observation()
        if observer is not None:
            log_event = {key: value for key, value in event.items()
                         if key in {"kind", "node", "type", "elapsed_ms"}}
            observer.write_kernel(json.dumps(log_event, ensure_ascii=False, default=str))

    def _record_run_boundary(self, kind: str) -> None:
        if self.runtime_options.trace == "boundary":
            self._record_runtime_event(kind, "pipeline", "pipeline")

    def _trace_event_path(self, path: tuple[str, ...]) -> tuple[str, ...]:
        return (*self._trace_path_prefix, *path)


__all__ = ["RuntimeTraceMixin"]
