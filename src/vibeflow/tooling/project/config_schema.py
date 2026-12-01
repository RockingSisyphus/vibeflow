from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.targets.shared.project_target import PROJECT_TARGET_LABEL, PROJECT_TARGETS

from vibeflow.tooling.project.schema_common import (
    _validate_rule_selection,
    _error,
    _non_empty_string,
    _validate_execution_lock,
    _validate_positive_int,
    _validate_provider_list,
    _validate_requirement_list,
    _validate_string_list,
)
from vibeflow.tooling.project.schema_node import _validate_node, _validate_node_similarity_targets, _validate_planned_behavior
from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow import ENTRY_MODES

STATUSES = {"planned", "implemented"}


class ConfigSchemaError(ValueError):
    """Preserve formal schema findings across Target adapters."""
    def __init__(self, findings):
        self.findings = tuple(findings)
        self.code = self.findings[0].code
        self.diagnostics = tuple(item.to_dict() for item in self.findings)
        super().__init__(self.findings[0].message)

    @classmethod
    def from_graph_error(cls, error, *, path):
        source = error.source_path or str(path)
        return cls((HealthFinding(
            code=error.rule_id,
            severity="error",
            object_type="config",
            object_id=source,
            message=str(error),
            source_location={"path": source, **({"field": error.field} if error.field else {})},
            failure_layer="topology" if error.rule_id == "CONFIG.TOPOLOGY" else "schema",
            suggested_fix_type="fix_config",
        ),))


@dataclass(frozen=True)
class ConfigInspection:
    findings: tuple[HealthFinding, ...]
    plugins: tuple[PluginSelection, ...] = ()


@dataclass(frozen=True)
class PluginSelection:
    index: int
    spec: Mapping[str, Any]
    source: SourceLocator | None


def collect_config_schema_findings(config: Mapping[str, Any]) -> tuple[HealthFinding, ...]:
    return inspect_config(config).findings


def inspect_config(config: Mapping[str, Any]) -> ConfigInspection:
    findings: list[HealthFinding] = []
    declared = config.get("nodeset_types")
    nodeset_types = {
        item["type_key"].strip() for item in declared
        if isinstance(item, Mapping) and _non_empty_string(item.get("type_key"))
    } if isinstance(declared, list) else set()
    if "rulesets" in config:
        _validate_rule_selection(config["rulesets"], "rulesets", findings)
    if _is_nodeset_definition(config):
        _validate_nodeset(config, "nodeset", findings, nodeset_types=nodeset_types)
        if "nodeset_imports" in config:
            _validate_nodeset_imports(config["nodeset_imports"], findings)
        return ConfigInspection(tuple(findings))
    pipeline = config.get("pipeline", config)
    if not isinstance(pipeline, Mapping):
        findings.append(_error("CONFIG.SCHEMA.PIPELINE_OBJECT", "pipeline must be an object", "pipeline"))
        return ConfigInspection(tuple(findings))
    _validate_pipeline(pipeline, "pipeline", findings, nodeset_types=nodeset_types, workflow_root=True)
    if "workflow_targets" in config:
        findings.append(_error("CONFIG.WORKFLOW_TARGET.REMOVED", "workflow_targets is removed; configure workflow and launch on Call nodes", "workflow_targets"))
    if "nodeset_types" in config:
        if config.get("__vibeflow_expanded_nodesets__") is True:
            _validate_nodesets(config["nodeset_types"], findings, nodeset_types=nodeset_types)
        else:
            findings.append(_error("CONFIG.NODESETS.INLINE_REMOVED", "inline nodeset_types are removed; import one nodeset JSONC file per type_key with nodeset_imports", "nodeset_types"))
    if "nodeset_imports" in config:
        _validate_nodeset_imports(config["nodeset_imports"], findings)
    if "boundary" in config:
        findings.append(_error("CONFIG.BOUNDARY.REMOVED", "boundary is removed; use terminal/io/data_store/document nodes", "boundary"))
    if "global_config" in config:
        _validate_global_config(config["global_config"], "global_config", findings)
    if "base_lib" in config:
        _validate_base_lib_resources(config["base_lib"], findings)
    plugins = parse_plugin_selections(config.get("plugins", []), findings)
    if "host_extensions" in config:
        findings.append(_error("CONFIG.HOST_EXTENSION.RETIRED",
            "Host Extension is retired; express initialization, receive and close as workflow Nodes",
            "host_extensions"))
    if "policy" in config:
        findings.append(_error("CONFIG.POLICY.RETIRED", "policy is retired; configure Rule parameters in root_rules.jsonc or project_rules.jsonc", "policy"))
    return ConfigInspection(tuple(findings), plugins)




