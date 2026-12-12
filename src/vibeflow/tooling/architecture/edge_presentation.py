"""Resolve portable EdgeType presentation against published graph facts."""
from vibeflow.core.descriptors.json_values import thaw_json


def resolve_edge_presentation(descriptor, facts):
    values = thaw_json(descriptor.presentation)
    variants = values.pop("variants", ())
    style = {"label": descriptor.display_name or descriptor.id, **values}
    for variant in variants:
        if all(facts.get(key) == value for key, value in variant["match"].items()):
            for key, value in variant.items():
                if key != "match":
                    style[key] = {**style.get(key, {}), **value} if isinstance(value, dict) else value
    return style


def relation_record(descriptor, **facts):
    presentation = resolve_edge_presentation(descriptor, facts)
    label = facts.get("label") or facts.get("relation") or presentation["label"]
    show_label = presentation.pop("show_label", True)
    presentation.setdefault("lines", [label] if show_label else [])
    return {**facts, "edge_type": descriptor.id, "presentation": {**presentation, "label": label}}


def project_relations(catalogs, section, **facts):
    """Run each selected relation projector once for this Architecture section."""
    projectors = {}
    for descriptor in catalogs.edge_types:
        binding = catalogs.native_binding("edge_type", descriptor.id)
        if binding is not None and section in binding:
            projectors[binding[section]] = None
    return [relation_record(catalogs.edge_types.get(edge_type), **row)
            for project in projectors for edge_type, row in project(**facts)]
