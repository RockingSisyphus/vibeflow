from __future__ import annotations

from dataclasses import dataclass
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any, Callable, Mapping

from vibeflow.targets.shared.project_target import ProjectTarget


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RENAME_EXCHANGE = 2
_AT_FDCWD = -100
_MANIFEST_KEYS = frozenset({'format','abi_version','project_target','workflow_id','entry_mode',
    'entry','plan_sha256','files','target_metadata'})


@dataclass(frozen=True)
class AotPublishContract:
    project_target: ProjectTarget
    manifest_format: str
    validate_metadata: Callable[[Mapping[str, Any]], None]
    ignore_directory: Callable[[Path], bool] | None = None


class AotPublishError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def validate_owned_build_directory(
    directory: str | Path,
    *,
    contract: AotPublishContract,
) -> Mapping[str, Any]:
    """Verify that a replace target is exactly one intact AOT build."""

    manifest_format = contract.manifest_format
    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        raise AotPublishError(
            "VF_BUILD_REPLACE",
            f"output target is not a regular directory: {root}",
        )
    manifest_path = root / "vibeflow-build.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise AotPublishError(
            "VF_BUILD_REPLACE",
            "refusing to replace a directory without a regular VibeFlow AOT manifest",
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AotPublishError(
            "VF_BUILD_REPLACE",
            "refusing to replace a directory with an unreadable VibeFlow AOT manifest",
        ) from exc
    if not isinstance(manifest, Mapping):
        raise AotPublishError(
            "VF_BUILD_REPLACE",
            "VibeFlow AOT manifest must be a JSON object",
        )
    manifest_keys = set(manifest)
    if manifest_keys != _MANIFEST_KEYS:
        invalid_manifest(f"AOT manifest fields do not match {manifest_format}; rebuild with current tools")
    if manifest.get("format") != manifest_format:
        raise AotPublishError(
            "VF_BUILD_REPLACE",
            "refusing to replace a directory not owned by this VibeFlow AOT format",
        )
    require_manifest_text(manifest, "abi_version")
    if manifest.get("project_target") != contract.project_target:
        invalid_manifest(f"project_target must be {contract.project_target}")
    require_manifest_text(manifest, "workflow_id")
    if manifest.get("entry_mode") not in {"sync", "async"}:
        invalid_manifest("entry_mode must be 'sync' or 'async'")
    metadata = manifest.get("target_metadata")
    if not isinstance(metadata, Mapping):
        invalid_manifest("target_metadata must be an object")
    contract.validate_metadata(metadata)
    plan_hash = manifest.get("plan_sha256")
    if not is_sha256(plan_hash):
        invalid_manifest("plan_sha256 is invalid")

    raw_files = manifest.get("files")
    if not isinstance(raw_files, Mapping) or not raw_files:
        invalid_manifest("files must be a non-empty object")
    files: dict[str, str] = {}
    for raw_name, raw_hash in raw_files.items():
        if not isinstance(raw_name, str):
            invalid_manifest("file names must be strings")
        name = safe_manifest_path(raw_name)
        if name == "vibeflow-build.json":
            invalid_manifest("manifest must not hash itself")
        if not is_sha256(raw_hash):
            invalid_manifest(f"file hash is invalid: {name}")
        files[name] = raw_hash
    if len(files) != len(raw_files):
        invalid_manifest("file names are not canonical and unique")

    entry = manifest.get("entry")
    if not isinstance(entry, str):
        invalid_manifest("entry must be a string")
    entry = safe_manifest_path(entry)
    if entry not in files:
        invalid_manifest("entry is not listed in files")

    actual_files, actual_directories = _actual_tree(root, ignore_directory=contract.ignore_directory)
    expected_files = set(files)
    if actual_files != expected_files:
        missing = sorted(expected_files - actual_files)
        extra = sorted(actual_files - expected_files)
        raise AotPublishError(
            "VF_BUILD_REPLACE",
            (
                "refusing to replace a modified AOT directory; "
                f"missing={missing}, untracked={extra}"
            ),
        )
    expected_directories = _expected_directories(expected_files)
    if actual_directories != expected_directories:
        extra = sorted(actual_directories - expected_directories)
        missing = sorted(expected_directories - actual_directories)
        raise AotPublishError(
            "VF_BUILD_REPLACE",
            (
                "refusing to replace an AOT directory with untracked layout; "
                f"missing_dirs={missing}, untracked_dirs={extra}"
            ),
        )
    for name, expected_hash in files.items():
        path = root.joinpath(*PurePosixPath(name).parts)
        actual_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            raise AotPublishError(
                "VF_BUILD_REPLACE",
                f"refusing to replace a modified AOT file: {name}",
            )
    return manifest


