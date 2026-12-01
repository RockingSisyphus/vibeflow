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
