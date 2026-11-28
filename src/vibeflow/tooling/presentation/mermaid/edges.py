"""Render edge roles and data labels from checked architecture facts."""


def edge_contract_label(edge, *, connector=" -> ", max_items=2):
    items = []
    for transfer in edge["transfers"]:
        provider = transfer["provider"]
        key, data_type = provider["key"].strip(), provider["type"].strip()
        name = provider.get("display_name", "").strip()
        identity = connector.join((key, data_type)) if key and data_type and key != data_type else data_type or key
        items.append(f"{name} (id: {identity})" if name and identity else name or identity)
    if len(items) > max_items:
        items = [*items[:max_items], f"+{len(items) - max_items} more"]
    return ", ".join(items)


def mermaid_edge_style(edge):
    if edge["schedule"]:
        return "stroke-width:4px"
    if edge["transfer"]:
        return "stroke-dasharray:6 4,stroke-width:2px"
    return ""
