import {definePlugin} from "@vibeflow/plugin";
import {createRuntime} from "./plugin_support.ts";

export const plugin = definePlugin({
  id: "addition.reporting",
  resources: [],
  runtime: createRuntime,
  config_schema: {type: "object", properties: {label: {type: "string"}}, additionalProperties: false},
  config_defaults: {label: "standard"},
  rulesets: [],
  implementation_files: ["plugin_support.ts"],
});
