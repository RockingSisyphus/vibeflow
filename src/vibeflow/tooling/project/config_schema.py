from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping

from vibeflow.core.descriptors.models import SourceLocator
from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow import GraphConfigErrors
from vibeflow.core.config.scope import ConfigBindingError, ConfigScope, parse_config_scope
from vibeflow.targets.shared.quality_support.workflow_rules.schema_findings import schema_finding
from vibeflow.targets.shared.project_target import PROJECT_TARGET_LABEL, PROJECT_TARGETS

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
        issues = error.errors if isinstance(error, GraphConfigErrors) else (error,)
        return cls(cls._graph_finding(issue, path) for issue in issues)

    @staticmethod
    def _graph_finding(error, path):
        source = error.source_path or str(path)
        return HealthFinding(
            code=error.rule_id,
            severity="error",
            object_type="config",
            object_id=source,
            message=str(error),
            source_location={"path": source, **({"field": error.field} if error.field else {})},
            failure_layer="topology" if error.rule_id == "CONFIG.TOPOLOGY" else "schema",
            suggested_fix_type="fix_config",
        )


@dataclass(frozen=True)
class PluginSelection:
    index: int
    spec: Mapping[str, Any]
    source: SourceLocator | None


def parse_project_config(config: Mapping[str, Any], *, path) -> tuple[tuple[PluginSelection, ...], ConfigScope]:
    """Read workflow resource declarations that do not belong to the graph."""
    findings: list[HealthFinding] = []
    scope = ConfigScope()
    try:
        scope = parse_config_scope(config.get("global_config", {}))
    except ConfigBindingError as error:
        findings.append(_error("CONFIG.SCHEMA.GLOBAL_CONFIG", str(error), "global_config"))
    if "base_lib" in config:
        _validate_base_lib_resources(config["base_lib"], findings)
    plugins = parse_plugin_selections(config.get("plugins", []), findings)
    if "host_extensions" in config:
        findings.append(_error("CONFIG.HOST_EXTENSION.RETIRED",
            "Host Extension is retired; express initialization, receive and close as workflow Nodes",
            "host_extensions"))
    if "policy" in config:
        findings.append(_error("CONFIG.POLICY.RETIRED",
            "policy is retired; configure Rule parameters in root_rules.jsonc or project_rules.jsonc", "policy"))
    if findings:
        raise ConfigSchemaError(
            replace(item, source_location={"path": str(path), **item.source_location}) for item in findings
        )
    return plugins, scope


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
            if "targets" in item and (
                not isinstance(item["targets"], list) or any(not _non_empty_string(target) for target in item["targets"])
            ):
                field = prefix + ".targets"
                findings.append(_error("CONFIG.SCHEMA.PLUGIN_TARGETS", f"{field} must be a list of non-empty strings", field))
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


def _non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _error(code: str, message: str, field: str) -> HealthFinding:
    return schema_finding(rule_id=code, message=message, object_id=field,
                          object_type="config", suggested_fix_type="fix_config")
