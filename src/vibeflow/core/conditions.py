"""The portable condition shared by graph rules and both execution targets."""

from dataclasses import dataclass
from collections.abc import Mapping


@dataclass(frozen=True)
class Condition:
    key: str
    operator: str
    literal: bool | str

    def __post_init__(self):
        if not isinstance(self.key, str) or not self.key:
            raise ValueError("condition key must be a non-empty string")
        if self.operator not in ("==", "!="):
            raise ValueError("condition operator must be == or !=")
        if not isinstance(self.literal, (bool, str)):
            raise ValueError("condition literal must be a boolean or string")

    def matches(self, values: Mapping[str, object]) -> bool:
        value = values.get(self.key)
        equal = type(value) is type(self.literal) and value == self.literal
        return equal if self.operator == "==" else not equal

    def to_dict(self) -> dict[str, object]:
        return {"key": self.key, "operator": self.operator, "literal": self.literal}


def parse_condition(text: str) -> Condition | None:
    if not text:
        return None
    operators = [operator for operator in ("==", "!=") if operator in text]
    if len(operators) != 1:
        raise ValueError("must use == or !=")
    operator = operators[0]
    key, value = (part.strip() for part in text.split(operator, 1))
    if not key or not value:
        raise ValueError("must compare a key to a literal")
    if value in ("true", "false"):
        return Condition(key, operator, value == "true")
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return Condition(key, operator, value[1:-1])
    raise ValueError("literal must be true, false, or quoted string")
