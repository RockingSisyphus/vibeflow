"""Pure Python Target policy calculation.

The functions in this module operate only on in-memory values.  These are native Rule defaults; project policy files and merging are retired.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping

from vibeflow.targets.shared.quality_support.policy_data import COMMON_POLICY_DATA, implementation_limit_options
from vibeflow.targets.python.rules.node.policy import PurityPolicy


DEFAULT_POLICY_DATA: dict[str, Any] = {
    **deepcopy(COMMON_POLICY_DATA),
    "imports": {},
}


@dataclass(frozen=True)
class EffectivePolicy:
    data: dict[str, Any]
    sources: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = deepcopy(self.data)
        payload["sources"] = list(self.sources)
        return payload

    def to_purity_policy(self) -> PurityPolicy:
        imports = self.data.get("imports", {})
        return PurityPolicy(
            **implementation_limit_options(self.data),
            configured_import_fields=frozenset(imports),
            allowed_import_roots=tuple(imports.get("allowed_roots", ())),
            banned_import_roots=tuple(imports.get("banned_roots", ())),
            allowed_import_modules=tuple(imports.get("allowed_modules", ())),
            banned_import_modules=tuple(imports.get("banned_modules", ())),
        )


def default_effective_policy() -> EffectivePolicy:
    return EffectivePolicy(deepcopy(DEFAULT_POLICY_DATA), ("kernel.default_policy",))


__all__ = ["DEFAULT_POLICY_DATA", "EffectivePolicy", "default_effective_policy"]
