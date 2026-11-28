"""In-memory Python plugin protocols and registry semantics.

This module is the Python Target boundary for plugin objects.  It deliberately
does not discover configuration files, alter ``sys.path`` or import project
modules; those operations remain in the outer loading layer.
"""

from __future__ import annotations
from vibeflow.core.rules.selection import selection_data


from vibeflow.targets.python.runtime.errors import attach_error, is_cancellation
from contextlib import contextmanager
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Callable, Mapping, Protocol

from vibeflow.core.findings import HealthFinding
from vibeflow.core.descriptors import PluginDescriptor as ResourceDescriptor


class CompilerPlugin(Protocol):
    name: str
    priority: int


class RuntimePlugin(Protocol):
    name: str
    priority: int


@dataclass(frozen=True)
class PluginDescriptor:
    name: str
    plugin_type: str
    priority: int
    scope: str
    source: str
    class_name: str = "Plugin"
    declaration: ResourceDescriptor | None = None
    config_keys: tuple[str, ...] = ()
    root_id: str = ""
    root_path: str = ""
    source_path: str = ""
    rulesets: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        payload = {
            "name": self.name,
            "type": self.plugin_type,
            "priority": self.priority,
            "scope": self.scope,
            "source": self.source,
            "rulesets": selection_data(self.rulesets),
        }
        if self.root_id:
            payload["root_id"] = self.root_id
        if self.root_path:
            payload["root_path"] = self.root_path
        if self.source_path:
            payload["source_path"] = self.source_path
        return payload


class PluginRegistry:
    """Register already-created Python plugins in deterministic hook order."""

    def __init__(self) -> None:
        self._plugins: dict[str, list[object]] = {
            "compiler": [],
            "runtime": [],
        }
        self._descriptors: dict[int, PluginDescriptor] = {}

    def register(
        self,
        plugin: object,
        *,
        plugin_type: str = "runtime",
        name: str | None = None,
        priority: int | None = None,
        scope: str = "project",
        source: str = "manual",
        class_name: str = "Plugin",
        declaration: ResourceDescriptor | None = None,
        config_keys: tuple[str, ...] = (),
        root_id: str = "",
        root_path: str = "",
        source_path: str = "",
        conflict: str = "error",
        rulesets: tuple[str, ...] = (),
    ) -> None:
        normalized_type = _normalize_type(plugin_type)
        plugin_name = str(
            name or getattr(plugin, "name", plugin.__class__.__name__)
        ).strip()
        if not plugin_name:
            raise ValueError("plugin name cannot be empty")
        plugin_priority = int(
            priority if priority is not None else getattr(plugin, "priority", 100)
        )
        if conflict not in {"error", "replace"}:
            raise ValueError("plugin conflict must be error or replace")
        existing = [
            item
            for item in self._plugins[normalized_type]
            if _plugin_name(item) == plugin_name
        ]
        if existing and conflict == "error":
            raise ValueError(f"duplicate {normalized_type} plugin: {plugin_name}")
        if existing and conflict == "replace":
            self._plugins[normalized_type] = [
                item
                for item in self._plugins[normalized_type]
                if _plugin_name(item) != plugin_name
            ]
        setattr(plugin, "name", plugin_name)
        setattr(plugin, "priority", plugin_priority)
        setattr(plugin, "scope", scope)
        self._plugins[normalized_type].append(plugin)
        self._plugins[normalized_type].sort(
            key=lambda item: (
                int(getattr(item, "priority", 100)),
                _plugin_name(item),
            )
        )
        self._descriptors[id(plugin)] = PluginDescriptor(
            plugin_name,
            normalized_type,
            plugin_priority,
            scope,
            source,
            class_name,
            declaration,
            tuple(config_keys),
            root_id,
            root_path,
            source_path,
            tuple(rulesets),
        )

    def compiler_plugins(self) -> tuple[object, ...]:
        return tuple(self._plugins["compiler"])

    def runtime_plugins(self) -> tuple[object, ...]:
        return tuple(self._plugins["runtime"])

    def completion(self, instance):
        import inspect
        declaration = self._descriptors[id(instance)].declaration
        if declaration is not None:
            return declaration.implementations[0].completion
        from vibeflow.targets.python.runtime.options import HookPlan
        hooks = (*HookPlan.__dataclass_fields__, 'dispose')
        return 'suspend' if any(inspect.iscoroutinefunction(getattr(instance,name,None)) for name in hooks) else 'immediate'

    def descriptors(self) -> tuple[PluginDescriptor, ...]:
        ordered: list[PluginDescriptor] = []
        for plugin_type in ("compiler", "runtime"):
            for plugin in self._plugins[plugin_type]:
                ordered.append(self._descriptors[id(plugin)])
        return tuple(ordered)

    def to_dict(self) -> dict[str, object]:
        return {
            "plugins": [descriptor.to_dict() for descriptor in self.descriptors()]
        }



