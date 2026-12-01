from __future__ import annotations

from typing import Mapping

from vibeflow.core.contracts import CARDINALITY_ALL, CARDINALITY_EXACTLY_ONE, CARDINALITY_OPTIONAL_ONE, DataEnvelope
from vibeflow.targets.python.runtime.errors import PipelineRuntimeError
from vibeflow.targets.python.runtime.planning import NodeFrame
from vibeflow.targets.python.runtime.types import _RuntimeState

class RuntimeOutputMixin:
    def _publish_outputs(
        self,
        frame: NodeFrame,
        outputs: Mapping[str, object],
        transfers: set[str],
        state: _RuntimeState,
    ) -> None:
        providers_by_key = {provider.key: provider for provider in frame.provides}
        envelopes = []
        for key, value in outputs.items():
            provider = providers_by_key.get(str(key))
            if provider is None:
                continue
            envelope = DataEnvelope(key=provider.key, type=provider.type, value=value, source_node=frame.id)
            envelopes.append(envelope)
            self._record_pipeline_output_candidate(envelope, state)
        for target in transfers:
            required_types = set(self._frames[target].require_types)
            for envelope in envelopes:
                if envelope.type not in required_types:
                    continue
                identity = (envelope.key, envelope.type, envelope.source_node)
                inbox = state.inboxes[target]
                inbox[:] = [item for item in inbox if (item.key, item.type, item.source_node) != identity]
                inbox.append(envelope)

    def _record_pipeline_output_candidate(self, envelope: DataEnvelope, state: _RuntimeState) -> None:
        if any(output.type == envelope.type for output in self._plan.block.outputs):
            candidates = state.output_candidates[envelope.type]
            identity = (envelope.key, envelope.type, envelope.source_node)
            for index, item in enumerate(candidates):
                if (item.key, item.type, item.source_node) == identity:
                    candidates[index] = envelope
                    break
            else:
                candidates.append(envelope)

    def _finalize_pipeline_outputs(self, state: _RuntimeState) -> None:
        for output in self._plan.block.outputs:
            matches = sorted(state.output_candidates.get(output.type, ()),
                key=lambda item: self._plan.order.index(item.source_node) if item.source_node in self._plan.order else -1)
            if self._plan.block.single_call:
                matches = [item for item in matches if item.key == output.as_key]
            if output.cardinality == CARDINALITY_EXACTLY_ONE:
                if len(matches) != 1:
                    raise PipelineRuntimeError(f"pipeline output type '{output.type}' expected exactly one value, got {len(matches)}")
                state.result.set_output(output.as_key, matches[0])
            elif output.cardinality == CARDINALITY_OPTIONAL_ONE:
                if len(matches) > 1:
                    raise PipelineRuntimeError(f"pipeline output type '{output.type}' expected at most one value, got {len(matches)}")
                if matches:
                    state.result.set_output(output.as_key, matches[0])
            elif output.cardinality == CARDINALITY_ALL:
                state.result.set_output(output.as_key, tuple(matches))

    def _mark_node_run(self, node_name: str) -> None:
        self._node_runs[node_name] = self._node_runs.get(node_name, 0) + 1
        self.trace.record_node_run(node_name, self._node_runs[node_name])


__all__ = ["RuntimeOutputMixin"]
