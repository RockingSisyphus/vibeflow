from __future__ import annotations
from typing import Any, Mapping

from vibeflow.core.contracts import (
    ContractParseError,
    parse_data_providers,
    parse_data_requirements,
    parse_pipeline_inputs,
    parse_pipeline_outputs,
)
from vibeflow.core.flow import (
    GraphConfig,
    GraphConfigError,
    GraphConfigErrors,
    JOIN_POLICY_SAFE_ANY,
    ENTRY_MODES,
    ENTRY_MODE_SYNC,
    NodeMetadata,
    NodeSimilarity,
    NodeCallSpec,
    NodesetTypeSpec,
    SIMILAR_TO_RELATIONSHIPS,
    STATUSES,
    STATUS_IMPLEMENTED,
    STATUS_PLANNED,
)
from vibeflow.core.config.edge import parse_edge as _parse_edge
from vibeflow.core.config.node_shape import node_shape_issues, parse_call_link, parse_execution_lock, parse_join_policy, parse_node_style
from vibeflow.core.config.scope import ConfigBindingError, ConfigScope, parse_config_scope
from vibeflow.core.planned import PlannedBehavior, PlannedBehaviorError, parse_planned_behavior



def parse_graph_config_data(
    config: Mapping[str, Any],
    *,
    project_root: str = "",
    root_id: str = "",
    root_path: str = "",
    source_path: str = "",
) -> GraphConfig:
    raw = config.get("pipeline", config)
    root_text = str(project_root)
    actual_root_path = str(root_path) or root_text
    actual_source_path = str(source_path)
    if not isinstance(raw, Mapping):
        raise GraphConfigError("pipeline must be an object", "CONFIG.SCHEMA.PIPELINE_OBJECT", field="pipeline")
    errors = []
    if raw is not config and "boundary" in config:
        errors.append(GraphConfigError("boundary is removed; use terminal/io/data_store/document nodes",
                                       "CONFIG.BOUNDARY.REMOVED", field="boundary"))
    if "workflow_targets" in config:
        errors.append(GraphConfigError("workflow_targets is removed; configure workflow and launch on Call nodes",
                                       "CONFIG.WORKFLOW_TARGET.REMOVED", field="workflow_targets"))
    nodeset_types, known_nodeset_types = _parse_nodeset_types(
        config.get("nodeset_types", raw.get("nodeset_types", [])),
        project_root=root_text,
        root_id=root_id,
        root_path=actual_root_path,
        errors=errors,
    )
    rulesets = _read_config(errors, _parse_rulesets, config, field="rulesets")
    graph = _read_config(errors, _parse_graph_body,
        raw,
        nodeset_types=nodeset_types,
        known_nodeset_types=known_nodeset_types,
        project_root=root_text,
        field="pipeline",
        workflow_root=True,
        root_id=root_id,
        root_path=actual_root_path,
        source_path=actual_source_path,
        rulesets=rulesets,
    )
    GraphConfigErrors.raise_if_any(errors)
    return graph


