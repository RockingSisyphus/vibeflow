import {defineEdgeType, definePlugin} from "@vibeflow/plugin";

const threshold = defineEdgeType({
  id: "math.edge.threshold",
  display_name: "Threshold wire",
  description: "Deliver the scaled value and start subtraction when it clears the limit.",
  config_schema: {type: "object", required: ["limit"], additionalProperties: false, properties: {
    limit: {type: "number"},
    margin: {type: "number"},
    outputs: {type: "array", items: {type: "string"}},
  }},
  config_defaults: {outputs: ["scaled"], margin: 0},
  bind(config) {
    return {
      config: {limit: config.limit + config.margin},
      produces: [
        {fact: "target.input", outputs: config.outputs},
        {fact: "target.trigger", optional: true},
      ],
    };
  },
  runtime: {kind: "file", ref: "handler.mjs", export: "decide"},
  presentation: {data_limit: 2, line: {stroke: "#b41572", width: 4, dash: [3, 2], arrow: "open"}},
});
const observedTransfer = defineEdgeType({
  id: "math.edge.observed_transfer",
  display_name: "Observe scaling",
  description: "Record the transfer attempt even if the target takes no scaled input.",
  produces: [
    {fact: "target.input", outputs: ["scaled"], optional: true},
    {fact: "event.math_edge_observed"},
  ],
  runtime: {kind: "file", ref: "handler.mjs", export: "observe"},
  presentation: {line: {stroke: "#625f55", width: 1.5, dash: [4, 4], arrow: "open"}},
});
export const plugin = definePlugin({id: "math.edge_limits", resources: [threshold, observedTransfer]});