def _validate_pipeline(value: Mapping[str, Any], prefix: str, findings: list[HealthFinding], *,
                       nodeset_types: set[str], workflow_root: bool) -> None:
    from vibeflow.core.contracts import parse_pipeline_inputs

    if "inputs" in value:
        try:
            parse_pipeline_inputs(value["inputs"], field=f"{prefix}.inputs")
        except ValueError as exc:
            findings.append(_error("CONFIG.SCHEMA.PIPELINE_INPUTS", str(exc), f"{prefix}.inputs"))
    from vibeflow.core.workflows.entries import parse_graph_entries
    try:
        parse_graph_entries(value,
            node_ids={n.get("id") for n in value.get("nodes", []) if isinstance(n, Mapping)},
            workflow_root=workflow_root, field=prefix)
    except (ValueError, TypeError) as error:
        findings.append(_error("CONFIG.ENTRY.INVALID", str(error), getattr(error, "field", prefix + ".entries")))
    if "execution_lock" in value:
        _validate_execution_lock(
            value["execution_lock"],
            f"{prefix}.execution_lock",
            findings,
        )
    if "entry_mode" in value and value["entry_mode"] not in ENTRY_MODES:
        findings.append(
            _error(
                "CONFIG.SCHEMA.ENTRY_MODE",
                f"{prefix}.entry_mode must be one of {sorted(ENTRY_MODES)}",
                f"{prefix}.entry_mode",
            )
        )
    nodes = value.get("nodes")
    if not isinstance(nodes, list):
        findings.append(_error("CONFIG.SCHEMA.NODES_LIST", f"{prefix}.nodes must be a non-empty list", f"{prefix}.nodes"))
    elif not nodes:
        findings.append(_error("CONFIG.SCHEMA.NODES_NON_EMPTY", f"{prefix}.nodes must be a non-empty list", f"{prefix}.nodes"))
    else:
        for index, node in enumerate(nodes):
            _validate_node(node, f"{prefix}.nodes[{index}]", findings, nodeset_types=nodeset_types)
        _validate_node_similarity_targets(nodes, f"{prefix}.nodes", findings)

    if "edges" in value:
        edges = value["edges"]
        if not isinstance(edges, list):
            findings.append(_error("CONFIG.SCHEMA.EDGES_LIST", f"{prefix}.edges must be a list", f"{prefix}.edges"))
        else:
            for index, edge in enumerate(edges):
                _validate_edge(edge, f"{prefix}.edges[{index}]", findings)

    if "loops" in value:
        findings.append(_error("CONFIG.LOOPS.REMOVED", f"{prefix}.loops is removed; use linked calls", f"{prefix}.loops"))
    if "max_steps" in value:
        _validate_positive_int(value["max_steps"], f"{prefix}.max_steps", findings, "CONFIG.SCHEMA.MAX_STEPS")


def _validate_edge(value: Any, prefix: str, findings: list[HealthFinding]) -> None:
    from vibeflow.core.config.edge import edge_shape_issues

    findings.extend(_error(code, message, path) for code, path, message in edge_shape_issues(value, prefix))


def _validate_nodesets(value: Any, findings: list[HealthFinding], *, nodeset_types: set[str]) -> None:
    if not isinstance(value, list):
        findings.append(_error("CONFIG.SCHEMA.NODESETS_LIST", "nodeset_types must be a list", "nodeset_types"))
        return
    for index, item in enumerate(value):
        prefix = f"nodeset_types[{index}]"
        if not isinstance(item, Mapping):
            findings.append(_error("CONFIG.SCHEMA.NODESET_OBJECT", f"{prefix} must be an object", prefix))
            continue
        _validate_nodeset(item, prefix, findings, nodeset_types=nodeset_types)


