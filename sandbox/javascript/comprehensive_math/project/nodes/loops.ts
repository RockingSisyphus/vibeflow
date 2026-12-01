// Loop Nodes defined by this sandbox.
import {defineNode} from "@vibeflow/plugin";

export const formula_loop = defineNode({
  "id": "sandbox.loop.formula",
  "node_type": "vibeflow.type.loop",
  "display_name": "Formula Loop",
  "description": "Prepare the settings for the linked loop body.",
  "contract": {
    "requires": [
      {
        "type": "math.value",
        "cardinality": "exactly_one",
        "display_name": "math.value"
      },
      {
        "type": "math.counter",
        "cardinality": "exactly_one",
        "display_name": "math.counter"
      }
    ],
    "provides": [
      {
        "key": "loop_result",
        "type": "math.loop_result",
        "display_name": "loop_result"
      },
      {
        "key": "history",
        "type": "math.history",
        "display_name": "history"
      },
      {
        "key": "iterations",
        "type": "math.iterations",
        "display_name": "iterations"
      }
    ],
    "input_semantics": {
      "math.value": [
        "math.value"
      ],
      "math.counter": [
        "math.counter"
      ]
    },
    "output_semantics": {
      "loop_result": [
        "loop_result"
      ],
      "history": [
        "history"
      ],
      "iterations": [
        "iterations"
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
    const mapping = params.settings.outputs ?? [{from: 'loop_result', as: 'loop_result'}, {from: 'history', as: 'history'}, {from: 'iterations', as: 'iterations'}];
    return Object.fromEntries(mapping.map(item => [item.as, values[item.from]]));
  }
});
