"""FlowKind plugins installed for the JavaScript Target."""
import sys

from vibeflow.targets.shared.flow_discovery import flow_plugins


def _plugins():
    return flow_plugins(sys.modules[__name__])


def builtin_flow_kinds():
    return tuple(plugin.contributions() for plugin in _plugins())


def builtin_runtime_scopes():
    return tuple(plugin.RUNTIME for plugin in _plugins() if hasattr(plugin, "RUNTIME"))
