"""Loop Nodes defined by this sandbox."""
from vibeflow.targets.python.sdk import node


@node(
    id='sandbox.loop.object_accumulation',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Object Accumulation Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [
            {'type': 'object.box', 'cardinality': 'exactly_one', 'display_name': 'object.box'},
            {'type': 'object.counter', 'cardinality': 'exactly_one', 'display_name': 'object.counter'},
        ],
        'provides': [
            {'key': 'object.box_after', 'type': 'object.box_after', 'display_name': 'object.box_after'},
            {'key': 'object.counter_after', 'type': 'object.counter_after', 'display_name': 'object.counter_after'},
            {'key': 'object.snapshot', 'type': 'object.snapshot', 'display_name': 'object.snapshot'},
            {'key': 'object.metadata', 'type': 'object.metadata', 'display_name': 'object.metadata'},
            {'key': 'object.value', 'type': 'object.value', 'display_name': 'object.value'},
            {'key': 'object.done', 'type': 'object.done', 'display_name': 'object.done'},
            {'key': 'object.history', 'type': 'object.history', 'display_name': 'object.history'},
            {'key': 'object.metadata_history', 'type': 'object.metadata_history', 'display_name': 'object.metadata_history'},
            {'key': 'loop.iterations', 'type': 'loop.iterations', 'display_name': 'loop.iterations'},
        ],
        'input_semantics': {
            'object.box': ['object.box'],
            'object.counter': ['object.counter'],
        },
        'output_semantics': {
            'object.box_after': ['object.box_after'],
            'object.counter_after': ['object.counter_after'],
            'object.snapshot': ['object.snapshot'],
            'object.metadata': ['object.metadata'],
            'object.value': ['object.value'],
            'object.done': ['object.done'],
            'object.history': ['object.history'],
            'object.metadata_history': ['object.metadata_history'],
            'loop.iterations': ['loop.iterations'],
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
class ObjectAccumulationLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'object.box_after', 'as': 'object.box_after'}, {'from': 'object.counter_after', 'as': 'object.counter_after'}, {'from': 'object.snapshot', 'as': 'object.snapshot'}, {'from': 'object.metadata', 'as': 'object.metadata'}, {'from': 'object.value', 'as': 'object.value'}, {'from': 'object.done', 'as': 'object.done'}, {'from': 'object.history', 'as': 'object.history'}, {'from': 'object.metadata_history', 'as': 'object.metadata_history'}, {'from': 'loop.iterations', 'as': 'loop.iterations'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}
