"""Python Concurrent FlowKind registration."""

from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.extensions.concurrent import concurrent_plugin


def contributions():
    return concurrent_plugin(__file__, SourceLocator("module", __name__ + ".runtime", "execute_group"))
