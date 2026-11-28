"""Small language-neutral helpers shared by structural flow checks."""

from __future__ import annotations

from typing import Mapping

from vibeflow.core.findings import HealthFinding


def _data_finding(
    rule_id: str,
    key: str,
    message: str,
    *,
    node: str,
    severity: str = "warning",
    details: Mapping[str, object] | None = None,
) -> HealthFinding:
    payload = {"node": node}
    if details:
        payload.update(details)
    return HealthFinding(
        rule_id=rule_id,
        severity=severity,
        object_type="contract_key",
        object_id=key,
        failure_layer="topology",
        message=message,
        suggested_fix_type="fix_config",
        details=payload,
    )


__all__: list[str] = []

def _provider_source_details(nodes) -> list[dict[str, object]]:
    return [
        {
            "node": node.id,
            "provides": [
                {
                    "key": provider.key,
                    "type": provider.type,
                }
                for provider in node.provides
            ],
        }
        for node in nodes
    ]
