"""Language-neutral findings and workflow-health reports."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields, is_dataclass
from collections.abc import Mapping


def _plain(value: object) -> object:
    """Serialize immutable fact containers without importing the Rule engine."""
    if value is None or type(value) in (str, int, bool, float):
        return value
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_plain(item) for item in sorted(value, key=str)]
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: _plain(getattr(value, item.name)) for item in fields(value)}
    return value


@dataclass(frozen=True)
class Finding:
    """A plain in-memory diagnostic with no language or I/O dependencies."""

    code: str
    severity: str
    message: str
    object_type: str = ""
    object_id: str = ""
    source_location: Mapping[str, object] = field(default_factory=dict)
    suggested_fix_type: str = ""
    details: Mapping[str, object] = field(default_factory=dict)
    root_id: str = ""
    root_path: str = ""
    source_path: str = ""
    definition_id: str = ""

    def common_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "code": self.code,
            "severity": self.severity,
            "object_type": self.object_type,
            "object_id": self.object_id,
            "source_location": _plain(self.source_location),
            "message": self.message,
            "suggested_fix_type": self.suggested_fix_type,
            "details": _plain(self.details),
        }
        if self.root_id:
            payload["root_id"] = self.root_id
        if self.root_path:
            payload["root_path"] = self.root_path
        if self.source_path:
            payload["source_path"] = self.source_path
        if self.definition_id:
            payload["definition_id"] = self.definition_id
        return payload

    def to_dict(self) -> dict[str, object]:
        return self.common_dict()


@dataclass(frozen=True)
class HealthFinding(Finding):
    rule_source: str = "kernel.default_policy"
    failure_layer: str = ""

    @classmethod
    def from_finding(
        cls,
        finding: Finding,
        *,
        rule_source: str = "kernel.default_policy",
        failure_layer: str = "",
    ) -> HealthFinding:
        if isinstance(finding, cls):
            return finding
        return cls(
            **{item.name: getattr(finding, item.name) for item in fields(Finding)},
            rule_source=rule_source,
            failure_layer=failure_layer,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            **self.common_dict(),
            "rule_source": self.rule_source,
            "failure_layer": self.failure_layer,
        }


@dataclass(frozen=True)
class HealthReport:
    status: str
    errors: tuple[HealthFinding, ...] = ()
    warnings: tuple[HealthFinding, ...] = ()
    skipped: tuple[HealthFinding, ...] = ()
    info: dict[str, object] = field(default_factory=dict)
    effective_policy: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "errors": [finding.to_dict() for finding in self.errors],
            "warnings": [finding.to_dict() for finding in self.warnings],
            "skipped": [finding.to_dict() for finding in self.skipped],
            "info": _plain(self.info),
            "effective_policy": _plain(self.effective_policy),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)


__all__ = ["Finding", "HealthFinding", "HealthReport"]
