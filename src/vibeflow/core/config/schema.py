"""Validate config values against declarative parameter schemas."""
from collections.abc import Mapping


def validate_config(value, schema, *, fail):
    if not schema:
        return

    def matches_type(item: object, expected: str) -> bool:
        return {
            "object": isinstance(item, Mapping),
            "array": isinstance(item, (tuple, list)),
            "string": isinstance(item, str),
            "number": isinstance(item, (int, float))
            and not isinstance(item, bool),
            "integer": isinstance(item, int) and not isinstance(item, bool),
            "boolean": isinstance(item, bool),
            "null": item is None,
        }.get(expected, False)

    def visit(item: object, rule: object, path: str) -> None:
        if not isinstance(rule, Mapping):
            fail(path, "uses a non-object schema")
        expected = rule.get("type")
        expected_types = (
            (expected,)
            if isinstance(expected, str)
            else tuple(expected)
            if isinstance(expected, (tuple, list))
            else ()
        )
        if expected_types and not any(
            isinstance(kind, str) and matches_type(item, kind)
            for kind in expected_types
        ):
            fail(path, f"must have type {list(expected_types)!r}")
        if "const" in rule and item != rule["const"]:
            fail(path, "does not match const")
        enum = rule.get("enum")
        if isinstance(enum, (tuple, list)) and item not in enum:
            fail(path, "is not one of the allowed enum values")
        if isinstance(item, Mapping):
            properties = rule.get("properties", {})
            if properties is not None and not isinstance(properties, Mapping):
                fail(path, "uses invalid schema properties")
            required = rule.get("required", ())
            if required is not None and not isinstance(required, (tuple, list)):
                fail(path, "uses an invalid required list")
            for key in required or ():
                if not isinstance(key, str) or key not in item:
                    fail(path, f"is missing required property {key!r}")
            for key, child in item.items():
                child_path = f"{path}.{key}" if path else f".{key}"
                if key in (properties or {}):
                    visit(child, properties[key], child_path)
                elif rule.get("additionalProperties") is False:
                    fail(child_path, "is not allowed")
                elif isinstance(rule.get("additionalProperties"), Mapping):
                    visit(child, rule["additionalProperties"], child_path)
        if isinstance(item, (tuple, list)):
            minimum = rule.get("minItems")
            maximum = rule.get("maxItems")
            if isinstance(minimum, int) and len(item) < minimum:
                fail(path, f"must contain at least {minimum} items")
            if isinstance(maximum, int) and len(item) > maximum:
                fail(path, f"must contain at most {maximum} items")
            child_rule = rule.get("items")
            if isinstance(child_rule, Mapping):
                for index, child in enumerate(item):
                    visit(child, child_rule, f"{path}[{index}]")
        if isinstance(item, str):
            minimum = rule.get("minLength")
            maximum = rule.get("maxLength")
            if isinstance(minimum, int) and len(item) < minimum:
                fail(path, f"must contain at least {minimum} characters")
            if isinstance(maximum, int) and len(item) > maximum:
                fail(path, f"must contain at most {maximum} characters")
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            minimum = rule.get("minimum")
            maximum = rule.get("maximum")
            if isinstance(minimum, (int, float)) and item < minimum:
                fail(path, f"must be at least {minimum}")
            if isinstance(maximum, (int, float)) and item > maximum:
                fail(path, f"must be at most {maximum}")

    visit(value, schema, "")
