from vibeflow.core.descriptors.edge_types import EdgeTypeDescriptor
from vibeflow.core.edge_facts import EdgeFact, TARGET_INPUT
from vibeflow.extensions.edge_presentation import CONDITION_LABEL, edge_plugin, standard_edge_runtime

from .._standard import CONFIG_SCHEMA, bind


def contributions(target):
    return edge_plugin("transfer", __file__, EdgeTypeDescriptor(
        "vibeflow.edge.transfer", "仅传递数据", produces=(EdgeFact(TARGET_INPUT),),
        runtime=standard_edge_runtime(target, __name__), config_schema=CONFIG_SCHEMA, presentation={
            "line": {"stroke": "#716c60", "width": 1.6, "dash": [7, 5], "arrow": "open"},
            "condition_label": CONDITION_LABEL,
            "show_label": True,
            "show_condition": True,
            "data_limit": 2,
        }), bind=bind)
