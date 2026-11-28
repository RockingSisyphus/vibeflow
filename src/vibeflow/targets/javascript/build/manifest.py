"""JavaScript AOT metadata and publishing contract."""
from typing import Any, Mapping

from vibeflow.targets.javascript.frontend.contracts import PROFILES, TARGETS
from vibeflow.targets.javascript.frontend.plugin_descriptors import PLUGIN_ABI_VERSION
from vibeflow.targets.shared.aot_publish import (
    AotPublishContract, invalid_manifest, is_sha256, validate_manifest_toolchain,
)


BUILD_MANIFEST_FORMAT = "vibeflow.aot-build.v6"


def _validate_target_metadata(value: Mapping[str, Any]) -> None:
    if set(value) != {"target", "profile", "toolchain", "external_packages", "plugin_abi_version", "plugins"}:
        invalid_manifest("invalid JavaScript metadata fields")
    if value["target"] not in TARGETS or value["profile"] not in PROFILES:
        invalid_manifest("invalid JavaScript target or profile")
    if value["plugin_abi_version"] != PLUGIN_ABI_VERSION:
        invalid_manifest("plugin_abi_version is invalid")
    validate_manifest_toolchain(value["toolchain"], keys={"node", "typescript", "esbuild"})
    _validate_plugins(value["plugins"])
    external = value["external_packages"]
    if not isinstance(external, list) or any(not isinstance(item, str) or not item for item in external) or external != sorted(set(external)):
        invalid_manifest("external_packages must be sorted unique strings")


def _validate_plugins(value: Any) -> None:
    if not isinstance(value, Mapping) or set(value) != {
        "active",
        "annotations",
        "declared",
        "planned",
    }:
        invalid_manifest("plugins must contain the canonical plugin fields")
    for field in (
        "active",
        "annotations",
        "declared",
        "planned",
    ):
        if not isinstance(value.get(field), list):
            invalid_manifest(f"plugins.{field} must be a list")
    for field in ("active", "declared"):
        for item in value[field]:
            if not isinstance(item, Mapping):
                invalid_manifest(f"plugins.{field} entries must be objects")
            plugin_id = item.get("id")
            config_hash = item.get("config_hash")
            if not isinstance(plugin_id, str) or not plugin_id:
                invalid_manifest(f"plugins.{field} plugin id is invalid")
            if not is_sha256(config_hash):
                invalid_manifest(
                    f"plugins.{field} config_hash is invalid"
                )
            if item.get("status") == "implemented":
                source_hash = item.get("source_hash")
                if not is_sha256(source_hash):
                    invalid_manifest(
                        f"plugins.{field} source_hash is invalid"
                    )


JAVASCRIPT_AOT = AotPublishContract("javascript", BUILD_MANIFEST_FORMAT, _validate_target_metadata)
