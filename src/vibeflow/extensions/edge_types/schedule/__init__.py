from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor
from vibeflow.core.edge_facts import EdgeFact, TARGET_TRIGGER
from vibeflow.extensions.edge_presentation import SCHEDULING, edge_plugin, standard_edge_runtime

from .._standard import CONFIG_SCHEMA, bind


def contributions(target):
    return edge_plugin("schedule", __file__, EdgeTypeDescriptor(
        "vibeflow.edge.schedule", "调度", produces=(EdgeFact(TARGET_TRIGGER),),
        runtime=standard_edge_runtime(target, __name__), config_schema=CONFIG_SCHEMA, presentation=SCHEDULING), bind=bind)
