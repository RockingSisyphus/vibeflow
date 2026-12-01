"""FlowKind plugins installed for the JavaScript Target."""
import sys

from vibeflow.targets.shared.flow_discovery import flow_plugins


def builtin_flow_kinds():
    return tuple(plugin.contributions() for plugin in flow_plugins(sys.modules[__name__]))