def _validate_nodeset(item: Mapping[str, Any], prefix: str, findings: list[HealthFinding], *, nodeset_types: set[str]) -> None:
    status = str(item.get("status", "implemented")).strip()
    if "rulesets" in item:
        _validate_rule_selection(item["rulesets"], f"{prefix}.rulesets", findings)
    _validate_nodeset_identity(item, prefix, findings, status=status)
    _validate_nodeset_metadata(item, prefix, findings, status=status)
    _validate_nodeset_contract(item, prefix, findings, status=status)
    _validate_planned_behavior(item, prefix, findings, status=status)
    if "global_config" in item:
        _validate_global_config(item["global_config"], f"{prefix}.global_config", findings)
    _validate_nodeset_pipeline(item, prefix, findings, status=status, nodeset_types=nodeset_types)


def _validate_nodeset_identity(item: Mapping[str, Any], prefix: str, findings: list[HealthFinding], *, status: str) -> None:
    for removed in ("name", "category", "version", "purity", "exports"):
        if removed in item:
            findings.append(_error("CONFIG.SCHEMA.NODESET_FIELD_REMOVED", f"{prefix}.{removed} is removed from nodeset definitions", f"{prefix}.{removed}"))
    if not _non_empty_string(item.get("type_key")):
        findings.append(_error("CONFIG.SCHEMA.NODESET_MISSING_TYPE_KEY", f"{prefix}.type_key must be a non-empty string", f"{prefix}.type_key"))
    if status not in STATUSES:
        findings.append(_error("GRAPH.PLANNED.STATUS_INVALID", f"{prefix}.status must be planned or implemented", f"{prefix}.status"))
    if "flow_kind" in item:
        findings.append(_error("CONFIG.SCHEMA.NODESET_FIELD_REMOVED",
                               f"{prefix}.flow_kind is removed from Nodeset definitions", f"{prefix}.flow_kind"))


def _validate_nodeset_metadata(item: Mapping[str, Any], prefix: str, findings: list[HealthFinding], *, status: str) -> None:
    for field in ("display_name", "description"):
        if not _non_empty_string(item.get(field)):
            findings.append(_error("CONFIG.SCHEMA.NODESET_METADATA", f"{prefix}.{field} must be a non-empty string", f"{prefix}.{field}"))
    if "expand" in item and not isinstance(item["expand"], bool):
        findings.append(_error("CONFIG.SCHEMA.NODESET_EXPAND", f"{prefix}.expand must be a boolean", f"{prefix}.expand"))


def _validate_nodeset_contract(item: Mapping[str, Any], prefix: str, findings: list[HealthFinding], *, status: str) -> None:
    for required_field in ("requires", "provides"):
        if required_field not in item:
            findings.append(_error("CONFIG.SCHEMA.NODESET_CONTRACT", f"{prefix}.{required_field} must be declared", f"{prefix}.{required_field}"))
        if required_field in item:
            if required_field == "requires":
                _validate_requirement_list(item[required_field], f"{prefix}.{required_field}", findings, "CONFIG.SCHEMA.NODESET_CONTRACT_LIST")
            else:
                _validate_provider_list(item[required_field], f"{prefix}.{required_field}", findings, "CONFIG.SCHEMA.NODESET_CONTRACT_LIST")


def _validate_nodeset_pipeline(item: Mapping[str, Any], prefix: str, findings: list[HealthFinding], *, status: str, nodeset_types: set[str]) -> None:
    pipeline = item.get("pipeline")
    if pipeline is None and status == "planned":
        return
    if not isinstance(pipeline, Mapping):
        findings.append(_error("CONFIG.SCHEMA.NODESET_PIPELINE", f"{prefix}.pipeline must be an object", f"{prefix}.pipeline"))
        return
    _validate_pipeline(pipeline, f"{prefix}.pipeline", findings, nodeset_types=nodeset_types, workflow_root=False)


def _validate_nodeset_imports(value: Any, findings: list[HealthFinding]) -> None:
    if not isinstance(value, list):
        findings.append(_error("CONFIG.SCHEMA.NODESET_IMPORTS_LIST", "nodeset_imports must be a list", "nodeset_imports"))
        return
    for index, item in enumerate(value):
        prefix = f"nodeset_imports[{index}]"
        if isinstance(item, str):
            if not item.strip():
                findings.append(_error("CONFIG.SCHEMA.NODESET_IMPORT_PATH", f"{prefix} must be a non-empty path string", prefix))
            continue
        if not isinstance(item, Mapping):
            findings.append(_error("CONFIG.SCHEMA.NODESET_IMPORT_OBJECT", f"{prefix} must be a string or object", prefix))
            continue
        if not _non_empty_string(item.get("path")):
            findings.append(_error("CONFIG.SCHEMA.NODESET_IMPORT_PATH", f"{prefix}.path must be a non-empty string", f"{prefix}.path"))
        if "names" in item:
            findings.append(_error("CONFIG.SCHEMA.NODESET_IMPORT_NAMES_REMOVED", f"{prefix}.names is removed; each nodeset file defines exactly one type_key", f"{prefix}.names"))












