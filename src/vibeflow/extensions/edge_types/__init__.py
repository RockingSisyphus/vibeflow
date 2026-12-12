"""Standard EdgeType plugins installed by the Target applications."""
import sys

from vibeflow.targets.shared.flow_discovery import flow_plugins


def builtin_edge_types(target):
    return tuple(plugin.contributions(target) for plugin in flow_plugins(sys.modules[__name__]))
