from __future__ import annotations

from itertools import combinations
from typing import Mapping

from vibeflow.core.findings import HealthFinding


def _duplicate_logic_facts(
    fingerprints: dict[str, str],
    node_metrics: dict[str, dict[str, object]],
    *,
    call_definitions: Mapping[str, str] | None = None,
    node_similarities: Mapping[str, Mapping[str, str]] | None = None,
) -> tuple[HealthFinding, ...]:
    findings: list[HealthFinding] = []
    types = dict(call_definitions or {})
    targets = {name: str(value.get("node", "")).strip() for name, value in (node_similarities or {}).items()}
    for fingerprint, group in _fingerprint_groups(fingerprints).items():
        if len(group) < 2:
            continue
        # A group of declared copies (including a possible anchor) has no
        # reportable pairs. Resolve the common target once for large graphs.
        anchor = targets.get(group[0]) or group[0]
        if all(name == anchor or targets.get(name) == anchor for name in group):
            continue
        group = sorted(group)
        group_shapes = {name: str(node_metrics.get(name, {}).get("run_pure_shape", "")) for name in group}
        if set(group_shapes.values()) == {"wrapper"}:
            continue
        for first, second in combinations(group, 2):
            left, right = targets.get(first), targets.get(second)
            if left == second or right == first or (left and left == right):
                continue
            first_shape = group_shapes.get(first, "")
            second_shape = group_shapes.get(second, "")
            if first_shape == second_shape == "wrapper":
                continue
            findings.append(
                HealthFinding(
                    code="GRAPH.SMELL.DUPLICATE_LOGIC",
                    severity="warning",
                    object_type="node",
                    object_id=f"{first},{second}",
                    failure_layer="implementation",
                    message=f"nodes appear to have duplicate run_pure logic: {first}, {second}",
                    suggested_fix_type="split_node",
                    details={
                        "nodes": [first, second],
                        "call_definitions": {name: types.get(name, "") for name in (first, second)},
                        "run_pure_shapes": {first: first_shape, second: second_shape},
                        "fingerprint": fingerprint,
                        "duplicate_group": group,
                        "suppression_hint": "If this duplicate is intentional, declare similar_to with relationship variant or copy and a reason on the config node.",
                    },
                )
            )
    return tuple(findings)


def duplicate_logic_findings(fingerprints, node_metrics, *, call_definitions=None, node_similarities=None):
    return _duplicate_logic_facts(fingerprints, node_metrics, call_definitions=call_definitions, node_similarities=node_similarities)


def _fingerprint_groups(fingerprints: Mapping[str, str]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for node_name, fingerprint in fingerprints.items():
        grouped.setdefault(fingerprint, []).append(node_name)
    return grouped


__all__ = ["duplicate_logic_findings"]
