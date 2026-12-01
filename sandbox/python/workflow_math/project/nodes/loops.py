"""Loop Nodes defined by this sandbox."""
from vibeflow.targets.python.sdk import node


@node(
    id='sandbox.loop.inner_accumulation',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Inner Accumulation Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [
            {'type': 'outer.inner', 'cardinality': 'exactly_one', 'display_name': 'Outer Inner'},
            {'type': 'inner.current', 'cardinality': 'exactly_one', 'display_name': 'Inner Current'},
            {'type': 'total.inner', 'cardinality': 'exactly_one', 'display_name': 'Total Inner'},
        ],
        'provides': [
            {'key': 'outer.inner.loop', 'type': 'outer.inner', 'display_name': 'Outer Inner Loop'},
            {'key': 'total.inner.loop', 'type': 'total.inner', 'display_name': 'Total Inner Loop'},
            {'key': 'inner.iterations', 'type': 'inner.iterations', 'display_name': 'Inner Iterations'},
        ],
        'input_semantics': {
            'outer.inner': ['Outer Inner'],
            'inner.current': ['Inner Current'],
            'total.inner': ['Total Inner'],
        },
        'output_semantics': {
            'outer.inner.loop': ['Outer Inner Loop'],
            'total.inner.loop': ['Total Inner Loop'],
            'inner.iterations': ['Inner Iterations'],
        },
        'params_schema': {
            'settings': {
                'type': 'object',
            },
        },
        'params_defaults': {
            'settings': {},
        },
    },
)
class InnerAccumulationLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'outer.inner.loop', 'as': 'outer.inner.loop'}, {'from': 'total.inner.loop', 'as': 'total.inner.loop'}, {'from': 'inner.iterations', 'as': 'inner.iterations'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}


@node(
    id='sandbox.loop.retry',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Retry Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [
            {'type': 'loop.current', 'cardinality': 'exactly_one', 'display_name': 'Loop Current'},
        ],
        'provides': [
            {'key': 'loop.next', 'type': 'loop.next', 'display_name': 'Loop Next'},
            {'key': 'loop.done', 'type': 'loop.done', 'display_name': 'Loop Done'},
            {'key': 'loop.iterations', 'type': 'loop.iterations', 'display_name': 'Loop Iterations'},
        ],
        'input_semantics': {
            'loop.current': ['Loop Current'],
        },
        'output_semantics': {
            'loop.next': ['Loop Next'],
            'loop.done': ['Loop Done'],
            'loop.iterations': ['Loop Iterations'],
        },
        'params_schema': {
            'settings': {
                'type': 'object',
            },
        },
        'params_defaults': {
            'settings': {},
        },
    },
)
class RetryLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'loop.next', 'as': 'loop.next'}, {'from': 'loop.done', 'as': 'loop.done'}, {'from': 'loop.iterations', 'as': 'loop.iterations'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}


@node(
    id='sandbox.loop.outer_accumulation',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Outer Accumulation Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [
            {'type': 'outer.current', 'cardinality': 'exactly_one', 'display_name': 'Outer Current'},
            {'type': 'total.current', 'cardinality': 'exactly_one', 'display_name': 'Total Current'},
        ],
        'provides': [
            {'key': 'total.final', 'type': 'total.final', 'display_name': 'Total Final'},
            {'key': 'outer.final', 'type': 'outer.final', 'display_name': 'Outer Final'},
            {'key': 'outer.done', 'type': 'outer.done', 'display_name': 'Outer Done'},
            {'key': 'outer.iterations', 'type': 'outer.iterations', 'display_name': 'Outer Iterations'},
            {'key': 'inner.iterations.history', 'type': 'inner.iterations.history', 'display_name': 'Inner Iterations History'},
        ],
        'input_semantics': {
            'outer.current': ['Outer Current'],
            'total.current': ['Total Current'],
        },
        'output_semantics': {
            'total.final': ['Total Final'],
            'outer.final': ['Outer Final'],
            'outer.done': ['Outer Done'],
            'outer.iterations': ['Outer Iterations'],
            'inner.iterations.history': ['Inner Iterations History'],
        },
        'params_schema': {
            'settings': {
                'type': 'object',
            },
        },
        'params_defaults': {
            'settings': {},
        },
    },
)
class OuterAccumulationLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'total.final', 'as': 'total.final'}, {'from': 'outer.final', 'as': 'outer.final'}, {'from': 'outer.done', 'as': 'outer.done'}, {'from': 'outer.iterations', 'as': 'outer.iterations'}, {'from': 'inner.iterations.history', 'as': 'inner.iterations.history'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}
