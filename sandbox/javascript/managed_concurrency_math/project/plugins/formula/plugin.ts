import {defineDataSchema, definePlugin} from "@vibeflow/plugin";

export const plugin = definePlugin({id: "managed_math.schemas", resources: [
  defineDataSchema({type_key: "problem", schema: {type: "object", required: ["x", "y", "scenario"], properties: {
    x: {type: "integer"}, y: {type: "integer"}, scenario: {type: "string"},
  }}}),
  defineDataSchema({type_key: "method", schema: {type: "string", enum: ["direct", "expanded", "recovery"]}}),
  defineDataSchema({type_key: "group_mode", schema: {type: "string", enum: ["expanded", "managed"]}}),
  ...["direct", "sum_square", "product", "backup_product", "offset_term", "group_result"].map(type_key => defineDataSchema({
    type_key, schema: {type: "integer"},
  })),
  ...["terms", "expanded", "selection", "base_report", "scaled", "result"].map(type_key => defineDataSchema({
    type_key, schema: {type: "object"},
  })),
]});
