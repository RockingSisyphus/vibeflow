"""The runtime option contract shared by the Loop targets."""
from collections.abc import Mapping


def _object(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _items(properties, required):
    return {"type": "array", "items": _object(properties, required)}


_name = {"type": "string", "minLength": 1}
_limit = {"type": "integer", "minimum": 1, "maximum": 9007199254740991}
LOOP_OPTIONS = _object({
    "max_iterations": {**_limit, "type": ["integer", "null"], "default": 1000},
    "stop_after": _limit,
    "stop_when": _object({"from": _name, "equals": {"type": "boolean", "default": True}}, ("from",)),
    "carry": _items({"from": _name, "as": _name, "update": _name}, ("from", "as", "update")),
    "collect": _items({"from": _name, "as": _name, "mode": {"type": "string", "const": "all"}}, ("from", "as")),
})


def validate_options(value, schema, path="Loop options"):
    """Validate the same closed option schema as the JavaScript runtime."""
    expected = schema["type"]
    if value is None and "null" in expected:
        return
    if expected == "object" and isinstance(value, Mapping):
        for key in schema["required"]:
            if key not in value:
                raise ValueError(f"{path}.{key} is required")
        for key, item in value.items():
            if key not in schema["properties"]:
                raise ValueError(f"{path}.{key} is not allowed")
            validate_options(item, schema["properties"][key], f"{path}.{key}")
        return
    if expected == "array" and isinstance(value, list):
        for index, item in enumerate(value):
            validate_options(item, schema["items"], f"{path}[{index}]")
        return
    if "integer" in expected and type(value) in (int, float):
        if schema["minimum"] <= value <= schema["maximum"] and value == int(value):
            return
    if expected == "boolean" and isinstance(value, bool):
        return
    if expected == "string" and isinstance(value, str):
        if len(value) >= schema.get("minLength", 0) and value == schema.get("const", value):
            return
    raise ValueError(f"{path} has an invalid value")
