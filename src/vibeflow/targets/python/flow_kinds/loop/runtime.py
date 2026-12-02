"""Choose a loop's next inputs and accumulate results across iterations."""
from collections.abc import Mapping

from vibeflow.targets.python.sdk import CompositeContext


def execute_loop(context: CompositeContext):
    options = context.options
    schema = context.binding["schema"]
    try:
        _validate_options(options, schema)
    except ValueError as exc:
        context.fail(str(exc))

    maximum = options.get("max_iterations", schema["properties"]["max_iterations"]["default"])
    if maximum is not None:
        maximum = int(maximum)
    carry = options.get("carry", [])
    collect = options.get("collect", [])
    default_comparison = schema["properties"]["stop_when"]["properties"]["equals"]["default"]
    values = dict(context.inputs)
    for item in carry:
        values[item["as"]] = _value(context, values, item["from"], "carry source")

    context.trace("loop_enter", boundary=True)
    iteration = 0
    while maximum is None or iteration < maximum:
        segment = f"iter_{iteration}"
        context.trace("loop_iteration", {"iteration": iteration}, segment=segment)
        initial = {key: values[key] for key in context.child_input_keys if key in values}
        values.update((yield from context.run_child(initial, segment)))
        for item in carry:
            values[item["as"]] = _value(context, values, item["update"], "carry update")
        for item in collect:
            value = _value(context, values, item["from"], "collect source")
            bucket = values.setdefault(item["as"], [])
            if not isinstance(bucket, list):
                context.fail(f"loop collect target '{item['as']}' conflicts with a non-list value")
            bucket.append(value)
        iteration += 1
        values["loop.iterations"] = iteration
        if _should_stop(context, values, iteration, default_comparison):
            break
    else:
        if "stop_after" in options or "stop_when" in options:
            context.fail(f"loop exceeded max_iterations={maximum}")

    context.trace("loop_exit", boundary=True)
    return values


def _should_stop(context, values, iteration, default_comparison):
    stop = context.options.get("stop_after")
    if stop is not None and iteration >= stop:
        return True
    condition = context.options.get("stop_when")
    if condition is None:
        return False
    value = _value(context, values, condition["from"], "stop source")
    if not isinstance(value, bool):
        context.fail(f"loop stop source '{condition['from']}' must be boolean")
    return value == condition.get("equals", default_comparison)


def _value(context, values, key, label):
    if key not in values:
        context.fail(f"loop {label} '{key}' is unavailable")
    return values[key]


def _validate_options(value, schema, path="Loop options"):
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
            _validate_options(item, schema["properties"][key], f"{path}.{key}")
        return
    if expected == "array" and isinstance(value, list):
        for index, item in enumerate(value):
            _validate_options(item, schema["items"], f"{path}[{index}]")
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
