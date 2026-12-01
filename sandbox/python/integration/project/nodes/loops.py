"""Loop Nodes defined by this sandbox."""
from vibeflow.targets.python.sdk import node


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
    id='sandbox.loop.worker_a',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Worker A Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [],
        'provides': [
            {'key': 'worker.a', 'type': 'worker.a', 'display_name': 'Worker A Result'},
        ],
        'input_semantics': {},
        'output_semantics': {
            'worker.a': ['Worker A Result'],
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
class WorkerALoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'worker.a', 'as': 'worker.a'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}


@node(
    id='sandbox.loop.worker_b',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Worker B Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [],
        'provides': [
            {'key': 'worker.b', 'type': 'worker.b', 'display_name': 'Worker B Result'},
        ],
        'input_semantics': {},
        'output_semantics': {
            'worker.b': ['Worker B Result'],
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
class WorkerBLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'worker.b', 'as': 'worker.b'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}


@node(
    id='sandbox.loop.worker_c',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Worker C Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [],
        'provides': [
            {'key': 'worker.c', 'type': 'worker.c', 'display_name': 'Worker C Result'},
        ],
        'input_semantics': {},
        'output_semantics': {
            'worker.c': ['Worker C Result'],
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
class WorkerCLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'worker.c', 'as': 'worker.c'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}


@node(
    id='sandbox.loop.worker_d',
    node_type='vibeflow.type.loop',
    link_adapter=True,
    display_name='Worker D Loop',
    description='Prepare the settings for the linked loop body.',
    contract={
        'requires': [],
        'provides': [
            {'key': 'worker.d', 'type': 'worker.d', 'display_name': 'Worker D Result'},
        ],
        'input_semantics': {},
        'output_semantics': {
            'worker.d': ['Worker D Result'],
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
class WorkerDLoop:
    def run_pure(self, inputs, params):
        return {key: value for key, value in params["settings"].items() if key != "outputs"}

    def link_inputs(self, inputs, params):
        return {key: value["value"] for key, value in inputs.items()}

    def link_outputs(self, values, params):
        mapping = params["settings"].get("outputs", [{'from': 'worker.d', 'as': 'worker.d'}])
        return {entry["as"]: values[entry["from"]] for entry in mapping}
