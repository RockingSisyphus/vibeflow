from vibeflow.targets.python.sdk import Plugin, data_schema


plugin = Plugin(id="managed_math.schemas", resources=[
    data_schema(type_key="problem", schema={"type": "object", "required": ["x", "y", "scenario"], "properties": {
        "x": {"type": "integer"}, "y": {"type": "integer"}, "scenario": {"type": "string"},
    }}),
    data_schema(type_key="method", schema={"type": "string", "enum": ["direct", "expanded", "recovery"]}),
    data_schema(type_key="group_mode", schema={"type": "string", "enum": ["expanded", "managed"]}),
    *[data_schema(type_key=key, schema={"type": "integer"})
      for key in ("direct", "sum_square", "product", "backup_product", "offset_term", "group_result")],
    *[data_schema(type_key=key, schema={"type": "object"})
      for key in ("terms", "expanded", "selection", "base_report", "scaled", "result")],
])
