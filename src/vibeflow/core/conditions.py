"""The portable condition shared by graph rules and both execution targets."""

from dataclasses import dataclass
from collections.abc import Mapping
import re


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


EXCLUSIVE = "exclusive"
PARALLEL = "parallel"
POSSIBLE = "possible"


def condition_overlap(left: Condition | None, right: Condition | None) -> str:
    """Compare conditions evaluated against the same invocation's values."""
    if left is None or right is None:
        return PARALLEL
    if left.key != right.key:
        return POSSIBLE
    same_literal = type(left.literal) is type(right.literal) and left.literal == right.literal
    if left.operator == right.operator == "==":
        return PARALLEL if same_literal else EXCLUSIVE
    if left.operator != right.operator and same_literal:
        return EXCLUSIVE
    return PARALLEL
