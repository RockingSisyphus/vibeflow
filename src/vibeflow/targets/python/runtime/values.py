from __future__ import annotations

from typing import Mapping

from vibeflow.core.contracts import PipelineInputSpec

class _InitialValues(dict):
    """Internal envelope transport; public inputs stay ordinary mappings."""
    def __init__(self):
        super().__init__()
        self.multiple = {}


def _nodeset_inputs_to_initial(inputs: Mapping[str, object], graph_inputs: tuple[PipelineInputSpec, ...]) -> dict[str, object]:
    initial = _InitialValues()
    input_items = list(_iter_input_items(inputs))
    for provider in graph_inputs:
        matches=[item for item in input_items if isinstance(item,Mapping) and item.get('type')==provider.type]
        if matches:
            initial[provider.key]=matches[0].get('value')
            initial.multiple[provider.key]=[item.get('value') for item in matches]
    return initial


def _iter_input_items(inputs: Mapping[str, object]):
    for value in inputs.values():
        if isinstance(value, list):
            yield from value
        else:
            yield value
