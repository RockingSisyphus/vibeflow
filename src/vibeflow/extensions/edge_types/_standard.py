"""Config binding shared by the standard executable edges."""
import re

from vibeflow.core.conditions import Condition


CONFIG_SCHEMA = {"type": "object", "properties": {"when": {"type": "string"}}, "additionalProperties": False}


def bind(config):
    text = config.get("when", "").strip()
    if not text:
        return {}
    return {"condition": parse_condition(text).to_dict(), "condition_text": text}


def parse_condition(text: str) -> Condition:
    comparison = re.search(r"==|!=", text)
    if comparison is None:
        raise ValueError("must use == or !=")
    operator = comparison.group()
    key = text[:comparison.start()].strip()
    value = text[comparison.end():].strip()
    if not key or not value:
        raise ValueError("must compare a key to a literal")
    if value in ("true", "false"):
        return Condition(key, operator, value == "true")
    if (len(value) >= 2 and value[0] in ("'", '"')
            and value[-1] == value[0] and value[0] not in value[1:-1]):
        return Condition(key, operator, value[1:-1])
    raise ValueError("literal must be true, false, or quoted string")
