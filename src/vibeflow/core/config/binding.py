"""Bind business parameters and dispatch limits to concrete graph calls."""

from dataclasses import dataclass, replace
from collections.abc import Mapping

from vibeflow.core.config.concurrency import MAX_CONCURRENCY, business_config, dispatch_limit
from vibeflow.core.config.node import NodeConfigError, NodeConfigSpec, merge_node_config
from vibeflow.core.config.scope import GLOBAL_CONFIG_PARAMETER, normalize_config_scope, scoped_node_params
from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow import LOOP_DEFINITION_IDS, STATUS_PLANNED
from vibeflow.core.graph_calls import GraphCallSubject, call_config_finding, graph_call_subjects
from vibeflow.core.planned import effective_planned_behavior
from vibeflow.core.workflows.operations import node_operations
from vibeflow.core.workflows.references import bind_workflow_actions


@dataclass(frozen=True)
class CallConfig:
    params: Mapping[str, object]
    max_concurrency: int
    actions: tuple[Mapping[str, object], ...] = ()

    def operation_facts(self):
        return {"actions": list(self.actions)}


@dataclass(frozen=True)
class GraphConfigBindings:
    calls: Mapping[tuple[str, ...], CallConfig]
    scopes: Mapping[tuple[str, ...], object]
    findings: tuple[HealthFinding, ...]
    subjects: tuple[GraphCallSubject, ...]

    @property
    def operations(self):
        return {path: config.actions for path, config in self.calls.items() if config.actions}


def declared_config(descriptor):
    if descriptor is None:
        return None
    contract = descriptor.contract
    return NodeConfigSpec(contract.params_schema, contract.params_defaults)


def resolve_call_config(node, subject, schema):
    """Apply the checked precedence for a single call in its invocation scope."""
    scope = normalize_config_scope(subject.global_config)
    local = node.params
    override = subject.overrides.get(node.id, {})
    limit = dispatch_limit({**local, **override})
    key = node.loop.body if node.definition_id in LOOP_DEFINITION_IDS else node.definition_id
    nodeset = subject.available_nodeset_types.get(key)
    composite = nodeset is not None or node.definition_id in LOOP_DEFINITION_IDS
    if GLOBAL_CONFIG_PARAMETER in local or GLOBAL_CONFIG_PARAMETER in override:
        raise NodeConfigError(f"'{GLOBAL_CONFIG_PARAMETER}' is reserved for the workflow configuration scope")
    if effective_planned_behavior(node, nodeset).kind == "python_stub":
        params = business_config({**local, **scope.values, **override})
    elif composite and node.status != STATUS_PLANNED:
        params = {}
    elif node.status == STATUS_PLANNED or schema is None:
        params = business_config({**local, **override})
    else:
        scoped = scoped_node_params(local, scope, declared_keys=set(schema.schema))
        selected = business_config({**scoped, **override})
        params = {**schema.defaults, **selected} if subject.planned else merge_node_config(schema, selected)
    return CallConfig(params, limit)


def bind_graph_config(graph, descriptor_for, *, global_config=None, node_config_overrides=None,
                      path_graph=None, include_drafts=False):
    """Bind actual calls. A declaration-only Nodeset has no effective values yet."""
    calls, scopes, findings = {}, {}, []
    subjects = graph_call_subjects(graph, global_config=global_config,
        node_config_overrides=node_config_overrides, path_graph=path_graph,
        include_planned=include_drafts, include_planned_calls=include_drafts)
    for subject in subjects:
        scopes[subject.call_path] = subject.global_config.values
        findings.extend(subject.override_findings)
        for node in subject.graph.nodes:
            path = (*subject.call_path, node.id)
            descriptor = descriptor_for(node.definition_id)
            try:
                config = resolve_call_config(node, subject, declared_config(descriptor))
            except NodeConfigError as error:
                findings.append(call_config_finding("NODE.CONFIG.INVALID", path, str(error),
                    owner=subject.owner, definition_id=node.definition_id))
                continue
            try:
                actions = bind_workflow_actions(node_operations(node, descriptor), config.params,
                    root=graph.root_id, planned=subject.planned or node.status == STATUS_PLANNED)
                calls[path] = replace(config, actions=actions) if actions else config
            except ValueError as error:
                findings.append(call_config_finding("NODE.WORKFLOW.OPERATION_CONFIG", path, str(error),
                    owner=subject.owner, definition_id=node.definition_id))
    return GraphConfigBindings(calls, scopes, tuple(findings), subjects)


def check_node_config_keys(schema):
    for key in (GLOBAL_CONFIG_PARAMETER, MAX_CONCURRENCY):
        if key in schema:
            raise NodeConfigError(f"'{key}' is reserved for the workflow runtime")
