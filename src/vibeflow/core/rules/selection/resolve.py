"""The single precedence rule for static, inherited and explicit choices."""
from vibeflow.core.rules.selection.dynamic import explicit_selection
from vibeflow.core.rules.selection.models import RuleSelection
from vibeflow.core.rules.selection.static import workflow_defaults


def resolve_graph_selection(graph, *, rulesets, path=(), parent=None):
    defaults = parent.references if parent is not None else workflow_defaults(rulesets)
    explicit = explicit_selection(graph)
    if explicit is not None:
        return RuleSelection(explicit, "dynamic", "/".join(path) or "pipeline", defaults)
    if parent is not None:
        return RuleSelection(defaults, "inherited", parent.origin)
    return RuleSelection(defaults, "static", "workflow_defaults")


def resolve_node_selection(descriptor, call=None):
    planned_type = getattr(call, "resolved_type", None)
    node_type = planned_type if planned_type is not None else getattr(descriptor, "type_descriptor", None)
    type_defaults = node_type.rulesets if node_type is not None else ()
    node_override = explicit_selection(descriptor) if descriptor is not None and planned_type is None else None
    call_override = explicit_selection(call) if call is not None else None
    provenance = dict(type_defaults=type_defaults, node_override=node_override, call_override=call_override)
    defaults = node_override if node_override is not None else type_defaults
    if call_override is not None:
        return RuleSelection(call_override, "dynamic", call.id, defaults, origin_kind="call", **provenance)
    if node_override is not None:
        return RuleSelection(defaults, "static", descriptor.id, type_defaults, origin_kind="node", **provenance)
    return RuleSelection(defaults, "static", node_type.id if node_type is not None else "",
                         origin_kind="node_type", **provenance)