def _parse_graph_body(
    raw: Mapping[str, Any],
    *,
    nodeset_types: dict[str, NodesetTypeSpec],
    known_nodeset_types: set[str],
    project_root: str,
    field: str,
    workflow_root: bool,
    rulesets: tuple | None,
    root_id: str = "",
    root_path: str = "",
    source_path: str = "",
) -> GraphConfig:
    errors = []
    if "boundary" in raw:
        errors.append(GraphConfigError("boundary is removed; use terminal/io/data_store/document nodes",
                                       "CONFIG.BOUNDARY.REMOVED", field=f"{field}.boundary"))
    if "loops" in raw:
        errors.append(GraphConfigError(f"{field}.loops is removed; use linked calls",
                                       "CONFIG.LOOPS.REMOVED", field=f"{field}.loops"))
    nodes_raw = raw.get("nodes")
    if not isinstance(nodes_raw, list) or not nodes_raw:
        code = "CONFIG.SCHEMA.NODES_NON_EMPTY" if isinstance(nodes_raw, list) else "CONFIG.SCHEMA.NODES_LIST"
        errors.append(GraphConfigError(f"{field}.nodes must be a non-empty list", code, field=f"{field}.nodes"))
        nodes_raw = []
    nodes = _parse_items(_parse_node, nodes_raw, field=f"{field}.nodes", errors=errors, nodeset_types=known_nodeset_types)
    edges_raw = raw.get("edges", [])
    if not isinstance(edges_raw, list):
        errors.append(GraphConfigError(f"{field}.edges must be a list", "CONFIG.SCHEMA.EDGES_LIST", field=f"{field}.edges"))
        edges_raw = []
    edges = _parse_items(_parse_edge, edges_raw, field=f"{field}.edges", errors=errors)
    inputs = _read_config(errors, _parse_ports, parse_pipeline_inputs, raw.get("inputs", ()),
                          field=f"{field}.inputs", code="CONFIG.SCHEMA.PIPELINE_INPUTS")
    outputs = _read_config(errors, _parse_ports, parse_pipeline_outputs, raw.get("outputs", ()),
                           field=f"{field}.outputs")
    max_steps = _read_config(errors, _parse_max_steps, raw.get("max_steps", 1000), field=f"{field}.max_steps")
    entry_mode = ENTRY_MODE_SYNC
    if workflow_root:
        entry_mode = _read_config(errors, _parse_entry_mode, raw.get("entry_mode", ENTRY_MODE_SYNC), field=f"{field}.entry_mode")
    execution_lock = _read_config(errors, parse_execution_lock, raw, field=f"{field}.execution_lock")
    entries = {}
    if nodes_raw and len(nodes) == len(nodes_raw):
        names = {node.id for node in nodes}
        if len(names) != len(nodes):
            errors.append(GraphConfigError("duplicate node id", field=f"{field}.nodes"))
        _read_config(errors, _validate_node_similarity_targets, nodes, field=f"{field}.nodes")
        entries = _read_config(errors, _parse_entries, raw, node_ids=names, workflow_root=workflow_root, field=field)
        if len(edges) == len(edges_raw):
            _validate_edge_endpoints(edges, names, field=field, errors=errors)
    for error in errors:
        if not error.source_path:
            error.source_path = source_path
    GraphConfigErrors.raise_if_any(errors)
    return GraphConfig(
        nodes=nodes,
        edges=edges,
        nodeset_types=nodeset_types,
        inputs=inputs,
        outputs=outputs,
        max_steps=max_steps,
        entry_mode=entry_mode,
        entries=entries, default_entry=raw.get("default_entry", ""),
        project_root=project_root,
        root_id=root_id,
        root_path=root_path,
        source_path=source_path,
        execution_lock=execution_lock,
        rulesets=rulesets,
    )


def _read_config(errors, parse, *args, **options):
    try:
        return parse(*args, **options)
    except GraphConfigErrors as error:
        errors.extend(error.errors)
    except GraphConfigError as error:
        errors.append(error)


def _parse_items(parse, items, *, field, errors, **options):
    result = (_read_config(errors, parse, item, field=f"{field}[{index}]", **options)
              for index, item in enumerate(items))
    return tuple(item for item in result if item is not None)


def _parse_ports(parse, value, *, field, code="CONFIG.SCHEMA.PARSE"):
    try:
        return parse(value, field=field)
    except ContractParseError as error:
        raise GraphConfigError(str(error), code, field=error.field) from error


def _parse_entries(raw, *, node_ids, workflow_root, field):
    from vibeflow.core.workflows.entries import parse_graph_entries
    try:
        return parse_graph_entries(raw, node_ids=node_ids, workflow_root=workflow_root, field=field)
    except ValueError as error:
        raise GraphConfigError(str(error), "CONFIG.ENTRY.INVALID",
                               field=getattr(error, "field", f"{field}.entries")) from error


def _validate_edge_endpoints(edges, names, *, field, errors):
    for index, edge in enumerate(edges):
        if edge.source not in names or edge.target not in names:
            endpoint = "from" if edge.source not in names else "to"
            errors.append(GraphConfigError(f"edge references unknown node: {edge.source}->{edge.target}",
                                           "CONFIG.TOPOLOGY", field=f"{field}.edges[{index}].{endpoint}"))


