"""Loop Nodes defined by this sandbox."""
from vibeflow.targets.python.sdk import node


@node(
    id='sandbox.loop.formula',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Formula Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [
            {'type': 'math.value', 'cardinality': 'exactly_one', 'display_name': 'math.value'},
            {'type': 'math.counter', 'cardinality': 'exactly_one', 'display_name': 'math.counter'},
        ],
        'provides': [
            {'key': 'loop_result', 'type': 'math.loop_result', 'display_name': 'loop_result'},
            {'key': 'history', 'type': 'math.history', 'display_name': 'history'},
            {'key': 'iterations', 'type': 'math.iterations', 'display_name': 'iterations'},
        ],
        'input_semantics': {
            'math.value': ['math.value'],
            'math.counter': ['math.counter'],
        },
        'output_semantics': {
            'loop_result': ['loop_result'],
            'history': ['history'],
            'iterations': ['iterations'],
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
class FormulaLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'loop_result', 'as': 'loop_result'}, {'from': 'history', 'as': 'history'}, {'from': 'iterations', 'as': 'iterations'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}
