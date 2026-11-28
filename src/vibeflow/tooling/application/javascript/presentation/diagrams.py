from __future__ import annotations
from vibeflow.tooling.presentation.mermaid.style import mermaid_style, mermaid_shape
from vibeflow.tooling.presentation.mermaid.edges import edge_contract_label, mermaid_edge_style
from vibeflow.tooling.architecture.graph_facts import execution_lock_label

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from vibeflow.core.rules.selection import resolve_node_selection
from vibeflow.core.flow import GraphConfig, LOOP_DEFINITION_IDS, NodeCallSpec, NodesetTypeSpec, STATUS_PLANNED
from vibeflow.core.planned import effective_planned_behavior, planned_behavior_label
from vibeflow.tooling.presentation.mermaid.style import MERMAID_MAIN_CLASS_ORDER, mermaid_class_def_lines
from vibeflow.tooling.presentation.node_presentation import EffectivePresentation, resolve_presentation


@dataclass(frozen=True)
class _InvocationGroup:
    kind: str
    target: str
    nodeset: NodesetTypeSpec
    nodes: tuple[NodeCallSpec, ...]


def render_mermaid(
    result: object,
    *,
    expand_nodesets: bool = False,
    show_contract: bool = True,
    show_semantics: bool = True,
    mermaid_layout: str = "default",
) -> str:
    graph = result.graph
    text = _graph_mermaid(
        result,
        graph,
        result.architecture["workflow"],
        direction="TD",
        show_contract=show_contract,
        show_semantics=show_semantics,
    )
    sections = [text.rstrip()]
    if mermaid_layout == "review-columns":
        sections.extend(f"%% resources: {item['title']}\n{item['mermaid'].rstrip()}"
                        for item in _resource_fragments(result))
    if not expand_nodesets:
        return "\n\n".join(sections) + "\n"
    for group in _expanded_groups(graph):
        sections.append(
            f"%% expanded {group.kind}: {group.target}\n"
            + _graph_mermaid(
                result,
                group.nodeset.graph,
                result.architecture["nodeset_types"][group.target]["body"],
                direction=_body_direction(group.nodeset.graph),
                show_contract=show_contract,
                show_semantics=show_semantics,
            ).rstrip()
        )
    return "\n\n".join(sections) + "\n"


def _graph_mermaid(
    result: object,
    graph: GraphConfig,
    document: Mapping[str, object] | None,
    *,
    direction: str,
    show_contract: bool,
    show_semantics: bool,
) -> str:
    lines = [
        f"flowchart {direction}",
        *(f"  {line}" for line in mermaid_class_def_lines(MERMAID_MAIN_CLASS_ORDER)),
    ]
    if document is None:
        return "\n".join(lines) + "\n"
    by_id = {row["id"]: row for row in document["nodes"]}
    for node in graph.nodes:
        fact = by_id[node.id]
        descriptor = _node_descriptor(result, node)
        nodeset = _nodeset_for_node(graph, node)
        is_planned = node.status == STATUS_PLANNED or (
            nodeset is not None and nodeset.status == STATUS_PLANNED
        )
        is_external = (
            not is_planned
            and nodeset is None
            and bool(getattr(descriptor, "external", False))
        )
        display_name = (
            node.metadata.display_name
            or str(getattr(descriptor, "display_name", "") or "")
            or node.id
        )
        if is_external and not display_name.startswith("[EXTERNAL]"):
            display_name = f"[EXTERNAL] {display_name}"
        description = (
            node.metadata.description
            or str(getattr(descriptor, "description", "") or "")
        )
        flow_kind = fact["flow_kind"]
        node_class = _node_class(node, nodeset=nodeset, is_external=is_external)
        style = fact["presentation"]
        presentation = EffectivePresentation(style["values"], style["sources"], style["modifiers"].get("planned", False))
        label = [display_name, "", f"id: {node.id}", f"definition_id: {node.definition_id}"]
        if presentation.values.get("icon"):
            label[0] = f"{presentation.values['icon']} {label[0]}"
        if (descriptor is not None or node.resolved_type is not None) and nodeset is None:
            choice = resolve_node_selection(descriptor, node)
            selection = choice.references
            label.append(f'node_type: {fact["node_type"]}')
            selections = ', '.join(str(getattr(ref, 'rule_id', ref)) for ref in selection)
            label.append(f"rulesets: {selections or '[]'} ({choice.origin_kind}: {choice.origin})")
            if getattr(descriptor, "tags", ()):
                label.append(f"tags: {', '.join(descriptor.tags)}")
        if node.definition_id in LOOP_DEFINITION_IDS:
            label.append(f"body: {node.loop.body}")
        elif node.definition_id in graph.nodeset_types:
            label.append(f"type_key: {node.definition_id}")
        if is_planned:
            behavior = effective_planned_behavior(node, nodeset)
            label.extend(
                (
                    "",
                    "---------- status ----------",
                    f"status: {planned_behavior_label(behavior)}",
                )
            )
            if behavior.stub_module:
                label.append(f"stub: {behavior.stub_module}")
        if description:
            label.extend(("", "---------- meta ----------", f"desc: {description}"))
        if show_semantics:
            label.extend(
                (
                    *((f"flow_kind: {flow_kind}",) if flow_kind is not None else ()),
                    f'effect_scope: {fact["effect_scope"]}',
                    f'execution_lock: {execution_lock_label(fact["effective_execution_lock"]) or "none"}',
                )
            )
            if is_external:
                label.append("external: true")
        escaped = _escape_label("\\n".join(label))
        shape = mermaid_shape(presentation.shape)
        node_id = _safe_id(node.id)
        lines.append(f'  {node_id}@{{ shape: {shape}, label: "{escaped}" }}')
        lines.append(
            f"  class {node_id} "
            f"{_node_class(node, nodeset=nodeset, is_external=is_external)};"
        )
        if is_external:
            lines.append(f"  class {node_id} externalBoundary;")
        custom_style = mermaid_style(presentation)
        if custom_style:
            lines.append(f"  style {node_id} {custom_style};")
    for index, edge in enumerate(document["edges"]):
        labels = [edge["when"]] if edge["when"] else []
        if show_contract:
            contract = edge_contract_label(edge, connector=" to ")
            if contract:
                labels.append(contract)
        label = f'|"{_escape_label(" / ".join(labels))}"|' if labels else ""
        source_id, target_id = _safe_id(edge["from"]), _safe_id(edge["to"])
        lines.append(f"  {source_id} -->{label} {target_id}")
        if style := mermaid_edge_style(edge):
            lines.append(f"  linkStyle {index} {style};")
    return "\n".join(lines) + "\n"


