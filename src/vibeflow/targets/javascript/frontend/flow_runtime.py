"""Resolve selected FlowKind and EdgeType runtime sources for JavaScript."""
from collections.abc import Callable, Mapping
from pathlib import Path

from vibeflow.block_compiler.model import SourceRef, WorkflowPlan
from vibeflow.targets.javascript.frontend.errors import AotPlanError


FlowRuntimeSources = Mapping[SourceRef, tuple[str, str]]


def runtime_audit_fields(plan: WorkflowPlan, sources: FlowRuntimeSources) -> dict:
    scopes = {call.flow_runtime for block in plan.blocks for call in block.nodes if call.flow_runtime is not None}
    return {
        "flowRuntimeExports": [
            {"module": module, "export": exported, "scope": source in scopes}
            for source, (module, exported) in sources.items()
        ],
        "flowRuntimeAsyncCleanup": plan.entry_mode == "async",
    }


def resolve_flow_runtimes(
    plan: WorkflowPlan, *, project_root: str | Path, package_file: Callable[[str, str], Path],
) -> FlowRuntimeSources:
    modules: dict[SourceRef, tuple[str, str]] = {}
    for block in plan.blocks:
        for route in block.routes:
            if route.runtime not in modules:
                location = ".".join((*block.path, f"{route.source} -> {route.target}"))
                path = _runtime_module(route.runtime, project_root, location, package_file)
                modules[route.runtime] = (str(path), route.runtime.export)
        for node in block.nodes:
            location = ".".join((*block.path, node.id))
            for source in (node.flow_runtime, node.composite_runtime):
                if source is not None and source not in modules:
                    path = _runtime_module(source, project_root, location, package_file)
                    modules[source] = (str(path), source.export)
    return modules


def _runtime_module(source: SourceRef, project_root, location, package_file) -> Path:
    if source.kind == "file":
        path = (Path(project_root) / source.ref).resolve()
    elif source.kind == "package":
        package, _, resource = source.ref.partition(":")
        if not package or not resource:
            raise _invalid(location, f"expected a package:resource locator, got {source.ref!r}")
        try:
            path = package_file(package, resource).resolve()
        except (ImportError, OSError, TypeError, ValueError) as exc:
            raise _invalid(location, f"cannot resolve runtime module {source.ref}") from exc
    else:
        raise _invalid(location, f"unsupported runtime source kind {source.kind!r}")
    if not path.is_file() or path.suffix not in {".js", ".mjs", ".ts", ".mts", ".cjs", ".cts"}:
        raise _invalid(location, f"expected a JavaScript or TypeScript runtime file: {path}")
    return path


def _invalid(location, detail):
    return AotPlanError(f"JavaScript FlowKind runtime at '{location}': {detail}", code="VF_AOT_FLOW_RUNTIME")
