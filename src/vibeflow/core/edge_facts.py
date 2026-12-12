"""Facts a plugin can produce between two bound endpoints."""
from dataclasses import dataclass

TARGET_TRIGGER = "target.trigger"
TARGET_INPUT = "target.input"


@dataclass(frozen=True)
class EdgeFact:
    fact: str
    optional: bool = False
    outputs: tuple[str, ...] | None = None

    def __post_init__(self):
        from vibeflow.core.descriptors.values import required_string, string_list

        object.__setattr__(self, "fact", required_string(self.fact, field="edge fact"))
        if not isinstance(self.optional, bool):
            raise ValueError("edge fact optional must be a boolean")
        if self.outputs is not None:
            object.__setattr__(self, "outputs", string_list(self.outputs, field="edge fact outputs"))

    def to_dict(self):
        return {"fact": self.fact, "optional": self.optional,
                **({"outputs": list(self.outputs)} if self.outputs is not None else {})}


def edge_facts(values):
    facts = tuple(value if isinstance(value, EdgeFact) else EdgeFact(**value) for value in values)
    if len({value.fact for value in facts}) != len(facts):
        raise ValueError("edge plan declares the same fact more than once")
    return facts


class EdgeCapabilities:
    """Shared interpretation of an edge instance's declared effects."""

    produces: tuple[EdgeFact, ...]

    @property
    def schedule(self) -> bool:
        return any(item.fact == TARGET_TRIGGER for item in self.produces)

    @property
    def transfer(self) -> bool:
        return any(item.fact == TARGET_INPUT for item in self.produces)

    @property
    def optional_trigger(self) -> bool:
        return any(item.fact == TARGET_TRIGGER and item.optional for item in self.produces)

    @property
    def optional_transfer(self) -> bool:
        return any(item.fact == TARGET_INPUT and item.optional for item in self.produces)

    def transfers_output(self, key: str) -> bool:
        return any(item.fact == TARGET_INPUT and (item.outputs is None or key in item.outputs)
                   for item in self.produces)
