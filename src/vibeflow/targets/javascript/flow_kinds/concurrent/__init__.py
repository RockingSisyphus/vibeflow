"""JavaScript Concurrent FlowKind registration."""

from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.extensions.concurrent import concurrent_plugin


def contributions():
    return concurrent_plugin(__file__, SourceLocator("package", __name__ + ":runtime.mjs", "executeGroup"))
