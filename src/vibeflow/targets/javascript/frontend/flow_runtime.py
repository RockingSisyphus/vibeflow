"""Resolve selected FlowKind runtime sources for JavaScript."""
from importlib.resources import files
from pathlib import Path
from typing import Mapping

from vibeflow.block_compiler.model import SourceRef, WorkflowPlan
from vibeflow.targets.javascript.frontend.errors import AotPlanError


FlowRuntimeSources = Mapping[SourceRef, tuple[str, str]]


def resolve_flow_runtimes(plan: WorkflowPlan, *, project_root: str | Path = ".") -> FlowRuntimeSources:
    modules: dict[SourceRef, tuple[str, str]] = {}
    for block in plan.blocks:
        for node in block.nodes:
            location = ".".join((*block.path, node.id))
            for source in (node.flow_runtime, node.composite_runtime):
                if source is not None and source not in modules:
                    modules[source] = (str(_runtime_module(source, project_root, location)), source.export)
    return modules


def _runtime_module(source: SourceRef, project_root, location) -> Path:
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


def _invalid(location, detail):
    return AotPlanError(f"JavaScript FlowKind runtime at '{location}': {detail}", code="VF_AOT_FLOW_RUNTIME")
