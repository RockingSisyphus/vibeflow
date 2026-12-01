"""JavaScript implementation of the Loop FlowKind."""
from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.extensions.loop import loop_plugin


def contributions():
    return loop_plugin(__file__, SourceLocator("package", __name__ + ":runtime.mjs", "executeLoop"))
