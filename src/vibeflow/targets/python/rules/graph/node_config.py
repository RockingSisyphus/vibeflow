"""Optional warnings about scope overrides. Binding errors belong to Core."""

from vibeflow.core.config.concurrency import business_config
from vibeflow.core.config.scope import child_invocation_scope, config_override_conflicts, normalize_config_scope
from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow import LOOP_DEFINITION_IDS, STATUS_PLANNED


def current_node_configuration_warnings(graph, *, owner, global_config=None, overrides=None):
    scope = normalize_config_scope(global_config)
    overrides = overrides or {}
    findings = []
    for node in graph.nodes:
        if node.status == STATUS_PLANNED:
            continue
        key = node.loop.body if node.definition_id in LOOP_DEFINITION_IDS else node.definition_id
        nodeset = graph.nodeset_types.get(key)
        details = {"owner": owner, "nodeset": key} if nodeset else {"owner": owner, "definition_id": node.definition_id}
        subject = "nodeset call" if nodeset else "local node"
        _warn(findings, node.id, "CONFIG.GLOBAL_CONFIG.OVERRIDES_LOCAL",
            f"global config overrides {subject} config: {node.id}",
            business_config(node.params), business_config(scope.values), scope.allow_config_override, details)
        if nodeset:
            caller = child_invocation_scope(node, scope, overrides.get(node.id, {}))
            _warn(findings, node.id, "NODESET.CONFIG.OVERRIDES_GLOBAL_CONFIG",
                f"nodeset call config overrides nodeset global_config: {node.id}",
                normalize_config_scope(nodeset.global_config).values, caller.values,
                caller.allow_config_override, details)
    return tuple(findings)


def _warn(findings, node_id, code, message, base, override, allow, details):
    if not allow and (conflicts := config_override_conflicts(base, override)):
        findings.append(HealthFinding(rule_id=code, severity="warning", object_type="node",
            object_id=node_id, failure_layer="config", message=message, suggested_fix_type="review_config",
            details={**details, "conflicts": conflicts}))
