"""Presentation declarations shared by the standard scheduling edge plugins."""
from vibeflow.core.descriptors.contributions import ContributionBuilder
from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.targets.shared.rule_support.plugin import BuiltinPlugin


def edge_plugin(name, source, *descriptors, bind=None, projectors=None):
    builder = ContributionBuilder(f"vibeflow.edges.{name}", source=source)
    bindings = {}
    for descriptor in descriptors:
        builder.add(descriptor)
        native = {**(projectors or {}), **({"bind": bind} if bind is not None else {})}
        if native:
            bindings[("edge_type", descriptor.id)] = native
    return BuiltinPlugin(builder.id, builder.finish(), bindings, source)


def standard_edge_runtime(target, package):
    kind, source = {
        "python": ("module", f"{package}.runtime"),
        "javascript": ("package", f"{package}:runtime.mjs"),
    }[target]
    return SourceLocator(kind, source, "decide")


CONDITION_LABEL = {"fill": "#eee6f9", "stroke": "#623da2", "text": "#623da2"}

SCHEDULING = {
    "line": {"stroke": "#37352f", "width": 2.4, "arrow": "filled"},
    "label": "正常流程",
    "condition_label": CONDITION_LABEL,
    "show_condition": True,
    "variants": (
        {"match": {"conditional": True}, "label": "条件触发", "line": {"stroke": "#623da2", "width": 3}},
        {"match": {"join": True}, "show_label": True, "branch_label": True, "label": "等待全部分支汇合", "line": {"stroke": "#006d77", "width": 3}},
        {"match": {"dispatch": "parallel"}, "show_label": True, "label": "并发分发", "line": {"stroke": "#006d77", "width": 3}},
        {"match": {"dispatch": "exclusive"}, "show_label": True, "label": "互斥分流", "line": {"stroke": "#623da2", "width": 3}},
        {"match": {"dispatch": "possible"}, "show_label": True, "label": "可能同时触发", "line": {"stroke": "#9a5b12", "width": 3, "dash": [4, 3]}},
    ),
    "shared_outlet": {
        "match": {"dispatch": "parallel", "conditional": True},
        "group_by": ["condition"], "show_condition": True,
        "label": "条件并发分发", "condition_label": CONDITION_LABEL,
        "line": {"stroke": "#623da2", "width": 3, "arrow": "none"},
        "junction": {"fill": "#006d77", "radius": 4},
    },
}