def _parse_node(item: Any, *, field: str, nodeset_types: set[str]) -> NodeCallSpec:
    GraphConfigErrors.raise_if_any([
        GraphConfigError(detail, code, field=path)
        for code, path, detail in node_shape_issues(item, field, nodeset_types=nodeset_types)
    ])
    node_id = item["id"].strip()
    status = str(item.get("status", STATUS_IMPLEMENTED)).strip()
    definition_id = str(item.get("definition_id", "")).strip() or f"planned.{node_id}"
    node_type = item.get("node_type", "")
    planned_behavior = _parse_planned_behavior(item, field=f"{field}.planned_behavior", status=status)
    requires = _parse_contract(parse_data_requirements, item.get("requires", []),
                               field=f"{field}.requires", code="CONFIG.SCHEMA.NODE_REQUIRES_LIST")
    provides = _parse_contract(parse_data_providers, item.get("provides", []),
                               field=f"{field}.provides", code="CONFIG.SCHEMA.NODE_PROVIDES_LIST")
    join_policy = parse_join_policy(item.get("join_policy", JOIN_POLICY_SAFE_ANY), field=f"{field}.join_policy")
    execution_lock = parse_execution_lock(item, field=f"{field}.execution_lock")
    return NodeCallSpec(
        id=node_id,
        rulesets=_parse_rulesets(item, field=f"{field}.rulesets"),
        definition_id=definition_id,
        requires=requires,
        provides=provides,
        params=parse_call_params(item, field=f"{field}"),
        metadata=NodeMetadata(item["display_name"].strip(), item["description"].strip()),
        style=parse_node_style(item.get("style", {}), field=f"{field}.style"),
        similar_to=_parse_node_similarity(item["similar_to"], field=f"{field}.similar_to") if "similar_to" in item else NodeSimilarity(),
        join_policy=join_policy,
        node_config_overrides=_parse_node_config_overrides(item.get("node_configs", {}), field=f"{field}.node_configs"),
        allow_config_override=_parse_bool(item.get("allow_config_override", False), field=f"{field}.allow_config_override",
                                          code="CONFIG.SCHEMA.CONFIG_OVERRIDE_FLAG"),
        status=status,
        node_type=node_type.strip(),
        planned_behavior=planned_behavior,
        workflow_operations=item.get("workflow_operations", ()),
        execution_lock=execution_lock,
        link=parse_call_link(item["link"], field=f"{field}.link") if "link" in item else None,
    )




def _parse_nodeset_types(value, *, project_root, root_id, root_path, errors):
    definitions = {}
    type_keys = set()
    if value is None:
        return definitions, type_keys
    if not isinstance(value, list):
        errors.append(GraphConfigError("nodeset_types must be a list", "CONFIG.SCHEMA.NODESETS_LIST", field="nodeset_types"))
        return definitions, type_keys

    # Register authored identities before parsing bodies, which may refer forward.
    declared = []
    for index, item in enumerate(value):
        field = f"nodeset_types[{index}]"
        key = _read_config(errors, _declare_nodeset_key, item, field=field, type_keys=type_keys)
        if key is not None:
            declared.append((field, key, item))

    for field, key, item in declared:
        definition = _read_config(errors, _parse_nodeset_definition, item, field=field, type_key=key,
            definitions=definitions, type_keys=type_keys, project_root=project_root, root_id=root_id, root_path=root_path)
        if definition is not None:
            definitions[key] = definition
    return definitions, type_keys


def _declare_nodeset_key(item, *, field, type_keys):
    if not isinstance(item, Mapping):
        raise GraphConfigError(f"{field} must be an object", "CONFIG.SCHEMA.NODESET_OBJECT", field=field)
    key = item.get("type_key")
    path = f"{field}.type_key"
    source_path = str(item.get("__vibeflow_source_path__", "")).strip()
    if not isinstance(key, str) or not key.strip():
        raise GraphConfigError(f"{path} must be a non-empty string", "CONFIG.SCHEMA.NODESET_MISSING_TYPE_KEY",
                               field=path, source_path=source_path)
    key = key.strip()
    if key in type_keys:
        raise GraphConfigError(f"duplicate nodeset type_key: {key}", field=path, source_path=source_path)
    type_keys.add(key)
    return key