def dispose_instances(instances, *, primary=None):
    """Release every owned instance, preserving an existing execution failure."""
    errors = []
    for instance in reversed(tuple(instances)):
        dispose = getattr(instance, "dispose", None)
        if callable(dispose):
            try:
                from vibeflow.targets.python.runtime.completion import immediate
                immediate(dispose())
            except BaseException as error:
                errors.append(error)
    if primary is not None:
        for error in errors:
            primary.add_note(f"plugin disposal failed: {error}")
        if errors:
            for error in errors:
                attach_error(primary, error)
    elif errors:
        if len(errors) == 1:
            raise errors[0]
        raise BaseExceptionGroup("plugin disposal failed", errors)


def create_lifecycle_plugin(registry, descriptor, factory, context, *, owned_instances=None, **metadata):
    """Create and adopt one native instance, releasing it if adoption fails."""
    import inspect
    instance = factory(context)
    if inspect.isawaitable(instance):
        if inspect.iscoroutine(instance):
            instance.close()
        raise ValueError("Python lifecycle factories must return an instance synchronously")
    if instance is None:
        raise ValueError("lifecycle factory must return an instance")
    if owned_instances is not None:
        owned_instances.append(instance)
    try:
        from vibeflow.targets.python.runtime.options import HookPlan
        hooks = (*HookPlan.__dataclass_fields__, "dispose") if descriptor.plugin_type == 'runtime' else ("before_compile", "after_compile", "dispose")
        asynchronous = any(inspect.iscoroutinefunction(getattr(instance, name, None)) for name in hooks)
        completion = descriptor.implementations[0].completion
        if asynchronous and completion != 'suspend':
            raise ValueError('asynchronous lifecycle requires completion suspend')
        if descriptor.plugin_type == 'compiler' and completion != 'immediate':
            raise ValueError('compiler lifecycle must use immediate completion')
        registry.register(instance,plugin_type=descriptor.plugin_type,name=descriptor.id,
            priority=descriptor.priority,declaration=descriptor,**metadata)
    except BaseException as error:
        if owned_instances is None:
            dispose_instances((instance,),primary=error)
        raise
    return instance


@dataclass(frozen=True)
class LifecycleBinding:
    descriptor: ResourceDescriptor
    resolve_factory: Callable[[], Callable]
    config: Mapping[str, object]
    source_path: str = ""


def instantiate_lifecycle(bindings, *, workflow_id, config_path, owned=None):
    from vibeflow.core.descriptors.json_values import freeze_mapping

    result = PluginRegistry()
    instances = [] if owned is None else owned
    try:
        for binding in bindings:
            descriptor = binding.descriptor
            context = freeze_mapping({"config": binding.config, "workflow_id": workflow_id,
                                      "config_path": str(config_path)}, field_name="plugin.context")
            implementation = descriptor.implementations[0]
            create_lifecycle_plugin(
                result, descriptor, binding.resolve_factory(), context, owned_instances=instances,
                source=implementation.source.ref, class_name=implementation.source.export or "",
                config_keys=tuple(binding.config), source_path=binding.source_path, rulesets=descriptor.rulesets,
            )
    except BaseException as error:
        if owned is None:
            dispose_instances(instances, primary=error)
        raise
    return result


