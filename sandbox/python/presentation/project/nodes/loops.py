"""Loop Nodes defined by this sandbox."""
from vibeflow.targets.python.sdk import node


@node(
    id='sandbox.loop.presentation',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Presentation Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [],
        'provides': [],
        'input_semantics': {},
        'output_semantics': {},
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
class PresentationLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [])
        return {entry["as"]: values[entry["from"]] for entry in mapping}
