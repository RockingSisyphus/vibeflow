"""Python source Rule policy values and import restrictions."""
from __future__ import annotations

from dataclasses import dataclass, field
from vibeflow.targets.shared.quality_support.implementation import ImplementationLimits


_IMPLEMENTATION_DEFAULTS = ImplementationLimits()


BANNED_IMPORT_ROOTS = {
    "_thread",
    "boto3",
    "concurrent",
    "dotenv",
    "httpx",
    "multiprocessing",
    "nodriver",
    "os",
    "pathlib",
    "playwright",
    "psycopg2",
    "pymongo",
    "pymysql",
    "redis",
    "requests",
    "selenium",
    "shutil",
    "socket",
    "sqlalchemy",
    "sqlite3",
    "subprocess",
    "threading",
    "urllib",
}


BANNED_ATTR_CALLS = {
    "Path.read_bytes",
    "Path.read_text",
    "Path.rename",
    "Path.unlink",
    "Path.write_bytes",
    "Path.write_text",
    "httpx.get",
    "httpx.post",
    "os.getenv",
    "os.system",
    "requests.get",
    "requests.post",
    "socket.socket",
    "sqlite3.connect",
    "sqlalchemy.create_engine",
    "subprocess.call",
    "subprocess.Popen",
    "subprocess.run",
}


MUTATING_METHODS = {
    "append",
    "clear",
    "extend",
    "insert",
    "pop",
    "popitem",
    "remove",
    "setdefault",
    "sort",
    "update",
}


IMMUTABLE_CONSTANT_TYPES = (str, int, float, bool, type(None), tuple)


@dataclass(frozen=True)
class PurityPolicy:
    max_source_lines: int = _IMPLEMENTATION_DEFAULTS.max_source_lines
    max_source_bytes: int = _IMPLEMENTATION_DEFAULTS.max_source_bytes
    warn_source_lines: int | None = None
    warn_source_bytes: int | None = None
    allowed_import_roots: tuple[str, ...] = ()
    banned_import_roots: tuple[str, ...] = ()
    allowed_import_modules: tuple[str, ...] = ("urllib.parse", "vibeflow")
    banned_import_modules: tuple[str, ...] = ()
    configured_import_fields: frozenset[str] | None = field(default=None, compare=False, repr=False)
    max_functions: int | None = _IMPLEMENTATION_DEFAULTS.max_functions
    max_branches: int | None = _IMPLEMENTATION_DEFAULTS.max_branches
    max_nesting_depth: int | None = _IMPLEMENTATION_DEFAULTS.max_nesting_depth
    max_params: int | None = _IMPLEMENTATION_DEFAULTS.max_params
    max_contract_keys: int | None = _IMPLEMENTATION_DEFAULTS.max_contract_keys
    warn_call_chain_length: int = _IMPLEMENTATION_DEFAULTS.warn_call_chain_length
    max_call_chain_length: int = _IMPLEMENTATION_DEFAULTS.max_call_chain_length
    warn_dependency_chain_length: int = _IMPLEMENTATION_DEFAULTS.warn_dependency_chain_length
    max_dependency_chain_length: int = _IMPLEMENTATION_DEFAULTS.max_dependency_chain_length
