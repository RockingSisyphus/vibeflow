// Loop Nodes defined by this sandbox.
import {defineNode} from "@vibeflow/plugin";

export const mailbox_loop = defineNode({
  "id": "sandbox.loop.mailbox",
  "node_type": "vibeflow.type.loop",
  "display_name": "Mailbox Loop",
  "description": "Prepare the settings for the linked loop body.",
  "contract": {
    "requires": [
      {
        "type": "app.session",
        "cardinality": "exactly_one",
        "display_name": "Application session"
      }
    ],
    "provides": [],
    "input_semantics": {
      "app.session": [
        "Application session"
      ]
    },
    "output_semantics": {},
    "params_schema": {
      "settings": {
        "type": "object"
      }
    },
    "params_defaults": {
      "settings": {}
    }
  },
  "metadata": {
    "long_lived_endpoint": true
  },
  run(_inputs, params) {
    const {outputs, ...options} = params.settings;
    return options;
  },
  link_inputs(inputs) {
    return Object.fromEntries(Object.entries(inputs).map(([type, input]: [string, any]) => [type, input.value]));
  },
  link_outputs(values, params) {
    const mapping = params.settings.outputs ?? [];
    return Object.fromEntries(mapping.map(item => [item.as, values[item.from]]));
  }
});

export const increment_loop = defineNode({
  "id": "sandbox.loop.increment",
  "node_type": "vibeflow.type.loop",
  "display_name": "Increment Loop",
  "description": "Prepare the settings for the linked loop body.",
  "contract": {
    "requires": [
      {
        "type": "sandbox.loop.value",
        "cardinality": "exactly_one",
        "display_name": "Loop value"
      }
    ],
    "provides": [
      {
        "key": "result",
        "type": "sandbox.loop.result",
        "display_name": "Loop result"
      },
      {
        "key": "iterations",
        "type": "sandbox.loop.iterations",
        "display_name": "Iterations"
      }
    ],
    "input_semantics": {
      "sandbox.loop.value": [
        "Loop value"
      ]
    },
    "output_semantics": {
      "result": [
        "Loop result"
      ],
      "iterations": [
        "Iterations"
      ]
    },
    "params_schema": {
      "settings": {
        "type": "object"
      }
    },
    "params_defaults": {
      "settings": {}
    }
  },
  run(_inputs, params) {
    const {outputs, ...options} = params.settings;
    return options;
  },
  link_inputs(inputs) {
    return Object.fromEntries(Object.entries(inputs).map(([type, input]: [string, any]) => [type, input.value]));
  },
  link_outputs(values, params) {
    const mapping = params.settings.outputs ?? [{from: 'result', as: 'result'}, {from: 'iterations', as: 'iterations'}];
    return Object.fromEntries(mapping.map(item => [item.as, values[item.from]]));
  }
});

export const until_done_loop = defineNode({
  "id": "sandbox.loop.until_done",
  "node_type": "vibeflow.type.loop",
  "display_name": "Until Done Loop",
  "description": "Prepare the settings for the linked loop body.",
  "contract": {
    "requires": [
      {
        "type": "sandbox.loop.value",
        "cardinality": "exactly_one",
        "display_name": "Loop value"
      }
    ],
    "provides": [
      {
        "key": "result",
        "type": "sandbox.loop.result",
        "display_name": "Loop result"
      }
    ],
    "input_semantics": {
      "sandbox.loop.value": [
        "Loop value"
      ]
    },
    "output_semantics": {
      "result": [
        "Loop result"
      ]
    },
    "params_schema": {
      "settings": {
        "type": "object"
      }
    },
    "params_defaults": {
      "settings": {}
    }
  },
  run(_inputs, params) {
    const {outputs, ...options} = params.settings;
    return options;
  },
  link_inputs(inputs) {
    return Object.fromEntries(Object.entries(inputs).map(([type, input]: [string, any]) => [type, input.value]));
  },
  link_outputs(values, params) {
    const mapping = params.settings.outputs ?? [{from: 'result', as: 'result'}];
    return Object.fromEntries(mapping.map(item => [item.as, values[item.from]]));
  }
});

export const until_done_history_loop = defineNode({
  "id": "sandbox.loop.until_done_history",
  "node_type": "vibeflow.type.loop",
  "display_name": "Until Done History Loop",
  "description": "Prepare the settings for the linked loop body.",
  "contract": {
    "requires": [
      {
        "type": "sandbox.loop.value",
        "cardinality": "exactly_one",
        "display_name": "Loop value"
      }
    ],
    "provides": [
      {
        "key": "result",
        "type": "sandbox.loop.result",
        "display_name": "Loop result"
      },
      {
        "key": "history",
        "type": "sandbox.loop.history",
        "display_name": "Loop history"
      },
      {
        "key": "iterations",
        "type": "sandbox.loop.iterations",
        "display_name": "Iterations"
      }
    ],
    "input_semantics": {
      "sandbox.loop.value": [
        "Loop value"
      ]
    },
    "output_semantics": {
      "result": [
        "Loop result"
      ],
      "history": [
        "Loop history"
      ],
      "iterations": [
        "Iterations"
      ]
    },
    "params_schema": {
      "settings": {
        "type": "object"
      }
    },
    "params_defaults": {
      "settings": {}
    }
  },
  run(_inputs, params) {
    const {outputs, ...options} = params.settings;
    return options;
  },
  link_inputs(inputs) {
    return Object.fromEntries(Object.entries(inputs).map(([type, input]: [string, any]) => [type, input.value]));
  },
  link_outputs(values, params) {
    const mapping = params.settings.outputs ?? [{from: 'result', as: 'result'}, {from: 'history', as: 'history'}, {from: 'iterations', as: 'iterations'}];
    return Object.fromEntries(mapping.map(item => [item.as, values[item.from]]));
  }
});
