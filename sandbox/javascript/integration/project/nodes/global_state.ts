import {defineNode} from "@vibeflow/plugin";

let changes = 0;

export const globalStateCounter = defineNode({
  id: "sandbox.global_state_counter",
  node_type: "vibeflow.type.global_state",
  display_name: "Global State Counter",
  description: "Counts changes to a module-local value and can fail after updating it.",
  contract: {
    provides: [{key: "result", type: "sandbox.math.result", display_name: "Change count"}],
    output_semantics: {result: ["Number of updates to the shared counter."]},
    params_schema: {fail: {type: "boolean"}},
    params_defaults: {fail: false},
  },
  run(_inputs: unknown, params: {fail?: boolean}) {
    changes += 1;
    if (params.fail) throw new Error("sandbox global-state failure after update");
    return {result: changes};
  },
});
