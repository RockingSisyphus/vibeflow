from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Mapping


CARDINALITY_EXACTLY_ONE = "exactly_one"
CARDINALITY_OPTIONAL_ONE = "optional_one"
CARDINALITY_ALL = "all"
CARDINALITIES = frozenset({CARDINALITY_EXACTLY_ONE, CARDINALITY_OPTIONAL_ONE, CARDINALITY_ALL})

_MISSING = object()


class ContractParseError(ValueError):
    def __init__(self, field: str, detail: str) -> None:
        self.field = field
        super().__init__(f"{field} {detail}")


@dataclass(frozen=True)
class DataProvider:
    key: str
    type: str
    display_name: str = field(default="", compare=False)

    def to_dict(self) -> dict[str, str]:
        payload = {"key": self.key, "type": self.type}
        if self.display_name:
            payload["display_name"] = self.display_name
        return payload


@dataclass(frozen=True)
class DataRequirement:
    type: str
    cardinality: str
    display_name: str = field(default="", compare=False)

    def to_dict(self) -> dict[str, str]:
        payload = {"type": self.type, "cardinality": self.cardinality}
        if self.display_name:
            payload["display_name"] = self.display_name
        return payload


@dataclass(frozen=True)
class PipelineInputSpec:
    """A public workflow input.

    Every target uses the same explicit required/optional contract.
    """

    key: str
    type: str
    display_name: str = field(default="", compare=False)
    required: bool = field(kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.required, bool):
            raise ValueError("pipeline input required must be explicitly true or false")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"key": self.key, "type": self.type}
        if self.display_name:
            payload["display_name"] = self.display_name
        payload["required"] = self.required
        return payload

    def to_provider(self) -> DataProvider:
        return DataProvider(self.key, self.type, self.display_name)


@dataclass(frozen=True)
class PipelineOutputSpec:
    """A public workflow output while preserving the internal type contract."""

    type: str
    cardinality: str
    display_name: str = field(default="", compare=False)
    alias: str = field(default="", compare=False)

    @property
    def public_name(self) -> str:
        return self.alias or self.type

    def to_dict(self) -> dict[str, str]:
        payload = {"type": self.type, "cardinality": self.cardinality}
        if self.display_name:
            payload["display_name"] = self.display_name
        if self.alias:
            payload["as"] = self.alias
        return payload

    def to_requirement(self) -> DataRequirement:
        return DataRequirement(self.type, self.cardinality, self.display_name)


@dataclass(frozen=True)
class DataEnvelope:
    key: str
    type: str
    value: Any
    source_node: str

    def to_input(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "type": self.type,
            "value": self.value,
            "source_node": self.source_node,
        }

    def summary(self) -> dict[str, str]:
        return {"key": self.key, "type": self.type, "source_node": self.source_node}


