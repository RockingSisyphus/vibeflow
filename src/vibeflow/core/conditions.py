"""The portable condition shared by graph rules and both execution targets."""

from dataclasses import dataclass
import json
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

    def to_text(self) -> str:
        return f"{self.key} {self.operator} {json.dumps(self.literal, ensure_ascii=False)}"

    def to_dict(self) -> dict[str, object]:
        return {"key": self.key, "operator": self.operator, "literal": self.literal}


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