def atomic_publish_directory(
    staging: str | Path,
    out_dir: str | Path,
    *,
    replace: bool,
    contract: AotPublishContract,
) -> None:
    """Publish a validated directory without a reader-visible missing window."""

    source = Path(staging)
    target = Path(out_dir)
    validate_owned_build_directory(
        source,
        contract=contract,
    )
    target_exists = os.path.lexists(target)
    if not target_exists:
        os.replace(source, target)
        return
    if not replace:
        raise AotPublishError(
            "VF_BUILD_EXISTS",
            f"output directory already exists: {target}",
        )
    validate_owned_build_directory(
        target,
        contract=contract,
    )
    _exchange_directories(source, target)


def _exchange_directories(source: Path, target: Path) -> None:
    if os.name != "posix" or not sys.platform.startswith("linux"):
        raise AotPublishError(
            "VF_BUILD_ATOMIC_REPLACE",
            (
                "this platform cannot atomically exchange non-empty build "
                "directories; the existing artifact was preserved"
            ),
        )
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise AotPublishError(
            "VF_BUILD_ATOMIC_REPLACE",
            (
                "renameat2(RENAME_EXCHANGE) is unavailable; the existing "
                "artifact was preserved"
            ),
        )
    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int
    result = renameat2(
        _AT_FDCWD,
        os.fsencode(source),
        _AT_FDCWD,
        os.fsencode(target),
        _RENAME_EXCHANGE,
    )
    if result == 0:
        return
    error_number = ctypes.get_errno()
    reason = os.strerror(error_number)
    hint = ""
    if error_number in {
        errno.ENOSYS,
        errno.EINVAL,
        errno.EXDEV,
        getattr(errno, "EOPNOTSUPP", errno.EINVAL),
    }:
        hint = "; atomic directory exchange is unsupported here"
    raise AotPublishError(
        "VF_BUILD_ATOMIC_REPLACE",
        (
            f"could not atomically exchange build directories: {reason}{hint}; "
            "the existing artifact was preserved"
        ),
    )


def _actual_tree(root: Path, *, ignore_directory: Callable[[Path], bool] | None) -> tuple[set[str], set[str]]:
    files: set[str] = set()
    directories: set[str] = set()
    for current, dir_names, file_names in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in tuple(dir_names):
            path = current_path / name
            if path.is_symlink():
                raise AotPublishError(
                    "VF_BUILD_REPLACE",
                    f"AOT build directory contains a symlink: {path}",
                )
            if ignore_directory is not None and ignore_directory(path):
                dir_names.remove(name)
                continue
            directories.add(path.relative_to(root).as_posix())
        for name in file_names:
            path = current_path / name
            if path.is_symlink() or not path.is_file():
                raise AotPublishError(
                    "VF_BUILD_REPLACE",
                    f"AOT build directory contains a non-regular file: {path}",
                )
            relative = path.relative_to(root).as_posix()
            if relative != "vibeflow-build.json":
                files.add(relative)
    return files, directories


def _expected_directories(files: set[str]) -> set[str]:
    directories: set[str] = set()
    for name in files:
        parent = PurePosixPath(name).parent
        while parent != PurePosixPath("."):
            directories.add(parent.as_posix())
            parent = parent.parent
    return directories


def is_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def validate_manifest_toolchain(value: object, *, keys: set[str]) -> None:
    if not isinstance(value, Mapping) or set(value) != keys:
        invalid_manifest("toolchain fields are invalid")
    for key in keys:
        require_manifest_text(value, key)


def safe_manifest_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or value.startswith("/")
        or "\\" in value
        or any(part in {"", ".", ".."} for part in path.parts)
        or path.as_posix() != value
    ):
        invalid_manifest(f"unsafe or non-canonical file name: {value!r}")
    return value


def require_manifest_text(value: Mapping[str, Any], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item:
        invalid_manifest(f"{key} must be a non-empty string")
    return item


def invalid_manifest(reason: str) -> None:
    raise AotPublishError(
        "VF_BUILD_REPLACE",
        f"invalid VibeFlow AOT manifest: {reason}",
    )


__all__ = [
    "AotPublishContract",
    "AotPublishError",
    "atomic_publish_directory",
    "validate_owned_build_directory",
]