def _node_descriptor(result: object, node: NodeCallSpec) -> object | None:
    catalogs = getattr(result, "catalogs", None)
    nodes = getattr(catalogs, "nodes", None)
    get_descriptor = getattr(nodes, "get", None)
    if not callable(get_descriptor):
        return None
    return get_descriptor(node.definition_id)


def _nodeset_for_node(graph: GraphConfig, node: NodeCallSpec) -> NodesetTypeSpec | None:
    if node.definition_id in LOOP_DEFINITION_IDS:
        return graph.nodeset_types.get(node.loop.body)
    return graph.nodeset_types.get(node.definition_id)


def _body_direction(graph: GraphConfig) -> str:
    """A folded child still makes its enclosing graph a vertical parent flow."""
    return "TD" if any(_nodeset_for_node(graph, node) is not None for node in graph.nodes) else "LR"


def _node_class(
    node: NodeCallSpec,
    *,
    nodeset: NodesetTypeSpec | None,
    is_external: bool,
) -> str:
    if node.status == STATUS_PLANNED or (
        nodeset is not None and nodeset.status == STATUS_PLANNED
    ):
        return "plannedNode"
    if is_external:
        return "externalDependency"
    if node.definition_id in LOOP_DEFINITION_IDS:
        return "loopNode"
    if nodeset is not None:
        return "nodesetNode"
    return "defaultNode"


def _invocation_groups(graph: GraphConfig) -> tuple[_InvocationGroup, ...]:
    order: list[tuple[str, str]] = []
    grouped: dict[tuple[str, str], list[NodeCallSpec]] = {}
    nodeset_types: dict[tuple[str, str], NodesetTypeSpec] = {}
    for node in graph.nodes:
        kind = ""
        target = ""
        if node.definition_id in LOOP_DEFINITION_IDS and node.loop.body:
            kind, target = "loop_body", node.loop.body
        elif node.definition_id in graph.nodeset_types:
            kind, target = "nodeset", node.definition_id
        nodeset = graph.nodeset_types.get(target)
        if nodeset is None or not nodeset.expand:
            continue
        key = (kind, target)
        if key not in grouped:
            order.append(key)
            grouped[key] = []
            nodeset_types[key] = nodeset
        grouped[key].append(node)
    return tuple(
        _InvocationGroup(kind, target, nodeset_types[(kind, target)], tuple(grouped[(kind, target)]))
        for kind, target in order
    )


def _expanded_groups(graph: GraphConfig, visited: tuple[str, ...] = ()):
    """Only walk visible references; source checks and execution use their own traversal."""
    for group in _invocation_groups(graph):
        yield group
        if group.target not in visited:
            yield from _expanded_groups(group.nodeset.graph, (*visited, group.target))


def _resource_fragments(result: object):
    """Show the resources of this workflow, never the implementation catalog."""
    return tuple({"id": kind, "title": kind, "mermaid": _resource_mermaid(kind, records)}
                 for kind, records in _resource_records(result) if records)


