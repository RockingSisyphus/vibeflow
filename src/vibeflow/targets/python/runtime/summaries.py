from __future__ import annotations

from pathlib import Path
from typing import Mapping


def summarize_mapping(values: Mapping[str, object], *, include_mapping_keys: bool = True) -> dict[str, object]:
    return {str(key): summarize_value(value, include_mapping_keys=include_mapping_keys) for key, value in values.items()}


def summarize_value(value: object, *, include_mapping_keys: bool = True, mark_paths: bool = False) -> dict[str, object]:
    summary: dict[str, object] = {"type": type(value).__name__}
    if isinstance(value, Mapping):
        if include_mapping_keys:
            summary["keys"] = sorted(str(key) for key in value.keys())
        summary["size"] = len(value)
    elif isinstance(value, (list, tuple, set, str, bytes)):
        summary["size"] = len(value)
    elif value is None or isinstance(value, (int, float, bool)):
        summary["scalar"] = True
    elif mark_paths and isinstance(value, Path):
        summary["path"] = True
    else:
        summary["repr_type"] = type(value).__qualname__
    return summary


__all__ = ["summarize_mapping", "summarize_value"]
