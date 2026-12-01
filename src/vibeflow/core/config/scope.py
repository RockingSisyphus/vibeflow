"""Language-neutral configuration scope composition."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

ALLOW_CONFIG_OVERRIDE_FIELD = "allow_config_override"
CONFIG_VALUES_FIELD = "config"
GLOBAL_CONFIG_PARAMETER = "_global"
_SCOPED_CONFIG_FIELDS = {CONFIG_VALUES_FIELD, ALLOW_CONFIG_OVERRIDE_FIELD, "values", "override_child_config"}


@dataclass(frozen=True)
class ConfigScope:
    values: Mapping[str, object] = field(default_factory=dict)
    allow_config_override: bool = False


@dataclass(frozen=True)
class ConfigBindingError(ValueError):
    detail: str

    def __str__(self) -> str:
        return self.detail


def attach_global_config(
    params: Mapping[str, object],
    global_config: Mapping[str, Any] | None,
) -> dict[str, object]:
    if global_config is None:
        return dict(params)
    return {**params, GLOBAL_CONFIG_PARAMETER: global_config}


def parse_config_scope(raw: Mapping[str, Any], *, field: str = "global_config") -> ConfigScope:
    """Read the configuration-file form, with one location for business values."""
    if not isinstance(raw, Mapping):
        raise ConfigBindingError(f"{field} must be an object")
    if "override_child_config" in raw:
        raise ConfigBindingError(f"{field}.override_child_config is removed; use {field}.allow_config_override")
    if "values" in raw:
        raise ConfigBindingError(f"{field}.values is removed; use {field}.config")
    if extras := set(raw) - {CONFIG_VALUES_FIELD, ALLOW_CONFIG_OVERRIDE_FIELD}:
        raise ConfigBindingError(f"{field} contains {sorted(extras)}; place values under {field}.config")
    values = raw.get(CONFIG_VALUES_FIELD, {})
    if not isinstance(values, Mapping):
        raise ConfigBindingError(f"{field}.config must be an object")
    allow = raw.get(ALLOW_CONFIG_OVERRIDE_FIELD, False)
    if not isinstance(allow, bool):
        raise ConfigBindingError(f"{field}.allow_config_override must be a boolean")
    return ConfigScope(dict(values), allow)


def normalize_config_scope(
    raw: Mapping[str, Any] | ConfigScope | None,
) -> ConfigScope:
    if raw is None:
        return ConfigScope()
    if isinstance(raw, ConfigScope):
        return raw
    if not isinstance(raw, Mapping):
        raise ConfigBindingError("global_config must be a mapping or ConfigScope")
    if _SCOPED_CONFIG_FIELDS.intersection(raw):
        return parse_config_scope(raw)
    return ConfigScope(values=dict(raw))


def node_invocation_scope(
    values: Mapping[str, Any],
    *,
    allow_config_override: bool,
) -> ConfigScope:
    from .concurrency import business_config
    return ConfigScope(
        values={str(key): value for key, value in business_config(values).items()},
        allow_config_override=bool(allow_config_override),
    )


def child_invocation_scope(node, scope, override) -> ConfigScope:
    if node.link is not None:
        return scope
    return node_invocation_scope({**node.params, **scope.values, **override},
        allow_config_override=node.allow_config_override)


def merge_config_scopes(base: ConfigScope, override: ConfigScope) -> ConfigScope:
    if not override.values:
        return base
    return ConfigScope(
        values={**dict(base.values), **dict(override.values)},
        allow_config_override=override.allow_config_override,
    )


def scoped_node_params(
    local_params: Mapping[str, Any],
    scope: ConfigScope,
    *,
    declared_keys: set[str] | frozenset[str],
) -> dict[str, object]:
    scoped = {key: value for key, value in scope.values.items() if key in declared_keys}
    return {**dict(local_params), **scoped}


def config_override_conflicts(
    base: Mapping[str, Any],
    override: Mapping[str, Any],
) -> dict[str, dict[str, object]]:
    conflicts: dict[str, dict[str, object]] = {}
    for key, value in override.items():
        if key not in base:
            continue
        current = base[key]
        if _same_value(current, value):
            continue
        conflicts[str(key)] = {"from": current, "to": value}
    return conflicts


def normalize_node_config_overrides(
    value: Mapping[str, Mapping[str, object]],
) -> dict[str, dict[str, object]]:
    from .concurrency import dispatch_limit
    from .node import NodeConfigError
    if not isinstance(value, Mapping):
        raise ConfigBindingError("node_configs must be an object")
    out: dict[str, dict[str, object]] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip():
            raise ConfigBindingError("node_configs keys must be non-empty strings")
        path = key.strip()
        if path in out:
            raise ConfigBindingError(f"duplicate node config override for '{path}'")
        if not isinstance(item, Mapping):
            raise ConfigBindingError(
                f"node config override for '{path}' must be an object"
            )
        try:
            dispatch_limit(item)
        except NodeConfigError as error:
            raise ConfigBindingError(f"node config override for '{path}': {error}") from error
        out[path] = dict(item)
    return out


def _same_value(left: object, right: object) -> bool:
    try:
        return bool(left == right)
    except Exception:
        return False


__all__ = [
    "ALLOW_CONFIG_OVERRIDE_FIELD",
    "CONFIG_VALUES_FIELD",
    "ConfigBindingError",
    "ConfigScope",
    "GLOBAL_CONFIG_PARAMETER",
    "attach_global_config",
    "config_override_conflicts",
    "merge_config_scopes",
    "node_invocation_scope",
    "normalize_config_scope",
    "normalize_node_config_overrides",
    "parse_config_scope",
    "scoped_node_params",
]
