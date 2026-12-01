"""Select a baked entry without graph compilation or source inspection."""
from dataclasses import replace

from vibeflow.core.workflows.entries import choose_entry


def project_block_entry(root, selected):
    active = set(selected.nodes)
    nodes = tuple(node for node in root.nodes if node.id in active)
    routes = tuple(route for route in root.routes if route.source in active and route.target in active)
    inputs, outputs = selected.contract(root)
    return replace(root, nodes=nodes, routes=routes, order=selected.nodes,
        entries=(selected.start,), exits=tuple(n for n in root.exits if n in active),
        inputs=inputs, outputs=outputs,
        required_features=tuple(sorted({feature for node in nodes for feature in node.required_features})))


def select_workflow_entry(plan, entry=None):
    declarations = {item.name: item for item in plan.named_entries}
    name = choose_entry(declarations, plan.default_entry, entry)
    if name is None:
        return plan
    selected = declarations[name]
    root = plan.root_block
    projected = project_block_entry(root, selected)
    included = {root.id: projected}

    def collect(block):
        for call in block.nodes:
            if call.child_block and call.child_block not in included:
                child = plan.block(call.child_block)
                included[child.id] = child
                collect(child)

    collect(projected)
    return replace(plan, blocks=tuple(included[b.id] for b in plan.blocks if b.id in included),
        named_entries=(), default_entry="", selected_entry=name)