def parse_plugin_selections(value: Any, findings: list[HealthFinding]) -> tuple[PluginSelection, ...]:
    """Check selection declarations and bind their locators without importing plugins."""
    if not isinstance(value, list):
        findings.append(_error("CONFIG.SCHEMA.PLUGINS_LIST", "plugins must be a list", "plugins"))
        return ()
    selections = []
    allowed = {"id", "source", "scope", "language", "config", "enabled", "status", "style"}
    planned_fields = {"type", "targets", "display_name", "description", "version", "priority"}
    for index, item in enumerate(value):
        prefix = f"plugins[{index}]"
        if not isinstance(item, Mapping):
            findings.append(_error("PLUGIN.SELECTION.MIGRATION", "plugins require explicit SDK entry sources", prefix))
            continue
        if "enabled" in item and not isinstance(item["enabled"], bool):
            findings.append(_error("PLUGIN.SELECTION.SHAPE", "enabled must be boolean", prefix + ".enabled"))
        if "style" in item:
            from vibeflow.core.descriptors.presentation import normalize_presentation
            try:
                if not isinstance(item["style"], Mapping) or set(item["style"]) - {"fill","stroke","text"}:
                    raise ValueError("resource style only accepts fill/stroke/text")
                normalize_presentation(item["style"],field_name=prefix + ".style")
            except ValueError as exc:
                findings.append(_error("CONFIG.SCHEMA.RESOURCE_STYLE", str(exc), prefix + ".style"))
        status = item.get("status", "implemented")
        if not isinstance(status, str) or status not in {"implemented", "planned"}:
            findings.append(_error("CONFIG.SCHEMA.RESOURCE_STATUS", "plugin status must be implemented or planned", prefix + ".status"))
        unknown = set(item) - allowed - (planned_fields if status == "planned" else set())
        if unknown:
            findings.append(_error("PLUGIN.SELECTION.MIGRATION", f"unsupported plugin fields: {sorted(unknown)}; use an SDK plugin source", prefix))
        for field in ("id",):
            if field in item and not _non_empty_string(item[field]):
                findings.append(_error("PLUGIN.SELECTION.SHAPE", f"{field} must be a non-empty string", prefix + "." + field))
        if "scope" in item and item["scope"] not in ("root", "project"):
            findings.append(_error("PLUGIN.SELECTION.SCOPE", "scope must be root or project", prefix + ".scope"))
        if "language" in item:
            language = item["language"]
            if not isinstance(language, str) or language not in PROJECT_TARGETS:
                findings.append(_error("PLUGIN.SELECTION.LANGUAGE", f"language must be {PROJECT_TARGET_LABEL}", prefix + ".language"))
        if "config" in item and not isinstance(item["config"], Mapping):
            findings.append(_error("CONFIG.SCHEMA.PLUGIN_CONFIG", "plugin config must be an object", prefix + ".config"))
        if status == "planned":
            if not _non_empty_string(item.get("id")):
                findings.append(_error("CONFIG.SCHEMA.PLUGIN_PLANNED_ID", "planned plugins require an id", prefix))
            for field in ("display_name", "description", "version"):
                if field in item and not isinstance(item[field], str):
                    findings.append(_error("CONFIG.SCHEMA.RESOURCE_METADATA_STRING", f"{field} must be a string", prefix + "." + field))
            if "priority" in item and (isinstance(item["priority"], bool) or not isinstance(item["priority"], int)):
                findings.append(_error("PLUGIN.SELECTION.PRIORITY", "priority must be an integer", prefix + ".priority"))
            if "type" in item and item["type"] not in ("compiler", "runtime"):
                findings.append(_error("CONFIG.SCHEMA.PLUGIN_TYPE", "planned plugin type must be compiler or runtime", prefix + ".type"))
            if "targets" in item:
                _validate_string_list(item["targets"], prefix + ".targets", findings, "CONFIG.SCHEMA.PLUGIN_TARGETS")
        source = item.get("source")
        if source is None and (status == "planned" or item.get("enabled") is False):
            selections.append(PluginSelection(index, item, None))
            continue
        if not isinstance(source, Mapping):
            findings.append(_error("PLUGIN.SELECTION.SOURCE", "implemented plugins require an explicit source", prefix + ".source"))
            continue
        if set(source) - {"kind", "ref", "export"} or source.get("kind") not in ("file", "module", "package") or not _non_empty_string(source.get("ref")):
            findings.append(_error("PLUGIN.SELECTION.SOURCE", "source requires kind (file/module/package), ref and optional export", prefix + ".source"))
            continue
        if "export" in source and not _non_empty_string(source["export"]):
            findings.append(_error("PLUGIN.SELECTION.SOURCE", "export must be a non-empty string", prefix + ".source.export"))
            continue
        selections.append(PluginSelection(index, item, SourceLocator(**source)))
    return tuple(selections)