def _parse_nodeset_definition(item, *, field, type_key, definitions, type_keys, project_root, root_id, root_path):
    errors = []
    if "plugins" in item:
        path = f"{field}.plugins"
        errors.append(GraphConfigError(f"{path} is not valid in a NodesetType; select plugins at the workflow root",
                                       "CONFIG.SCHEMA.NODESET_FIELD_REMOVED", field=path))
    for removed in ("name", "category", "version", "purity", "exports", "flow_kind"):
        if removed in item:
            path = f"{field}.{removed}"
            errors.append(GraphConfigError(f"{path} is removed from nodeset definitions",
                                           "CONFIG.SCHEMA.NODESET_FIELD_REMOVED", field=path))
    for key in ("display_name", "description"):
        value = item.get(key)
        if not isinstance(value, str) or not value.strip():
            path = f"{field}.{key}"
            errors.append(GraphConfigError(f"{path} must be a non-empty string", "CONFIG.SCHEMA.NODESET_METADATA", field=path))

    ports = {}
    for key, parse in (("requires", parse_data_requirements), ("provides", parse_data_providers)):
        path = f"{field}.{key}"
        if key not in item:
            errors.append(GraphConfigError(f"{path} must be declared", "CONFIG.SCHEMA.NODESET_CONTRACT", field=path))
        else:
            ports[key] = _read_config(errors, _parse_contract, parse, item[key],
                                      field=path, code="CONFIG.SCHEMA.NODESET_CONTRACT_LIST")

    status = _read_config(errors, _parse_status, item.get("status", STATUS_IMPLEMENTED), field=f"{field}.status")
    behavior = (_read_config(errors, _parse_planned_behavior, item, field=f"{field}.planned_behavior", status=status)
                if status is not None else None)
    expand = _read_config(errors, _parse_bool, item.get("expand", True),
                          field=f"{field}.expand", code="CONFIG.SCHEMA.NODESET_EXPAND")
    rulesets = _read_config(errors, _parse_rulesets, item, field=f"{field}.rulesets")
    scope = _read_config(errors, _parse_global_config, item.get("global_config", {}), field=f"{field}.global_config")
    nodeset_root_id = str(item.get("__vibeflow_root_id__", root_id)).strip()
    nodeset_root_path = str(item.get("__vibeflow_root_path__", root_path)).strip()
    nodeset_source_path = str(item.get("__vibeflow_source_path__", "")).strip()
    graph_origin = dict(project_root=nodeset_root_path or project_root, root_id=nodeset_root_id,
                        root_path=nodeset_root_path, source_path=nodeset_source_path)
    pipeline = item.get("pipeline")
    graph = None
    if pipeline is None and status == STATUS_PLANNED:
        graph = GraphConfig(nodes=(), nodeset_types=definitions, rulesets=rulesets, **graph_origin)
    elif not isinstance(pipeline, Mapping):
        path = f"{field}.pipeline"
        errors.append(GraphConfigError(f"{path} must be an object", "CONFIG.SCHEMA.NODESET_PIPELINE", field=path))
    else:
        graph = _read_config(errors, _parse_graph_body, pipeline, nodeset_types=definitions, known_nodeset_types=type_keys,
                             field=f"{field}.pipeline", workflow_root=False, rulesets=rulesets, **graph_origin)
    for error in errors:
        if not error.source_path:
            error.source_path = nodeset_source_path
    GraphConfigErrors.raise_if_any(errors)
    return NodesetTypeSpec(
        type_key=type_key, display_name=item["display_name"].strip(), description=item["description"].strip(),
        requires=ports["requires"], provides=ports["provides"], graph=graph, global_config=scope,
        status=status, planned_behavior=behavior, expand=expand,
        root_id=nodeset_root_id, root_path=nodeset_root_path, source_path=nodeset_source_path,
    )


def _parse_planned_behavior(item, *, field, status) -> PlannedBehavior:
    try:
        return parse_planned_behavior(item, field=field, status=status)
    except PlannedBehaviorError as error:
        raise GraphConfigError(str(error), error.code, field=error.field) from error


def _parse_rulesets(config, *, field):
    if "rulesets" not in config:
        return None
    from vibeflow.core.rules.selection.models import selection_refs
    try:
        return selection_refs(config["rulesets"], field_name=field)
    except ValueError as exc:
        raise GraphConfigError(str(exc), "CONFIG.SCHEMA.RULESETS", field=field) from exc


def _parse_contract(parse, value, *, field, code):
    try:
        return parse(value, field=field, declaration=True)
    except ContractParseError as exc:
        raise GraphConfigError(str(exc), code, field=exc.field) from exc


