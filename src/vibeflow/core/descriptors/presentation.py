"""Portable Node presentation values."""

from __future__ import annotations

from typing import Any, Mapping

from vibeflow.core.descriptors.json_values import freeze_mapping
from vibeflow.core.descriptors.models import DescriptorModelError, _required_text
from vibeflow.core.style import (
    NODE_PRESENTATION_FIELDS, NODE_SHAPES, NODE_STYLE_FIELDS,
    NODE_TYPE_PRESENTATION_FIELDS, is_hex_color, is_reserved_system_color,
)


def normalize_presentation(value: object, *, field_name: str, allow_parallel_shape: bool = False) -> Mapping[str, Any]:
    result = freeze_mapping(value, field_name=field_name)
    fields = NODE_TYPE_PRESENTATION_FIELDS if allow_parallel_shape else NODE_PRESENTATION_FIELDS
    unknown = set(result).difference(fields)
    if unknown:
        raise DescriptorModelError(f"{field_name} has unknown fields: {sorted(unknown)}")
    for name in NODE_STYLE_FIELDS:
        if name in result and not is_hex_color(result[name]):
            raise DescriptorModelError(f"{field_name}.{name} must be a six-digit hex color")
        if name in result and is_reserved_system_color(result[name]):
            raise DescriptorModelError(f"{field_name}.{name} uses a reserved system color")
    for name in ("shape", "parallel_shape"):
        if name in result and (not isinstance(result[name], str) or result[name] not in NODE_SHAPES):
            raise DescriptorModelError(f"{field_name}.{name} must be one of {sorted(NODE_SHAPES)}")
    if "icon" in result:
        _required_text(result["icon"], field_name=f"{field_name}.icon")
    return result