class RunResult:
    def __init__(self, values: Mapping[str, Any] | None = None) -> None:
        self._data: dict[str, Any] = {}
        self._outputs: dict[str, DataEnvelope | tuple[DataEnvelope, ...]] = {}
        for key, value in (values or {}).items():
            self.set(str(key), value)

    def set(self, key: str, value: Any) -> None:
        self._set_path(self._data, _split_key(key), value)

    @staticmethod
    def _set_path(data: dict[str, Any], parts: list[str], value: Any) -> None:
        cur = data
        for part in parts[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[part] = nxt
            cur = nxt
        cur[parts[-1]] = value

    def set_output(self, alias: str, value: DataEnvelope | tuple[DataEnvelope, ...]) -> None:
        self._outputs[alias] = value

    def public_outputs(self) -> dict[str, Any]:
        return {key: [item.value for item in value] if isinstance(value, tuple) else value.value
                for key, value in self._outputs.items()}

    @staticmethod
    def _output_payload(value: DataEnvelope | tuple[DataEnvelope, ...]) -> Any:
        return [item.to_input() for item in value] if isinstance(value, tuple) else value.to_input()

    def get(self, key: str, default: Any = _MISSING) -> Any:
        if key in self._outputs:
            return self._output_payload(self._outputs[key])
        parts = _split_key(key)
        cur: Any = self.to_dict() if self._outputs else self._data
        for part in parts:
            if not isinstance(cur, dict) or part not in cur:
                if default is not _MISSING:
                    return default
                raise KeyError(f"missing result key: {key}")
            cur = cur[part]
        return cur

    def exists(self, key: str) -> bool:
        try:
            self.get(key)
        except KeyError:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        data = dict(self._data)
        for alias, value in self._outputs.items():
            parts = _split_key(alias)
            payload = self._output_payload(value)
            # Preserve literal aliases when nesting would clobber another result.
            if (".".join(parts) != alias or parts[0] in self._data
                    or any(".".join(parts[:i]) in self._outputs for i in range(1, len(parts)))):
                data[alias] = payload
            else:
                self._set_path(data, parts, payload)
        return data

    def json_snapshot(self) -> dict[str, Any]:
        return _json_safe(self.to_dict())

    def iter_flat_items(self) -> Iterator[tuple[str, Any]]:
        yield from _iter_flat(self.to_dict(), prefix="")


def parse_data_providers(value: Any, *, field: str, declaration: bool = False) -> tuple[DataProvider, ...]:
    if declaration and not isinstance(value, list):
        raise ContractParseError(field, "must be a list of provider objects")
    if value in (None, ()):
        return ()
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ContractParseError(field, "must be a list of provider objects")
    providers = tuple(_parse_provider(item, field=f"{field}[{index}]") for index, item in enumerate(value))
    _assert_unique((provider.key for provider in providers), field=f"{field}.key")
    return providers


def parse_data_requirements(value: Any, *, field: str, declaration: bool = False) -> tuple[DataRequirement, ...]:
    if declaration and not isinstance(value, list):
        raise ContractParseError(field, "must be a list of requirement objects")
    if value in (None, ()):
        return ()
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ContractParseError(field, "must be a list of requirement objects")
    requirements = tuple(_parse_requirement(item, field=f"{field}[{index}]") for index, item in enumerate(value))
    _assert_unique((requirement.type for requirement in requirements), field=f"{field}.type")
    return requirements


def parse_pipeline_inputs(value: Any, *, field: str) -> tuple[PipelineInputSpec, ...]:
    if value in (None, ()):
        return ()
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ContractParseError(field, "must be a list of pipeline input objects")
    inputs = tuple(_parse_pipeline_input(item, field=f"{field}[{index}]") for index, item in enumerate(value))
    _assert_unique((item.key for item in inputs), field=f"{field}.key")
    return inputs


def parse_pipeline_outputs(value: Any, *, field: str) -> tuple[PipelineOutputSpec, ...]:
    if value in (None, ()):
        return ()
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ContractParseError(field, "must be a list of pipeline output objects")
    outputs = tuple(_parse_pipeline_output(item, field=f"{field}[{index}]") for index, item in enumerate(value))
    _assert_unique((item.type for item in outputs), field=f"{field}.type")
    _assert_unique((item.public_name for item in outputs), field=f"{field}.as")
    return outputs


def provider_keys(providers: Iterable[DataProvider]) -> tuple[str, ...]:
    return tuple(provider.key for provider in providers)


def provider_types(providers: Iterable[DataProvider]) -> tuple[str, ...]:
    return tuple(provider.type for provider in providers)


def requirement_types(requirements: Iterable[DataRequirement]) -> tuple[str, ...]:
    return tuple(requirement.type for requirement in requirements)


def providers_to_dicts(providers: Iterable[DataProvider]) -> list[dict[str, str]]:
    return [provider.to_dict() for provider in providers]


def requirements_to_dicts(requirements: Iterable[DataRequirement]) -> list[dict[str, str]]:
    return [requirement.to_dict() for requirement in requirements]


def pipeline_inputs_to_dicts(inputs: Iterable[PipelineInputSpec]) -> list[dict[str, Any]]:
    return [item.to_dict() for item in inputs]


def pipeline_outputs_to_dicts(outputs: Iterable[PipelineOutputSpec]) -> list[dict[str, str]]:
    return [item.to_dict() for item in outputs]


def _parse_provider(item: Any, *, field: str) -> DataProvider:
    if not isinstance(item, Mapping):
        raise ContractParseError(field, "must be an object with key and type")
    allowed = {"key", "type", "display_name"}
    extra = sorted(str(key) for key in item if str(key) not in allowed)
    if extra:
        raise ContractParseError(field, f"contains unknown fields: {extra}")
    key = _required_text(item.get("key"), field=f"{field}.key")
    data_type = _required_text(item.get("type"), field=f"{field}.type")
    display_name = _required_text(item.get("display_name"), field=f"{field}.display_name")
    return DataProvider(key=key, type=data_type, display_name=display_name)


def _parse_requirement(item: Any, *, field: str) -> DataRequirement:
    if not isinstance(item, Mapping):
        raise ContractParseError(field, "must be an object with type and cardinality")
    allowed = {"type", "cardinality", "display_name"}
    extra = sorted(str(key) for key in item if str(key) not in allowed)
    if extra:
        raise ContractParseError(field, f"contains unknown fields: {extra}")
    data_type = _required_text(item.get("type"), field=f"{field}.type")
    cardinality = _required_text(item.get("cardinality"), field=f"{field}.cardinality")
    if cardinality not in CARDINALITIES:
        raise ContractParseError(f"{field}.cardinality", f"must be one of {sorted(CARDINALITIES)}")
    display_name = _required_text(item.get("display_name"), field=f"{field}.display_name")
    return DataRequirement(type=data_type, cardinality=cardinality, display_name=display_name)


def _parse_pipeline_input(item: Any, *, field: str) -> PipelineInputSpec:
    if not isinstance(item, Mapping):
        raise ContractParseError(field, "must be an object with key and type")
    allowed = {"key", "type", "display_name", "required"}
    extra = sorted(str(key) for key in item if str(key) not in allowed)
    if extra:
        raise ContractParseError(field, f"contains unknown fields: {extra}")
    key = _required_text(item.get("key"), field=f"{field}.key")
    data_type = _required_text(item.get("type"), field=f"{field}.type")
    display_name = _required_text(item.get("display_name"), field=f"{field}.display_name")
    required = item.get("required")
    if not isinstance(required, bool):
        raise ContractParseError(f"{field}.required", "must be explicitly true or false")
    return PipelineInputSpec(key=key, type=data_type, display_name=display_name, required=required)


def _parse_pipeline_output(item: Any, *, field: str) -> PipelineOutputSpec:
    if not isinstance(item, Mapping):
        raise ContractParseError(field, "must be an object with type and cardinality")
    allowed = {"type", "cardinality", "display_name", "as"}
    extra = sorted(str(key) for key in item if str(key) not in allowed)
    if extra:
        raise ContractParseError(field, f"contains unknown fields: {extra}")
    data_type = _required_text(item.get("type"), field=f"{field}.type")
    cardinality = _required_text(item.get("cardinality"), field=f"{field}.cardinality")
    if cardinality not in CARDINALITIES:
        raise ContractParseError(f"{field}.cardinality", f"must be one of {sorted(CARDINALITIES)}")
    display_name = _required_text(item.get("display_name"), field=f"{field}.display_name")
    alias = str(item.get("as", "") or "").strip()
    if "as" in item and not alias:
        raise ContractParseError(f"{field}.as", "must be a non-empty string")
    return PipelineOutputSpec(
        type=data_type,
        cardinality=cardinality,
        display_name=display_name,
        alias=alias,
    )


def _required_text(value: Any, *, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ContractParseError(field, "must be a non-empty string")
    return text


def _assert_unique(values: Iterable[str], *, field: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise ContractParseError(field, f"contains duplicate value: {value}")
        seen.add(value)


def _split_key(key: str) -> list[str]:
    text = str(key).strip()
    if not text:
        raise ValueError("result key cannot be empty")
    return [part for part in text.split(".") if part]


def _iter_flat(value: dict[str, Any], *, prefix: str) -> Iterator[tuple[str, Any]]:
    for key, item in value.items():
        full = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(item, dict):
            yield from _iter_flat(item, prefix=full)
        else:
            yield full, item


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, DataEnvelope):
        return _json_safe(value.to_input())
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


__all__ = [
    "CARDINALITIES",
    "CARDINALITY_ALL",
    "CARDINALITY_EXACTLY_ONE",
    "CARDINALITY_OPTIONAL_ONE",
    "DataEnvelope",
    "DataProvider",
    "DataRequirement",
    "PipelineInputSpec",
    "PipelineOutputSpec",
    "RunResult",
    "parse_data_providers",
    "parse_data_requirements",
    "parse_pipeline_inputs",
    "parse_pipeline_outputs",
    "pipeline_inputs_to_dicts",
    "pipeline_outputs_to_dicts",
    "provider_keys",
    "provider_types",
    "providers_to_dicts",
    "requirement_types",
    "requirements_to_dicts",
]
