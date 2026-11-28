"""Bind selected compiler/runtime plugins at their native lifecycle boundaries."""

from functools import partial

from vibeflow.targets.python.project.plugins import LifecycleBinding, instantiate_lifecycle
from vibeflow.targets.python.sdk.loading import source_paths


def select_lifecycle_bindings(registry, *, plugin_types):
    loaded = registry.prepared_resources
    bindings = []
    for selection in loaded.lifecycle_selections:
        if selection.get("status") == "planned":
            continue
        descriptor = loaded.catalogs.plugins.require(selection["id"])
        if loaded.resource_use is not None and not loaded.resource_use.allows("plugin", descriptor.id):
            continue
        if descriptor.plugin_type in plugin_types:
            bindings.append(LifecycleBinding(
                descriptor, partial(_resolve_factory, registry, descriptor), selection["config"],
                source_path=loaded.catalogs.plugins.source_for(descriptor.id),
            ))
    return tuple(bindings)


def _resolve_factory(registry, descriptor):
    factory = registry.direct_bindings.get(("plugin", descriptor.id))
    if factory is not None:
        return factory
    from vibeflow.tooling.application.python.project.declarations import _load_rule_handler, _implementation_path

    root = registry.resource_roots[("plugins", descriptor.id)]
    source = descriptor.implementations[0].source
    return _load_rule_handler(_implementation_path(source.kind, source.ref, root.path, registry.source_roots),
                              source.export, root, registry)


def lifecycle_registry(registry, *, workflow_id, config_path, plugin_types):
    bindings = select_lifecycle_bindings(registry, plugin_types=plugin_types)
    with source_paths(registry.source_roots):
        return instantiate_lifecycle(bindings, workflow_id=workflow_id, config_path=config_path)


def checked_runtime_plugins(factory, *, config_path, effective_policy, run_dir):
    """Report a native factory failure using the checked-run error contract."""
    from pathlib import Path
    from vibeflow.tooling.application.python.reports import _workspace_error_report
    from vibeflow.tooling.application.python.execution import (CheckedRunError, CheckedRunResult, _write_refused_artifacts)
    try:
        return factory()
    except Exception as error:
        health = _workspace_error_report("PLUGIN.FACTORY.LOAD", str(error), Path(config_path), effective_policy)
        _write_refused_artifacts(run_dir, health)
        raise CheckedRunError("run refused: runtime plugin creation failed",
            CheckedRunResult(run_dir.name, run_dir, health)) from error
