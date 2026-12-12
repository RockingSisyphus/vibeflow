"""Explicit, same-scope analysis and checks for the standard Workflow Ruleset."""
from dataclasses import replace

from vibeflow.core.findings import HealthFinding
from vibeflow.targets.shared.rule_support.coordination import GRAPH_CHECKS
from vibeflow.targets.shared.quality_support.workflow_rules.mainline import mainline_findings
from vibeflow.core.rules import RuleCall, RuleDescriptor, RuleRecord, RuleRelation, RuleResult, RulesetDescriptor
from vibeflow.targets.shared.quality_support.workflow_rules.connectivity import check_connectivity
from vibeflow.targets.shared.rule_support.graph import _flow, _join, _duplicates, _planned, entry_branch_analysis, planned_event_analysis

ANALYSIS = "vibeflow.graph_analysis.v1"
REVIEW = "vibeflow.workflow_review.v1"
WORKFLOW_TOPICS = ("flow", "connectivity", "join", "nodeset_types", "duplicates", "planned", "review")


def workflow_plan_resources():
    rules = [RuleDescriptor("vibeflow.workflow.analysis", outputs={"graphs": ANALYSIS}, level="graph")]
    for name in WORKFLOW_TOPICS:
        outputs = {"events": "vibeflow.planned_events.v1"} if name == "planned" else ({"review": REVIEW} if name == "review" else {})
        parameters = {}
        if name == "nodeset_types":
            parameters = {
                "params_schema": {
                    "nodeset_max_depth": {"type": "integer", "minimum": 1},
                    "nodeset_warn_width": {"type": "integer"},
                },
                "params_defaults": {"nodeset_max_depth": 4, "nodeset_warn_width": 10},
            }
        rules.append(RuleDescriptor("vibeflow.workflow." + name, inputs={"analysis": ANALYSIS},
            outputs=outputs, level="graph", **parameters))
    rules.append(
        RuleDescriptor("vibeflow.workflow", description="Aggregate explicit workflow checks.",
            inputs={"events": "vibeflow.planned_events.v1", "review": REVIEW},
            outputs={"planned_events": "vibeflow.planned_events.v1", "workflow_review": REVIEW}, level="graph")
    )
    return tuple(rules)


def workflow_plan_handlers():
    return {"vibeflow.workflow.analysis": analysis, "vibeflow.workflow": summary,
        "vibeflow.workflow.review": review,
        **{"vibeflow.workflow." + name: check for name, check in GRAPH_CHECKS.items()},
        **{"vibeflow.workflow." + name: topic(name) for name in WORKFLOW_TOPICS if name not in {"review", "nodeset_types"}},
        "vibeflow.workflow.nodeset_types": nodeset_types}


def workflow_ruleset():
    return RulesetDescriptor("vibeflow.workflow",
        calls=(RuleCall("analysis", rule_id="vibeflow.workflow.analysis"),
               *(RuleCall(name, rule_id="vibeflow.workflow." + name) for name in WORKFLOW_TOPICS),
               *(RuleCall(name, rule_id="vibeflow.workflow." + name) for name in GRAPH_CHECKS),
               RuleCall("summary", rule_id="vibeflow.workflow")),
        relations=(*(RuleRelation(name, "analysis", "requires", {"analysis": "graphs"}) for name in WORKFLOW_TOPICS),
                   *(RuleRelation("summary", name, "requires") for name in GRAPH_CHECKS),
                   RuleRelation("summary", "planned", "requires", {"events": "events"}),
                   RuleRelation("summary", "review", "requires", {"review": "review"}),
                   *(RuleRelation("summary", name, "requires") for name in WORKFLOW_TOPICS if name not in {"planned", "review"})),
        entrypoints={"static": ("summary",), "run": ("summary",)},
        workflow_default=True, graph_scope="effective_subtree")


