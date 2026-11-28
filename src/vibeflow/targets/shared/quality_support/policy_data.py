"""Shared numeric quality policy, with no source-language dependencies."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping


COMMON_POLICY_DATA: dict[str, dict[str, Any]] = {
    "node_source": {"max_lines": 500, "max_bytes": 60000, "warn_lines": 450, "warn_bytes": 54000},
    "complexity": {
        "max_functions": None,
        "max_branches": None,
        "max_nesting_depth": None,
        "max_params": None,
        "max_contract_keys": None,
    },
    "maintainability": {
        "warn_call_chain_length": 4,
        "max_call_chain_length": 4,
        "warn_dependency_chain_length": 4,
        "max_dependency_chain_length": 6,
    },
}

IMPLEMENTATION_POLICY_FIELDS = {
    "node_source": {
        "max_lines": "max_source_lines",
        "max_bytes": "max_source_bytes",
        "warn_lines": "warn_source_lines",
        "warn_bytes": "warn_source_bytes",
    },
    "complexity": {name: name for name in COMMON_POLICY_DATA["complexity"]},
    "maintainability": {name: name for name in COMMON_POLICY_DATA["maintainability"]},
}

_INTEGER_LIMITS = {
    "max_source_lines", "max_source_bytes", *IMPLEMENTATION_POLICY_FIELDS["maintainability"].values(),
}


def implementation_limit_options(data: Mapping[str, Any]) -> dict[str, Any]:
    """Project the common policy onto implementation limits for either Target."""
    limits = {}
    for section, fields in IMPLEMENTATION_POLICY_FIELDS.items():
        values = data.get(section, {})
        for key, name in fields.items():
            value = values.get(key, COMMON_POLICY_DATA[section][key])
            limits[name] = int(value) if name in _INTEGER_LIMITS else value
    return limits


def merge_policy_data(base: dict[str, Any], override: Mapping[str, Any]) -> None:
    """Merge validated numeric defaults used as Rule parameters."""

    def visit(target: dict[str, Any], update: Mapping[str, Any]) -> None:
        for raw_key, value in update.items():
            key = str(raw_key)
            if isinstance(value, Mapping) and isinstance(target.get(key), dict):
                visit(target[key], value)
            else:
                target[key] = deepcopy(value)

    visit(base, override)


__all__ = ["COMMON_POLICY_DATA", "IMPLEMENTATION_POLICY_FIELDS", "implementation_limit_options", "merge_policy_data"]
