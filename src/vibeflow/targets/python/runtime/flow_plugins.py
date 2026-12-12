"""Bind Python flow scopes to the lifetime of an ordinary node invocation."""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Callable

from vibeflow.core.findings import HealthFinding
from vibeflow.core.descriptors.models import SourceLocator

from vibeflow.targets.python.runtime.errors import finish_actions, preserve_failure
from vibeflow.targets.python.sdk.identity import resolve_module_source
from vibeflow.targets.python.sdk.source_namespace import source_namespace


@dataclass(frozen=True)
class FlowRuntimeContext:
    node: str
    definition_id: str
    path: str
    state: dict
    emit: Callable
    lease_details: Callable
    on_failure: Callable


@dataclass
class FlowRunState:
    emit: Callable
    values: dict = field(default_factory=dict)
    failure_hooks: dict = field(default_factory=dict)

    def report_failure(self, failure):
        callbacks = tuple(self.failure_hooks.values())
        self.failure_hooks.clear()
        finish_actions(partial(report, failure) for report in callbacks)


class FlowRuntimeBindingError(ValueError):
    code = "FLOW.RUNTIME.BINDING"


@dataclass(frozen=True)
class CheckedFlowSource:
    locator: SourceLocator
    environment_path: Path | None = None


def resolve_runtime_source(reference, roots):
    if reference.kind == "file":
        path = (roots[0] / reference.ref).resolve() if roots else Path(reference.ref).resolve()
        if not any(path.is_relative_to(root) for root in roots):
            raise FlowRuntimeBindingError(f"Python flow runtime source is outside the workflow roots: {path}")
        if not path.is_file():
            raise FlowRuntimeBindingError(f"Python flow runtime source is missing: {path}")
        return CheckedFlowSource(SourceLocator("file", str(path), reference.export))
    if reference.kind in {"module", "package"}:
        try:
            path, local = resolve_module_source(reference.ref, roots)
        except ValueError as cause:
            raise FlowRuntimeBindingError(str(cause)) from cause
        if local:
            return CheckedFlowSource(SourceLocator("file", str(path), reference.export))
        return CheckedFlowSource(reference, path)
    raise FlowRuntimeBindingError(f"unsupported Python flow runtime source kind: {reference.kind!r}")


def check_flow_sources(execution, *, source_roots):
    """Resolve portable locators without importing FlowKind runtime modules."""
    roots = tuple(Path(root).resolve() for root in source_roots)
    resolved = {}
    findings = []
    for path, plan in execution.flow_executions.items():
        for reference in plan.sources():
            try:
                if reference not in resolved:
                    resolved[reference] = resolve_runtime_source(reference, roots)
            except FlowRuntimeBindingError as error:
                findings.append(HealthFinding(
                    code=error.code, severity="error", object_type="node",
                    object_id=".".join(path), failure_layer="source", message=str(error),
                    details={"call_path": list(path), "runtime": reference.to_dict()},
                ))
    return resolved, tuple(findings)


def bind_flow_runtime(reference, *, roots, namespaces):
    try:
        if reference.kind == "file":
            path = Path(reference.ref)
            owner = next((root for root in roots if path.is_relative_to(root)), None)
            if owner is None:
                raise FlowRuntimeBindingError(f"Python flow runtime source is outside the workflow roots: {path}")
            handler = source_namespace(owner, namespaces=namespaces, source_roots=roots).load(path)
        elif reference.kind in {"module", "package"}:
            handler = import_module(reference.ref)
        else:
            raise FlowRuntimeBindingError(f"unsupported Python flow runtime source kind: {reference.kind!r}")
        for member in reference.export.split("."):
            handler = getattr(handler, member)
    except (ImportError, AttributeError) as cause:
        raise FlowRuntimeBindingError(f"cannot bind Python flow runtime '{reference.ref}:{reference.export}': {cause}") from cause
    if not callable(handler):
        raise FlowRuntimeBindingError(f"Python flow runtime is not callable: {reference.ref}:{reference.export}")
    return handler


@contextmanager
def frame_flow_scope(runtime, frame):
    if frame.flow_scope is None or frame.is_planned:
        yield
        return
    scope = frame.flow_scope(_context(runtime, frame.id, frame.definition_id))
    scope.__enter__()
    try:
        yield
    except BaseException as error:
        with preserve_failure(error):
            scope.__exit__(type(error), error, error.__traceback__)
        raise
    else:
        scope.__exit__(None, None, None)


def _context(runtime, node, definition_id):
    state = runtime._flow_scopes
    path = runtime._trace_event_path((node,))

    def on_failure(key, callback):
        details = context.lease_details()

        def emit(kind, name, definition, **event):
            state.emit(kind, name, definition, path=(*path[:-1], name), **event)

        observer = replace(context, emit=emit, lease_details=lambda: dict(details))
        state.failure_hooks[key] = partial(callback, observer)

    context = FlowRuntimeContext(node, definition_id, ".".join(path), state.values,
                                 runtime._record_runtime_event, runtime._lease_details, on_failure)
    return context
