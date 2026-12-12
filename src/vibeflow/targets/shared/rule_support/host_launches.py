"""Project policies for independent host triggers and indirect launches."""
from collections import Counter, defaultdict, deque
from dataclasses import replace

from vibeflow.core.findings import HealthFinding
from vibeflow.core.workflows.entries import default_entry_name
from vibeflow.core.rules import RuleCall, RuleDescriptor, RuleRecord, RuleRelation, RuleResult
from .coordination import is_runner

LAUNCHES = "vibeflow.host_launches.v1"
COVERAGE = "vibeflow.source_coverage.v1"
PREFIX = "vibeflow.project."


def declarations():
    from .source_quality import source_quality_resources
    outputs = {"launches": LAUNCHES}
    rules = (
        RuleDescriptor(PREFIX + "source_coverage", level="project", outputs={"coverage": COVERAGE}),
        RuleDescriptor(PREFIX + "launch_analysis", level="project", outputs=outputs),
        RuleDescriptor(PREFIX + "launch_registration", level="project", inputs=outputs),
        RuleDescriptor(PREFIX + "hidden_coordination", level="project", inputs=outputs),
        replace(source_quality_resources()[0], id=PREFIX + "host_files", level="project"),
    )
    calls = tuple(RuleCall(rule.id.removeprefix(PREFIX), rule_id=rule.id) for rule in rules[:-1])
    relations = tuple(RuleRelation(name, "launch_analysis", "requires", {"launches": "launches"})
                      for name in ("launch_registration", "hidden_coordination"))
    return rules, calls, relations


def _finding(site, code, message, severity="error", /, **details):
    return HealthFinding(code=code, severity=severity, object_type="file", object_id=site["path"],
        source_location={k:site[k] for k in ("path", "line", "column") if k in site},
        message=message, failure_layer="rule", details=details)


def source_coverage(context, inputs, params):
    project = context.facts["project"]
    files = project.get("source_coverage", ())
    config = project.get("workflow_hosts", {})
    value = {"complete":project.get("host_analysis_complete", False), "files":files,
             "sources":config.get("sources", ()), "exclude":config.get("exclude", ()),
             "counts":dict(Counter(item["role"] for item in files))}
    findings = tuple(_finding(item, "PROJECT.HOST.INCOMPLETE", item["message"], "warning")
                     for item in project.get("host_issues", ()))
    return RuleResult({"coverage":RuleRecord(COVERAGE, value)}, findings)


def host_files(context, inputs, params):
    from .source_quality import _files
    host = context.facts["project"].get("host_quality")
    if host is None:
        return RuleResult()
    return _files(replace(context, facts={"source_quality": host}), inputs, params)


def _is_launch(site):
    return is_runner(site) or (site.get("artifact") and site["resolved_symbol"] in {"runWorkflow", "runWorkflowAsync"})


def _roots(site, callers):
    """Walk backwards from a product call, keeping one shortest path per caller."""
    queue = deque([(site, ())])
    visited = set()
    found = False
    while queue:
        current, path = queue.popleft()
        key = current["path"], current["caller"]
        if not callers.get(key):
            found = True
            yield current, (*path, key), False
        elif key not in visited:
            visited.add(key)
            queue.extend((parent, (*path, key)) for parent in callers[key])
    if not found:
        yield site, ((site["path"], site["caller"]),), True


def launch_analysis(context, inputs, params):
    sites = context.facts["project"].get("call_sites", ())
    callers, callbacks = defaultdict(list), defaultdict(list)
    for site in sites:
        if site["resolved_symbol"] and site["resolved_path"] and not _is_launch(site):
            callers[site["resolved_path"], site["resolved_symbol"]].append(site)
        if _is_launch(site):
            for item in site["callbacks"]:
                callbacks[item["path"], item["symbol"]].append({"path":site["path"], "line":site["line"], "key":item["key"]})
    launches = []
    for site in sites:
        if not _is_launch(site):
            continue
        for start, path, circular in _roots(site, callers):
            locations = [{key: row[key] for key in ("path", "caller", "line", "column")} for row in (site, start)]
            launches.append({"site":locations[0], "start":locations[1], "chain":path,
                "target":site.get("artifact"), "entry":site.get("entry"), "dynamic_entry":site["dynamic_entry"],
                "circular":circular, "callbacks":[cb for key in path for cb in callbacks.get(key, ())]})
    return RuleResult({"launches":RuleRecord(LAUNCHES, launches)})


def _workflows(project):
    return {(root["id"], workflow["path"]):workflow["declaration"]["pipeline"]
            for root in project["roots"] for workflow in root["workflows"]}


def _entry(pipeline, name):
    entries = pipeline.get("entries") or {}
    return name or default_entry_name(entries, pipeline.get("default_entry"))


def _matches(item, launch, pipeline):
    start = launch["start"]
    expected = item["workflow"]
    return (item["path"] == start["path"] and item["symbol"] == start["caller"]
        and item.get("line", start["line"]) == start["line"]
        and expected["root"] == launch["target"]["root"] and expected["path"] == launch["target"]["path"]
        and _entry(pipeline, expected.get("entry")) == _entry(pipeline, launch["entry"]))


def launch_registration(context, inputs, params):
    project = context.facts["project"]
    if not project.get("usage_complete") or not project["inventory_complete"]:
        return RuleResult()
    workflows, findings = _workflows(project), []
    config = project["workflow_hosts"]
    entries = config.get("entries", ())
    scanned = {row["path"] for row in project.get("source_coverage", ()) if row["role"] == "host"}
    for item in (*entries, *config.get("artifacts", ())):
        ref = item["workflow"]
        pipeline = workflows.get((ref["root"], ref["path"]))
        if pipeline is None or ("entry" in ref and ref["entry"] not in (pipeline.get("entries") or {})):
            findings.append(_finding(item, "PROJECT.LAUNCH.UNKNOWN_TARGET", "Unknown workflow or named entry", target=ref))
        if "symbol" in item and item["path"] not in scanned:
            findings.append(_finding(item, "PROJECT.LAUNCH.OUTSIDE_SCOPE", "Registered trigger is outside host analysis", "warning"))
    for launch in inputs["launches"].value:
        target = launch["target"]
        if not target or launch["dynamic_entry"] or launch["circular"]:
            continue
        pipeline = workflows.get((target.get("root"), target.get("path")), {})
        if not any(_matches(item, launch, pipeline) for item in entries):
            start = launch["start"]
            findings.append(_finding(start, "PROJECT.LAUNCH.UNREGISTERED",
                f"Unregistered host launch from {start['caller']} to {target.get('path')} ({launch['entry'] or 'default'}).",
                **launch))
    return RuleResult(findings=tuple(findings))


def hidden_coordination(context, inputs, params):
    findings = []
    for launch in inputs["launches"].value:
        if launch["callbacks"]:
            findings.append(_finding(launch["site"], "PROJECT.LAUNCH.CALLBACK",
                "A callback supplied to a workflow can start a workflow. Review its invocation and trigger.",
                "warning", **launch))
        elif not launch["target"] or launch["dynamic_entry"] or launch["circular"]:
            findings.append(_finding(launch["site"], "PROJECT.LAUNCH.UNRESOLVED",
                "A workflow runner was identified but the target, entry or trigger could not be resolved.",
                "warning", **launch))
    return RuleResult(findings=tuple(findings))


def handlers():
    return {PREFIX + handler.__name__:handler for handler in
            (source_coverage, launch_analysis, launch_registration, hidden_coordination, host_files)}