def _parse_max_steps(value: Any, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise GraphConfigError(f"{field} must be an integer >= 1", "CONFIG.SCHEMA.MAX_STEPS", field=field)
    return value


def _parse_entry_mode(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or value not in ENTRY_MODES:
        raise GraphConfigError(
            f"{field} must be one of {sorted(ENTRY_MODES)}", "CONFIG.SCHEMA.ENTRY_MODE", field=field,
        )
    return value


def _parse_bool(value: Any, *, field: str, code: str) -> bool:
    if isinstance(value, bool):
        return value
    raise GraphConfigError(f"{field} must be a boolean", code, field=field)


def _parse_global_config(value: Any, *, field: str) -> ConfigScope:
    try:
        return parse_config_scope(value, field=field)
    except ConfigBindingError as error:
        raise GraphConfigError(str(error), "CONFIG.SCHEMA.GLOBAL_CONFIG", field=field) from error


def _parse_status(value: Any, *, field: str) -> str:
    status = str(value).strip()
    if status not in STATUSES:
        raise GraphConfigError(f"{field} must be planned or implemented", "GRAPH.PLANNED.STATUS_INVALID", field=field)
    return status


NODE_CALL_FIELDS = frozenset({
    "id", "definition_id", "display_name", "description", "style", "similar_to",
    "rulesets", "node_type", "status", "planned_behavior", "workflow_operations",
    "requires", "provides", "execution_lock", "join_policy", "link",
    "config", "node_configs", "allow_config_override",
    # These retired keys have dedicated migration diagnostics.
    "async", "category", "detached", "expand", "flow_kind", "io", "name",
    "registry_key", "result_key", "task_targets", "type", "version",
})

def parse_call_params(item: Mapping[str, Any], *, field: str) -> dict[str, Any]:
    from vibeflow.core.config.concurrency import dispatch_limit
    from vibeflow.core.config.node import NodeConfigError

    if "override_child_config" in item:
        raise GraphConfigError(f"{field}.override_child_config is removed; use {field}.allow_config_override",
            "CONFIG.SCHEMA.CONFIG_OVERRIDE_FLAG", field=f"{field}.override_child_config")
    if extra := sorted(set(item) - NODE_CALL_FIELDS):
        raise GraphConfigError(f"{field} contains {extra}; put business parameters under {field}.config",
            "CONFIG.SCHEMA.CALL_CONFIG_LOCATION", field=f"{field}.config")
    config = item.get("config", {})
    if not isinstance(config, Mapping):
        raise GraphConfigError(f"{field}.config must be an object", "CONFIG.SCHEMA.NODE_CONFIG_OBJECT", field=f"{field}.config")
    try:
        dispatch_limit(config)
    except NodeConfigError as error:
        raise GraphConfigError(f"{field}.config.max_concurrency must be a positive integer",
            "CONFIG.SCHEMA.MAX_CONCURRENCY", field=f"{field}.config.max_concurrency") from error
    return dict(config)

def _parse_node_similarity(value: Any, *, field: str) -> NodeSimilarity:
    if not isinstance(value, Mapping):
        raise GraphConfigError(f"{field} must be an object", "CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", field=field)
    unknown = sorted(set(str(key) for key in value) - {"node", "relationship", "reason"})
    if unknown:
        raise GraphConfigError(f"{field} contains unknown keys: {unknown}", "CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", field=field)
    node, relationship, reason = value.get("node"), value.get("relationship"), value.get("reason")
    if not isinstance(node, str) or not node.strip():
        raise GraphConfigError(f"{field}.node must be a non-empty string", "CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", field=f"{field}.node")
    if not isinstance(relationship, str) or relationship not in SIMILAR_TO_RELATIONSHIPS:
        raise GraphConfigError(f"{field}.relationship must be variant or copy", "CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", field=f"{field}.relationship")
    if not isinstance(reason, str) or not reason.strip():
        raise GraphConfigError(f"{field}.reason must be a non-empty string", "CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", field=f"{field}.reason")
    return NodeSimilarity(node=node.strip(), relationship=relationship, reason=reason.strip())


def _validate_node_similarity_targets(nodes: tuple[NodeCallSpec, ...], *, field: str) -> None:
    names = {node.id for node in nodes}
    for index, node in enumerate(nodes):
        target = node.similar_to.node
        if not target:
            continue
        if target == node.id:
            path = f"{field}[{index}].similar_to.node"
            raise GraphConfigError(f"{path} cannot reference itself", "CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", field=path)
        if target not in names:
            path = f"{field}[{index}].similar_to.node"
            raise GraphConfigError(f"{path} references unknown node: {target}", "CONFIG.SCHEMA.NODE_SIMILAR_TO_INVALID", field=path)


def _parse_node_config_overrides(value: Any, *, field: str) -> dict[str, dict[str, Any]]:
    from vibeflow.core.config.scope import normalize_node_config_overrides, ConfigBindingError
    try:
        return normalize_node_config_overrides(value, field=field)
    except ConfigBindingError as error:
        raise GraphConfigError(str(error), error.code, field=error.field) from error


__all__ = ["parse_graph_config_data"]