def _validate_base_lib_resources(value: Any, findings: list[HealthFinding]) -> None:
    if not isinstance(value, Mapping):
        findings.append(_error("CONFIG.SCHEMA.BASE_LIB", "base_lib must be an object", "base_lib"))
        return
    if "paths" in value:
        findings.append(_error("CONFIG.BASE_LIB.REGISTRATION_REMOVED", "base_lib.paths is removed; contribute BaseLib resources through an SDK plugin", "base_lib.paths"))
    if "modules" not in value:
        return
    modules = value["modules"]
    if not isinstance(modules, list):
        findings.append(_error("CONFIG.SCHEMA.BASE_LIB_MODULES", "base_lib.modules must be a list", "base_lib.modules"))
        return
    for index, item in enumerate(modules):
        prefix = f"base_lib.modules[{index}]"
        if isinstance(item, str):
            if not item.strip():
                findings.append(_error("CONFIG.SCHEMA.BASE_LIB_MODULE", f"{prefix} must be a non-empty resource ID", prefix))
            continue
        if not isinstance(item, Mapping):
            findings.append(_error("CONFIG.SCHEMA.BASE_LIB_MODULE", f"{prefix} must be a string or object", prefix))
            continue
        if "module" in item or "name" in item:
            findings.append(_error("CONFIG.BASE_LIB.REGISTRATION_REMOVED", f"{prefix} must select a contributed BaseLib by id; module/name registration is removed", prefix))
        if not _non_empty_string(item.get("id")):
            findings.append(_error("CONFIG.SCHEMA.BASE_LIB_MODULE", f"{prefix}.id must be a non-empty resource ID", f"{prefix}.id"))
        status = str(item.get("status", "implemented")).strip() or "implemented"
        if status not in STATUSES:
            findings.append(_error("CONFIG.SCHEMA.RESOURCE_STATUS", f"{prefix}.status must be implemented or planned", f"{prefix}.status"))
        _validate_resource_metadata_strings(item, prefix, findings)


def _validate_global_config(value: Any, prefix: str, findings: list[HealthFinding]) -> None:
    from vibeflow.core.config.scope import ConfigBindingError, parse_config_scope

    try:
        parse_config_scope(value, field=prefix)
    except ConfigBindingError as error:
        findings.append(_error("CONFIG.SCHEMA.GLOBAL_CONFIG", str(error), prefix))


def _validate_resource_metadata_strings(value: Mapping[str, Any], prefix: str, findings: list[HealthFinding]) -> None:
    if "style" in value:
        from vibeflow.core.descriptors.presentation import normalize_presentation
        try:
            if not isinstance(value["style"], Mapping) or set(value["style"]) - {"fill", "stroke", "text"}:
                raise ValueError("resource style only accepts fill/stroke/text")
            normalize_presentation(value["style"], field_name=prefix + ".style")
        except ValueError as error:
            findings.append(_error("CONFIG.SCHEMA.RESOURCE_STYLE", str(error), prefix + ".style"))
    for field in ("display_name", "category", "description", "version"):
        if field in value and not isinstance(value[field], str):
            findings.append(_error("CONFIG.SCHEMA.RESOURCE_METADATA_STRING", f"{prefix}.{field} must be a string", f"{prefix}.{field}"))




def _is_nodeset_definition(config: Mapping[str, Any]) -> bool:
    return isinstance(config.get("type_key"), str)


__all__ = [
    "collect_config_schema_findings",
]