def release_plugins(plugin_registry, *, plugin_type, primary=None):
    instances = plugin_registry.runtime_plugins() if plugin_type == "runtime" else plugin_registry.compiler_plugins()
    dispose_instances(instances, primary=primary)


def release_runtime_plugins(plugin_registry, *, primary=None):
    release_plugins(plugin_registry, plugin_type="runtime", primary=primary)


@contextmanager
def _confirm_disposal_outcome(primary, signal):
    try:
        yield
    except BaseException as error:
        if primary is None and signal is not None and is_cancellation(signal.error):
            raise signal.record_error(error, cleanup=True) from None
        raise
    if primary is None and signal is not None and is_cancellation(signal.error):
        raise signal.error


@contextmanager
def plugin_lifetime(plugin_registry, *, plugin_type="runtime", signal=None):
    """Release owned plugins without replacing an execution failure."""
    primary = None
    try:
        yield plugin_registry
    except BaseException as error:
        primary = error
        raise
    finally:
        with _confirm_disposal_outcome(primary, signal):
            release_plugins(plugin_registry, plugin_type=plugin_type, primary=primary)


@asynccontextmanager
async def plugin_lifetime_async(plugin_registry, *, signal=None):
    primary = None
    try:
        yield plugin_registry
    except BaseException as error:
        primary = error
        raise
    finally:
        with _confirm_disposal_outcome(primary, signal):
            await dispose_instances_async(plugin_registry.runtime_plugins(), primary=primary,
                                          completion_for=plugin_registry.completion)


async def dispose_instances_async(instances, *, primary=None, completion_for=None):
    from vibeflow.targets.python.runtime.async_support import finish_cleanup
    from vibeflow.targets.python.runtime.completion import suspended
    import asyncio
    cancelled = None
    errors = []
    for instance in reversed(tuple(instances)):
        dispose = getattr(instance, "dispose", None)
        if callable(dispose):
            try:
                value = dispose()
                if completion_for is not None and completion_for(instance) == 'immediate':
                    from vibeflow.targets.python.runtime.completion import immediate
                    immediate(value)
                else:
                    await finish_cleanup(suspended(value))
            except asyncio.CancelledError as error:
                cancelled = error
                errors.extend(getattr(error, "cleanup_errors", ()))
            except BaseException as error:
                errors.append(error)
    if primary is not None:
        for error in errors:
            attach_error(primary, error)
    elif cancelled is not None:
        cancelled.cleanup_errors = errors
        raise cancelled
    elif errors:
        raise BaseExceptionGroup("plugin disposal failed", errors)


async def create_plugins_async(factory):
    """Factories stay synchronous; partial construction still has async cleanup."""
    owned = []
    try:
        return factory(owned)
    except BaseException as error:
        await dispose_instances_async(owned, primary=error)
        raise


def plugin_error(
    rule_id: str,
    message: str,
    object_id: str,
    *,
    details: Mapping[str, object] | None = None,
) -> HealthFinding:
    fields: dict[str, object] = {
        "rule_id": rule_id,
        "severity": "error",
        "object_type": "plugin",
        "object_id": object_id,
        "failure_layer": "plugin",
        "message": message,
        "suggested_fix_type": "fix_plugin",
        "details": dict(details or {}),
    }
    return HealthFinding(**fields)


def _plugin_name(plugin: object) -> str:
    return str(getattr(plugin, "name", plugin.__class__.__name__))


def _normalize_type(value: str) -> str:
    normalized = str(value).strip().lower()
    if normalized == "boundary":
        raise ValueError("boundary plugins are removed; use runtime plugins")
    if normalized not in {"compiler", "runtime"}:
        raise ValueError(f"unknown plugin type: {value}")
    return normalized

__all__ = [
    "CompilerPlugin",
    "PluginDescriptor",
    "PluginRegistry",
    "RuntimePlugin",
    "plugin_error",
]
