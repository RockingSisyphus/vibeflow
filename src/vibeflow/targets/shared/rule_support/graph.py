"""Rules over ordinary workflow facts; no source or language access."""

from dataclasses import dataclass, field, replace
from functools import cache

from vibeflow.core.rules import RuleRecord, RuleResult
from vibeflow.core.findings import Finding
from vibeflow.core.workflows.entries import project_entry
from vibeflow.targets.shared.quality_support.workflow_rules.branch_paths import BranchPaths


@dataclass
class _Findings:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def entry_branch_analysis(graph, compiled):
    """Prepare the scoped entry views once, when a rule first needs them."""
    @cache
    def entries():
        results = []
        for name in graph.entries or (None,):
            selected, routes = project_entry(graph, compiled, name)
            results.append((selected, routes, name, BranchPaths(selected, routes)))
        return tuple(results)

    return entries


def _entry_findings(findings, entry):
    return tuple(replace(item, details={**item.details, "entry": entry}) if entry is not None else item
                 for item in findings)


def _flow(context, inputs, params):
    from vibeflow.targets.shared.quality_support.workflow_rules.flow import append_flowchart_health
    from vibeflow.targets.shared.quality_support.workflow_rules.flow_data import append_data_contract_warnings
    findings = []
    graph, compiled = context.require("graph"), context.require("compiled")
    state = _Findings()
    append_flowchart_health(graph, compiled, state, owner=context.facts.get("owner", "pipeline"),
        entry_starts={item.start for item in graph.entries.values()} if graph.entries else None)
    findings.extend((*state.errors, *state.warnings))
    for graph, compiled, entry, paths in context.require("entry_branch_analysis")():
        state = _Findings()
        append_data_contract_warnings(graph, compiled, state,
                                  paths=paths, owner=context.facts.get("owner", "pipeline"))
        findings.extend(_entry_findings((*state.errors, *state.warnings), entry))
    return RuleResult(findings=tuple(findings))


def _join(context, inputs, params):
    from vibeflow.targets.shared.quality_support.workflow_rules.joins import append_join_policy_health
    findings = []
    for graph, compiled, entry, paths in context.require("entry_branch_analysis")():
        state = _Findings()
        append_join_policy_health(graph, compiled, state, paths=paths, owner=context.facts.get("owner", "pipeline"))
        findings.extend(_entry_findings((*state.errors, *state.warnings), entry))
    return RuleResult(findings=tuple(findings))


def _duplicates(context, inputs, params):
    from vibeflow.targets.shared.quality_support.workflow_rules.duplicates import _duplicate_logic_facts
    return RuleResult(findings=_duplicate_logic_facts(context.require("fingerprints"), context.require("node_metrics"),
        call_definitions=context.facts.get("call_definitions"), node_similarities=context.facts.get("node_similarities")))


def planned_event_analysis(graph, *, owner, definition):
    """One lazy event stream per responsible graph, independent of Rule selection."""
    from vibeflow.targets.shared.quality_support.workflow_rules.planned import current_graph_planned_events

    @cache
    def events():
        return current_graph_planned_events(graph, owner=owner, definition=definition)

    return events


def _planned(context, inputs, params):
    events = context.require("planned_event_analysis")()
    return RuleResult({"events": RuleRecord("vibeflow.planned_events.v1", events)},
                      tuple(item for item in events if isinstance(item, Finding)))
