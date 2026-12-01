"""Rule labels and selections used by offline node cards."""

from vibeflow.core.nodeset_dependencies import nodeset_call_target
from vibeflow.core.rules.selection import resolve_node_selection, selection_data


def preview_data(architecture, graph, descriptor):
    definitions = graph.nodeset_types

    def node_rules(body):
        records = {}
        for node in body.nodes:
            target = nodeset_call_target(node)
            nodeset = body.nodeset_types.get(target) or definitions.get(target)
            if nodeset is not None and node.link is None:
                rulesets = selection_data(nodeset.graph.rulesets)
                if rulesets:
                    records[node.id] = {"rulesets": rulesets}
                continue
            definition = descriptor(node.definition_id)
            if node.resolved_type is not None or getattr(definition, "type_descriptor", None) is not None:
                records[node.id] = {"rule_selection": resolve_node_selection(definition, node).to_dict()}
        return records

    rules = {"workflow": node_rules(graph)}
    for key, definition in definitions.items():
        body = definition.graph
        if body.single_call:
            target, = body.nodes
            view_key = "node:" + target.definition_id
        else:
            view_key = "nodeset:" + key
        rules[view_key] = node_rules(body)
    return {"architecture": architecture, "node_rules": rules}
