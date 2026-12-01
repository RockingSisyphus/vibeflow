"""The ordinary call kind and the built-in NodeTypes that use it."""

from vibeflow.targets.shared.flow_plugin import builtin_flow_plugin


def contributions():
    return builtin_flow_plugin(__file__, "process", (
        ("process", "Process", "process", {"shape": "rect", "parallel_shape": "dbl-circ"}),
        ("io", "IO", "io", {"shape": "lean-r"}),
        ("host_io", "Host IO", "python_io", {"shape": "lean-r"}),
        ("document", "Document", "document",
         {"shape": "doc", "fill": "#f0fdf4", "stroke": "#16a34a", "text": "#14532d"}),
        ("data_store", "Data Store", "data_store", {"shape": "cyl"}),
        ("preparation", "Preparation", "process", {"shape": "hex"}),
    ))