def _resource_records(result: object) -> tuple[tuple[str, tuple[Mapping[str, object], ...]], ...]:
    resources = result.architecture.get("resources", {})
    base_lib = resources.get("base_lib", {}) if isinstance(resources, Mapping) else {}
    catalogs = result.catalogs
    config = getattr(getattr(result, "document", None), "data", {})
    base_options = config.get("base_lib", {})
    base_selections = {str(item.get("id", item.get("module", ""))): item
                       for item in base_options.get("modules", ()) if isinstance(item, Mapping)} if isinstance(base_options, Mapping) else {}
    base_records = tuple({**record, **dict(base_selections.get(str(record.get("id", "")), {}))}
                         for record in _mapping_records(base_lib))
    selected_plugins = getattr(catalogs, "plugin_records", ())
    # A package can contribute many lifecycle and business resources.  It is
    # still one selected plugin in the user's workflow.
    plugin_records = tuple(selected_plugins) if selected_plugins else tuple(result.plugin_records)
    selected_records = []
    for record in plugin_records:
        declaration = dict(record.get("declaration", {}))
        lifecycle = []
        for descriptor in getattr(catalogs, "plugins", ()):
            origin = getattr(catalogs, "origins", {}).get(("plugins", descriptor.id))
            if origin and origin.owner.plugin_id == record.get("id"):
                lifecycle.append(descriptor.to_dict())
        selected_records.append({**declaration, **dict(record), "_health_status":
            _resource_health_status(result, ("plugin_declaration", "plugin"), (declaration, *lifecycle))})


    return (
        ("plugins", tuple(selected_records)),
        ("base_lib", tuple({**record, "_health_status": _resource_health_status(result, ("base_lib",), (record,))}
                           for record in base_records)),
    )


def _resource_health_status(result, kinds, records):
    """Transfer health status to selected cards without exposing source internals."""
    identities = {record.get("id") for record in records}
    paths = set()
    for record in records:
        for implementation in record.get("implementations", ()):
            for locator in (implementation.get("source", {}), *implementation.get("implementation_files", ())):
                if locator.get("kind") == "file":
                    paths.add(str((getattr(result.root, "path", Path.cwd()) / str(locator.get("ref", ""))).resolve()))
    findings = getattr(getattr(result, "rule_report", None), "findings", ())
    severities = set()
    for finding in findings:
        item = finding.to_dict() if hasattr(finding, "to_dict") else finding
        subject = item.get("object_id", item.get("subject_id"))
        if (subject in identities and item.get("object_type") in kinds or not subject
                and item.get("source_location", {}).get("path") in paths):
            severities.add(item.get("severity"))
    return "healthError" if "error" in severities else "healthWarning" if "warning" in severities else ""

def _mapping_records(value: object) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, Mapping):
        return ()
    return tuple(
        dict(record) if isinstance(record, Mapping) else {"id": str(key)}
        for key, record in sorted(value.items(), key=lambda item: str(item[0]))
    )


def _resource_mermaid(kind: str, records: tuple[Mapping[str, object], ...]) -> str:
    root = _safe_id(f"resource_{kind}")
    lines = ["flowchart LR", f'  {root}@{{ shape: hex, label: "{_escape_label(kind)}" }}']
    resource_kind = {"plugins": "plugin", "base_lib": "base_lib"}.get(kind, kind)
    for index, record in enumerate(records):
        resource_id = f"{root}_{index}"
        identifier = str(record.get("id") or record.get("module") or f"{kind}_{index}")
        status = str(record.get("status", "implemented"))
        display_name = str(record.get("display_name", "") or identifier)
        native_class = {"base_lib": "baseLibResource", "plugin": "pluginResource"}.get(resource_kind, "")
        presentation = resolve_presentation(record, resource_kind=resource_kind, native_class=native_class,
            status_class="plannedResource" if status == "planned" else record.get("_health_status", ""), call_style=record.get("style"))
        shape = mermaid_shape(presentation.shape)
        icon = str(presentation.values.get("icon", ""))
        label = f"{icon + ' ' if icon else ''}{display_name}\\nid: {identifier}\\nstatus: {status}"
        lines.append(f'  {resource_id}@{{ shape: {shape}, label: "{_escape_label(label)}" }}')
        lines.append(f"  {root} -.-> {resource_id}")
        lines.append(f"  style {resource_id} {mermaid_style(presentation)}")
    return "\n".join(lines) + "\n"


def _safe_id(value: str) -> str:
    from vibeflow.tooling.presentation.mermaid.identity import mermaid_identity
    normalized = mermaid_identity(value)
    return f"vf_{normalized or 'item'}"


def _escape_label(value: str) -> str:
    return value.replace('"', "'").replace("<", "&lt;").replace(">", "&gt;")


__all__ = ["render_mermaid"]
