"""Static collaboration policies over Target facts. Never load an implementation."""
from collections.abc import Mapping
from posixpath import normpath

from vibeflow.core.constants import TARGET_FEATURE_GLOBAL_STATE
from vibeflow.core.findings import HealthFinding
from vibeflow.core.flow import STATUS_PLANNED
from vibeflow.core.rules import RuleDescriptor, RuleResult
from vibeflow.core.workflows.operations import OPERATIONS, node_operations


def _location(site):
    return {key: site[key] for key in ("path", "line", "column")}


def _operations(context):
    definitions = context.facts["node_definitions"]
    if not isinstance(definitions, Mapping):
        definitions = {item.id: item for item in definitions}
    for graph in context.facts["graphs"]:
        for node in graph["graph"].nodes:
            if node.status == STATUS_PLANNED:
                continue
            descriptor = definitions.get(node.definition_id)
            if descriptor is None:
                continue
            for site in graph["call_sites"].get(node.definition_id, ()):
                chain = site["chain"]
                if site["origin"] != "context" or len(chain) != 2 or chain[0] != "workflow" or chain[1] not in OPERATIONS:
                    continue
                yield graph, node, descriptor, site, chain[1]


def _finding(graph, node, site, operation, code, message, **details):
    path = (*graph["call_path"], node.id)
    return HealthFinding(code=code, severity="error", object_type="node", object_id="/".join(path),
        message=f"{node.definition_id} at {'/'.join(path)} uses context.workflow.{operation}(). {message}",
        source_location=_location(site), failure_layer="rule",
        details={"call_path": path, "definition_id": node.definition_id, "operation": operation, **details})


def operation_declaration(context, inputs, params):
    findings = []
    for graph, node, descriptor, site, operation in _operations(context):
        if isinstance(descriptor, Mapping):
            kind = descriptor["type_descriptor"]["flow_kind"]
        else:
            kind = descriptor.type_descriptor.flow_kind
        declared = tuple(item["operation"] for item in node_operations(node, descriptor))
        if kind != "workflow" or operation not in declared:
            findings.append(_finding(graph, node, site, operation, "WORKFLOW.OPERATION.UNDECLARED",
                f"Use a Workflow NodeType and declare '{operation}' in workflow_operations.",
                flow_kind=kind, declared=declared))
    return RuleResult(findings=tuple(findings))


def operation_target(context, inputs, params):
    findings = []
    for graph, node, _, site, operation in _operations(context):
        bound = graph["bound_workflow_operations"].get(node.id, ())
        action = next((item for item in bound if item["operation"] == operation and "workflow" in item), None)
        if not action or action.get("planned"):
            continue
        actual = dict(site.get("target", {}))
        if "path" in actual:
            actual["path"] = normpath(actual["path"].replace("\\", "/"))
        target = action["workflow"]
        # A known object without an entry requests the default. A dynamic field
        # has no literal value, but its presence prevents inferring that default.
        fields = site.get("workflow_fields")
        if fields is not None and "path" in fields:
            if "entry" not in fields:
                actual["entry"] = None
            root = context.facts.get("global_graph", graph["graph"]).root_id
            if "root" not in fields and root:
                actual["root"] = root
        if any(target.get(key) != value for key, value in actual.items()) or (
                operation == "call" and site.get("launch") and site["launch"] != action["launch"]["kind"]):
            findings.append(_finding(graph, node, site, operation, "WORKFLOW.OPERATION.TARGET_MISMATCH",
                "The literal target or launch kind differs from the effective call configuration.",
                actual=actual, expected=target, launch=site.get("launch"), expected_launch=action.get("launch", {}).get("kind")))
    return RuleResult(findings=tuple(findings))


def global_state_lock(context, inputs, params):
    findings = []
    for graph in context.facts["graphs"]:
        compiled = graph.get("compiled")
        if not compiled:
            continue
        domains = compiled.execution_domains
        for key, execution in domains.flow_executions.items():
            if len(key) != 1 or TARGET_FEATURE_GLOBAL_STATE not in execution.required_features or key in domains.call_locks:
                continue
            path = ".".join((*graph["call_path"], *key))
            findings.append(HealthFinding(code="GRAPH.EXECUTION_LOCK.GLOBAL_STATE_UNCOORDINATED",
                severity="warning", object_type="node", object_id=path, failure_layer="rule",
                message=f"global_state node '{path}' has no effective execution_lock and will run without coordination",
                details={"owner": graph["owner"], "node": path, "source": path, "target": "",
                    "severity": "warning", "execution_lock": None,
                    "suggested_fixes": ["declare execution_lock on the node or an enclosing scope when concurrent runs may conflict"]}))
    return RuleResult(findings=tuple(findings))


def is_runner(site):
    """Recognize a resolved product export or the result of a framework factory."""
    chain = tuple(site["chain"])
    if site.get("workflow_module") and chain in {("runWorkflow",), ("runWorkflowAsync",)}:
        return True
    return (site.get("module") or "").split(".")[0] == "vibeflow" and len(chain) >= 3 and (
        chain[-3] in {"load_bundle", "PythonBundle", "PipelineRuntime"} and chain[-2] == "()" and chain[-1] in {"run", "run_async"})


def direct_launch(context, inputs, params):
    subject = context.subject
    identifier = subject.get("definition_id", subject.get("id"))
    return RuleResult(findings=tuple(HealthFinding(code="WORKFLOW.LAUNCH.DIRECT", severity="error",
        object_type=subject["kind"], object_id=identifier, failure_layer="rule", source_location=_location(site),
        message=f"{identifier} directly starts a workflow. Use declared workflow collaboration.",
        details={"module": site.get("module"), "caller": site["caller"], "export": site["chain"][-1]})
        for site in context.facts.get("call_sites", ()) if is_runner(site)))


def callback_delegation(context, inputs, params):
    identifier = context.subject.get("definition_id")
    sites = [item for item in context.facts.get("call_sites", ()) if item["implementation"]]
    external = [item for item in sites if item["origin"] == "inputs" and item["chain"] and item["statements"] <= 4]
    if not identifier or len(external) != 1 or len(sites) != 1 or not external[0].get("forwarded"):
        return RuleResult()
    site = external[0]
    method = ".".join(site["chain"])
    return RuleResult(findings=(HealthFinding(code="WORKFLOW.CALLBACK.REVIEW", severity="warning",
        object_type="node", object_id=identifier, failure_layer="rule", source_location=_location(site),
        message=f"{identifier} forwards an input callback result. Review the host implementation of {method}.",
        details={"input": site["chain"][0], "method": method, "resolution": "unknown"}),))


GRAPH_CHECKS = {"operation_declaration": operation_declaration, "operation_target": operation_target,
                "global_state_lock": global_state_lock}
SOURCE_CHECKS = {"vibeflow.direct_workflow_launch": direct_launch, "vibeflow.callback_delegation": callback_delegation}


def coordination_resources():
    return (*(RuleDescriptor("vibeflow.workflow." + key, level="graph") for key in GRAPH_CHECKS),
            *(RuleDescriptor(key, scope="source") for key in SOURCE_CHECKS))
