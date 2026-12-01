"""Public input and node-call contract handling for the Python runtime."""

from __future__ import annotations

from typing import Any, Mapping

from vibeflow.core.contracts import (
    CARDINALITY_ALL,
    CARDINALITY_EXACTLY_ONE,
    CARDINALITY_OPTIONAL_ONE,
    DataEnvelope,
    RunResult,
)
from vibeflow.targets.python.runtime.errors import PipelineRuntimeError
from vibeflow.targets.python.runtime.planning import NodeFrame
from vibeflow.targets.python.runtime.types import _RuntimeState


class RuntimeContractMixin:
    def _validate_public_inputs(self, initial: Mapping[str, Any]) -> None:
        """Apply the canonical closed input contract before running nodes."""
        known_keys = {input_spec.key for input_spec in self._plan.block.inputs}
        for key in initial:
            if key not in known_keys:
                raise PipelineRuntimeError(
                    f"unknown workflow input '{key}'"
                )
        for input_spec in self._plan.block.inputs:
            if input_spec.required and input_spec.key not in initial:
                raise PipelineRuntimeError(
                    f"required workflow input '{input_spec.key}' is missing"
                )

    def _new_state(self, initial: Mapping[str, Any]) -> _RuntimeState:
        state = _RuntimeState(inboxes={name: [] for name in self._frames}, result=RunResult())
        input_envelopes = []
        for provider in self._plan.block.inputs:
            if provider.key not in initial:
                continue
            values=getattr(initial,'multiple',{}).get(provider.key)
            if values is None:
                values = [initial[provider.key]]
            input_envelopes.extend(DataEnvelope(key=provider.key,type=provider.type,value=value,source_node='pipeline.input') for value in values)
        for node_name in self._plan.input_targets:
            frame = self._frames[node_name]
            accepted = {requirement.type for requirement in frame.requires}
            state.inboxes[node_name].extend(
                envelope
                for envelope in input_envelopes
                if envelope.type in accepted
            )
        return state

    def _resolve_inputs(
        self,
        frame: NodeFrame,
        state: _RuntimeState,
    ) -> dict[str, object]:
        inputs: dict[str, object] = {}
        for requirement in frame.requires:
            matches = [
                envelope
                for envelope in state.inboxes[frame.id]
                if envelope.type == requirement.type
            ]
            matches.sort(key=lambda item: self._plan.order.index(item.source_node) if item.source_node in self._plan.order else -1)
            self._record_type_resolution(frame, requirement, matches)
            if requirement.cardinality == CARDINALITY_EXACTLY_ONE:
                if len(matches) != 1:
                    raise PipelineRuntimeError(
                        f"node '{frame.id}' requires type "
                        f"'{requirement.type}' exactly once, got {len(matches)}"
                    )
                inputs[requirement.type] = matches[0].to_input()
            elif requirement.cardinality == CARDINALITY_OPTIONAL_ONE:
                if len(matches) > 1:
                    raise PipelineRuntimeError(
                        f"node '{frame.id}' requires type "
                        f"'{requirement.type}' at most once, got {len(matches)}"
                    )
                inputs[requirement.type] = (
                    matches[0].to_input() if matches else None
                )
            elif requirement.cardinality == CARDINALITY_ALL:
                inputs[requirement.type] = [
                    envelope.to_input()
                    for envelope in matches
                ]
            else:
                raise PipelineRuntimeError(
                    f"node '{frame.id}' has invalid cardinality "
                    f"'{requirement.cardinality}'"
                )
        return inputs


__all__ = ["RuntimeContractMixin"]
