"""Python AOT metadata and publishing contract."""
from pathlib import Path
from typing import Any, Mapping

from vibeflow.targets.shared.aot_publish import (
    AotPublishContract, invalid_manifest, require_manifest_text,
    safe_manifest_path, validate_manifest_toolchain,
)


PYTHON_AOT_FORMAT = "vibeflow.aot-build.v16"


def _validate_target_metadata(value: Mapping[str, Any]) -> None:
    if set(value) != {"target", "profile", "toolchain", "bindings"} or value["target"] != "python" or value["profile"] != "python-package":
        invalid_manifest("invalid Python package metadata")
    require_manifest_text(value, "bindings")
    safe_manifest_path(value["bindings"])
    validate_manifest_toolchain(value["toolchain"], keys={"python"})


def _ignore_bytecode_cache(path: Path) -> bool:
    if path.name != "__pycache__":
        return False
    if any(item.is_symlink() or not item.is_file() or item.suffix != ".pyc" for item in path.iterdir()):
        invalid_manifest(f"untracked files in Python bytecode cache: {path}")
    return True


PYTHON_AOT = AotPublishContract("python", PYTHON_AOT_FORMAT, _validate_target_metadata, _ignore_bytecode_cache)