def graph_subject_facts(subject, current, metrics, *, sites, bindings):
    """Publish common Rule facts for one responsible graph."""
    return {
        "graph": current,
        "call_sites": {node.definition_id: sites[node.definition_id] for node in current.nodes
                       if node.definition_id in sites},
        "bound_workflow_operations": {node.id: bound.actions for node in current.nodes
            if bindings and not subject.declaration_only and
            (bound := bindings.calls.get((*subject.call_path, node.id))) and bound.actions},
        "owner": subject.owner,
        "call_path": subject.call_path,
        "declaration_graph": subject.graph,
        "definition": subject.definition,
        "call_definitions": {node.id: node.definition_id for node in current.nodes},
        "node_similarities": {
            node.id: node.similar_to.to_dict() for node in current.nodes if node.similar_to.node
        },
        "node_metrics": metrics,
        "fingerprints": {
            key: str(value["run_pure_fingerprint"])
            for key, value in metrics.items() if value.get("run_pure_fingerprint")
        },
    }


def graph_task_facts(task, collect):
    """Reuse the responsible subject's facts at the top level and in graphs."""
    graphs = tuple(collect(task, subject) for subject in task.subjects)
    for facts in graphs:
        facts["planned_event_analysis"] = planned_event_analysis(
            facts["graph"], owner=facts["owner"], definition=facts.get("definition"))
        facts["entry_branch_analysis"] = entry_branch_analysis(facts["graph"], facts.get("compiled"))
    primary = next(facts for subject, facts in zip(task.subjects, graphs) if subject is task.subject)
    return {**primary, "graphs": graphs}


def graph_contexts(context, inputs):
    """Select only responsible graphs recorded by this plan's analysis."""
    available = context.facts.get("graphs", ({"graph": context.require("graph"),
        "compiled": context.facts.get("compiled"), "owner": context.facts.get("owner", "pipeline"), "call_path": ()},))
    wanted = {tuple(item["call_path"]) for item in inputs["analysis"].value["graphs"]}
    for item in available:
        if tuple(item["call_path"]) in wanted:
            yield replace(context, facts={**context.facts, **item})


def analysis(context, inputs, params):
    graphs = context.facts.get("graphs", ({"graph": context.require("graph"),
        "owner": context.facts.get("owner", "pipeline"), "call_path": ()},))
    return RuleResult({"graphs": RuleRecord(ANALYSIS, {"graphs": tuple(
        {"owner": item["owner"], "call_path": item["call_path"], "node_count": len(item["graph"].nodes)}
        for item in graphs), **_nodeset_analysis(context, graphs)})})


def _nodeset_analysis(context, graphs):
    """Analyze declaration relationships without fabricating execution calls."""
    from vibeflow.core.nodeset_dependencies import analyze_nodeset_dependencies, nodeset_dependency_cycles, nodeset_depth_violations
    from vibeflow.core.nodeset_dependencies import nodeset_call_target
    owned = {item["definition"].type_key: item["definition"] for item in graphs if item.get("definition") is not None}
    definitions = dict(owned)
    pending = list(owned.values())
    background = context.facts.get("global_graph", context.require("graph"))
    declaration_subtree = (context.subject.get("kind") == "nodeset_definition"
        and context.scope.get("graph_scope") == "effective_subtree")
    while pending:
        definition = pending.pop()
        graph = definition.graph
        for node in graph.nodes:
            key = nodeset_call_target(node)
            child = graph.nodeset_types.get(key) or background.nodeset_types.get(key)
            if child is None or key in definitions:
                continue
            if declaration_subtree and child.graph.rulesets is None:
                definitions[key] = child
                pending.append(child)
            else:
                definitions[key] = replace(child, graph=replace(child.graph, nodes=(), edges=(), nodeset_types={}))
    graph = replace(context.require("graph"), nodeset_types=definitions)
    return {
        "nodeset_widths": tuple({"type_key":key, "node_count":len(item.graph.nodes),
            "call_paths":tuple(graph["call_path"] for graph in graphs
                if graph.get("definition") is not None and graph["definition"].type_key == key)
                if context.subject.get("kind") != "nodeset_definition" else ()}
            for key,item in owned.items()),
        "nodeset_cycles": tuple(cycle for cycle in nodeset_dependency_cycles(analyze_nodeset_dependencies(graph))
            if set(cycle) & owned.keys() and (not declaration_subtree or cycle[0] in owned)),
        "nodeset_depths": tuple(item.to_details() for item in nodeset_depth_violations(graph, max_depth=1)
            if item.chain[0] in owned),
    }


