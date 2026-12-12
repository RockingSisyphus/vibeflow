"""Python-specific leaf review in the explicit Workflow dependency plan."""
from dataclasses import replace

from vibeflow.targets.shared.rule_support.workflow import graph_contexts, review_graph, review_result


def workflow_review(context, inputs, params):
    from vibeflow.targets.python.rules.graph.node_config import current_node_configuration_warnings
    from vibeflow.targets.python.rules.graph.nodeset_types import current_nodeset_declaration_findings
    from vibeflow.targets.python.rules.graph.planned_implementation import python_stub_findings
    from vibeflow.targets.shared.quality_support.workflow_rules.planned import PlannedImplementationCheck
    findings = []
    registry = context.facts.get("registry")
    for local in graph_contexts(context, inputs):
        graph = local.require("graph")
        current = list(review_graph(local))
        if registry is not None:
            current.extend(current_node_configuration_warnings(local.facts.get("declaration_graph", graph),
                owner=local.facts["owner"], global_config=local.facts.get("global_config"),
                overrides=local.facts.get("overrides", {})))
            current.extend(current_nodeset_declaration_findings(local.facts.get("declaration_graph", graph),
                definition=local.facts.get("definition"), registry=registry, owner=local.facts["owner"]))
        for event in local.require("planned_event_analysis")():
            if isinstance(event, PlannedImplementationCheck):
                current.extend(python_stub_findings(event))
        findings.extend(replace(item, details={**item.details, "owner": local.facts["owner"],
            "call_path": local.facts.get("call_path", ())}) for item in current)
    return review_result(findings)
