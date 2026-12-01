"""Resolve selected FlowKind runtime sources for JavaScript."""
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Mapping

from vibeflow.block_compiler.model import SourceRef, WorkflowPlan
from vibeflow.targets.javascript.flow_kinds import builtin_runtime_scopes
from vibeflow.targets.javascript.frontend.errors import AotPlanError


@dataclass(frozen=True)
class FlowRuntimeSources:
    inline: tuple[str, ...]
    modules: Mapping[SourceRef, tuple[str, str]]


def resolve_flow_runtimes(plan: WorkflowPlan, *, project_root: str | Path = ".") -> FlowRuntimeSources:
    supported_scopes = tuple(runtime.to_dict() for runtime in builtin_runtime_scopes())
    inline: dict[tuple[str, str], str] = {}
    modules: dict[SourceRef, tuple[str, str]] = {}
    for block in plan.blocks:
        for node in block.nodes:
            location = ".".join((*block.path, node.id))
            scope = node.flow_runtime
            if scope is not None:
                if scope.to_dict() not in supported_scopes:
                    raise AotPlanError(f"JavaScript has no binding for the FlowKind runtime at {location}",
                                       code="TARGET.FEATURE.UNSUPPORTED")
                _read_inline(inline, "vibeflow.targets.javascript.flow_kinds", scope.ref, location)
            source = node.composite_runtime
            if source is None or source in modules:
                continue
            modules[source] = (str(_composite_module(source, project_root, location)), source.export)
    return FlowRuntimeSources(tuple(inline.values()), modules)


def _composite_module(source: SourceRef, project_root, location) -> Path:
    if source.kind == "file":
        path = (Path(project_root) / source.ref).resolve()
    elif source.kind == "package":
        package, _, resource = source.ref.partition(":")
        if not package or not resource:
            raise _invalid(location, f"expected a package:resource locator, got {source.ref!r}")
        try:
            path = Path(files(package).joinpath(resource)).resolve()
        except (ImportError, OSError, TypeError, ValueError) as exc:
            raise _invalid(location, f"cannot resolve runtime module {source.ref}") from exc
    else:
        raise _invalid(location, f"unsupported runtime source kind {source.kind!r}")
    if not path.is_file() or path.suffix not in {".js", ".mjs", ".ts", ".mts", ".cjs", ".cts"}:
        raise _invalid(location, f"expected a JavaScript or TypeScript runtime file: {path}")
    return path


def _read_inline(inline, package, resource, location):
    key = package, resource
    if key in inline:
        return
    try:
        inline[key] = files(package).joinpath(resource).read_text(encoding="utf-8")
    except (ImportError, OSError, TypeError, UnicodeError) as exc:
        raise _invalid(location, f"cannot read runtime module {package}:{resource}: {exc}") from exc


def _invalid(location, detail):
    return AotPlanError(f"JavaScript FlowKind runtime at '{location}': {detail}", code="VF_AOT_FLOW_RUNTIME")
