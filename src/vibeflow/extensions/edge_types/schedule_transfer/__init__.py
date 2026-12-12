from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor
from vibeflow.core.edge_facts import EdgeFact, TARGET_INPUT, TARGET_TRIGGER
from vibeflow.extensions.edge_presentation import SCHEDULING, edge_plugin, standard_edge_runtime

from .._standard import CONFIG_SCHEMA, bind


def contributions(target):
    return edge_plugin("schedule_transfer", __file__, EdgeTypeDescriptor(
        "vibeflow.edge.schedule_transfer", "调度并传输", produces=(EdgeFact(TARGET_TRIGGER), EdgeFact(TARGET_INPUT)),
        runtime=standard_edge_runtime(target, __name__), config_schema=CONFIG_SCHEMA,
        presentation={**SCHEDULING, "data_limit": 2}), bind=bind)