def topic(name):
    checker = {"flow": _flow, "connectivity": check_connectivity, "join": _join,
               "duplicates": _duplicates, "planned": _planned}[name]
    def check(context, inputs, params):
        findings, events, unavailable = [], [], False
        for local in graph_contexts(context, inputs):
            if name == "duplicates" and not {"fingerprints", "node_metrics"} <= local.facts.keys():
                continue
            if name in {"flow", "connectivity", "join"} and local.facts.get("compiled") is None:
                unavailable = True
                continue
            result = checker(local, {}, params)
            findings.extend(replace(item, details={**item.details, "owner": local.facts["owner"],
                "call_path": local.facts.get("call_path", ())}) for item in result.findings)
            if name == "planned":
                events.extend(result.records["events"].value)
        records = {"events": RuleRecord("vibeflow.planned_events.v1", events)} if name == "planned" else {}
        return RuleResult(records, tuple(findings), state="unavailable" if unavailable else "completed")
    return check


def review_graph(context):
    findings = []
    owner = context.facts.get("owner", "pipeline")
    graph = context.require("graph")
    for node in graph.nodes:
        if not node.id or node.id != node.id.lower() or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in node.id):
            findings.append(HealthFinding(code="GRAPH.SMELL.CONFUSING_NODE_NAME", severity="warning",
                object_type="node", object_id=node.id, failure_layer="topology",
                message=f"node name should use lowercase snake_case: {node.id}"))
        for name in ("display_name", "description"):
            if not getattr(node.metadata, name, "").strip():
                findings.append(HealthFinding(code="GRAPH.SMELL.MISSING_NODE_" + name.upper(), severity="warning",
                    object_type="node", object_id=node.id, failure_layer="topology",
                    message=f"config node '{node.id}' should declare {name} for readable workflow diagrams", details={"field": name, "owner": owner}))
    compiled = context.facts.get("compiled")
    if compiled is not None:
        findings.extend(mainline_findings(graph, compiled, owner=owner, call_path=context.facts.get("call_path", ())))
    return tuple(findings)


def review_result(findings):
    """Keep the v1 mainline field for readers. Diagnostics live in findings."""
    return RuleResult({"review": RuleRecord(REVIEW, {"mainline": {}})}, tuple(findings))


def review(context, inputs, params):
    return review_result(item for local in graph_contexts(context, inputs) for item in review_graph(local))


def summary(context, inputs, params):
    return RuleResult({"planned_events": inputs["events"], "workflow_review": inputs["review"]})


def nodeset_types(context, inputs, params):
    # Boundary definitions in graph facts deliberately omit child bodies.
    findings = []
    measured = inputs["analysis"].value
    max_depth = params["nodeset_max_depth"]
    warn_width = params["nodeset_warn_width"]
    if not isinstance(max_depth, int) or isinstance(max_depth, bool) or max_depth <= 0:
        raise ValueError("nodeset max depth must be a positive integer")
    for item in measured["nodeset_widths"]:
        count = item["node_count"]
        if count > warn_width:
            findings.append(HealthFinding(code="NODESET.SMELL.TOO_WIDE", severity="warning",
                object_type="nodeset", object_id=item["type_key"],
                failure_layer="topology", message=f"nodeset has {count} internal nodes; consider splitting it",
                suggested_fix_type="fix_nodeset", details={"node_count": count, "limit": warn_width,
                    "call_paths": item["call_paths"]}))
    for cycle in measured["nodeset_cycles"]:
        findings.append(HealthFinding(code="NODESET.RECURSION", severity="error",
            object_type="nodeset", object_id=cycle[0], failure_layer="topology",
            message="nodeset recursion is forbidden: " + " -> ".join(cycle),
            suggested_fix_type="fix_nodeset", details={"cycle":cycle}))
    for item in measured["nodeset_depths"]:
        depth = item["actual_depth"]
        if depth > max_depth:
            findings.append(HealthFinding(code="NODESET.NESTING.DEPTH_EXCEEDED", severity="error",
                object_type="nodeset", object_id=item["chain"][0],
                failure_layer="topology", message=f"nodeset nesting depth {depth} exceeds configured maximum {max_depth}",
                suggested_fix_type="fix_nodeset", details={**item, "limit": max_depth}))
    return RuleResult(findings=tuple(findings))
