"""Named entry declarations and their checked graph projections."""

from __future__ import annotations

from dataclasses import dataclass, replace
from collections.abc import Mapping
from typing import TYPE_CHECKING

from vibeflow.core.contracts import PipelineInputSpec, PipelineOutputSpec, parse_pipeline_inputs, parse_pipeline_outputs

if TYPE_CHECKING:
    from vibeflow.core.compiler import CompiledGraph
    from vibeflow.core.findings import HealthFinding
    from vibeflow.core.flow import GraphConfig, EdgeSpec, NodeCallSpec
    from vibeflow.core.models import CoreCompilation


@dataclass(frozen=True)
class EntrySpec:
    start: str
    inputs: tuple | None = None
    outputs: tuple | None = None

    def to_dict(self):
        result = {"start": self.start}
        if self.inputs is not None:
            result["inputs"] = [item.to_dict() for item in self.inputs]
        if self.outputs is not None:
            result["outputs"] = [item.to_dict() for item in self.outputs]
        return result


class EntryScopeError(ValueError):
    def __init__(self, field):
        self.field = field
        super().__init__(f"{field} is only valid in the workflow's root pipeline")


def parse_graph_entries(pipeline, *, node_ids, workflow_root, field):
    if not workflow_root:
        for name in ("entries", "default_entry", "entry_mode"):
            if name in pipeline:
                raise EntryScopeError(f"{field}.{name}")
        return {}
    return parse_entries(pipeline.get("entries", {}), node_ids=node_ids,
        default=pipeline.get("default_entry", ""), field=f"{field}.entries")


def parse_entries(value, *, node_ids, default="", field="pipeline.entries"):
    if not isinstance(value, Mapping):
        raise ValueError(f"{field} must be an object")
    result = {}
    for name, raw in value.items():
        location = f"{field}.{name}"
        if not isinstance(name, str) or not name.strip() or not isinstance(raw, Mapping):
            raise ValueError(f"{location} must name an entry object")
        if set(raw) - {"start", "inputs", "outputs"}:
            raise ValueError(f"{location} allows only start, inputs and outputs")
        start = raw.get("start")
        if not isinstance(start, str) or start not in node_ids:
            raise ValueError(f"{location}.start must name an existing node")
        result[name] = EntrySpec(start,
            parse_pipeline_inputs(raw["inputs"], field=location + ".inputs") if "inputs" in raw else None,
            parse_pipeline_outputs(raw["outputs"], field=location + ".outputs") if "outputs" in raw else None)
    if not isinstance(default, str) or default and default not in result:
        raise ValueError("default_entry must name a declared entry")
    return result


def default_entry_name(entries, default=""):
    return default or (next(iter(entries)) if len(entries) == 1 else None)


class WorkflowEntryError(ValueError):
    def __init__(self, requested, available):
        self.requested = requested
        self.available = tuple(available)
        choices = ", ".join(self.available)
        if requested is None:
            self.code = "WORKFLOW.ENTRY.REQUIRED"
            message = f"select a workflow entry: {choices}"
        else:
            self.code = "WORKFLOW.ENTRY.UNKNOWN"
            message = f"unknown workflow entry: {requested!r}"
            if choices:
                message += f"; available entries: {choices}"
        super().__init__(message)


def choose_entry(entries, default="", entry=None):
    if not entries and entry is None:
        return None
    selected = entry if entry is not None else default_entry_name(entries, default)
    if selected not in entries:
        raise WorkflowEntryError(entry, entries)
    return selected


@dataclass(frozen=True)
class CompiledEntry:
    """Checked nodes, authored edges, public ports and resolved topology for an entry."""

    nodes: tuple[NodeCallSpec, ...]
    edges: tuple[EdgeSpec, ...]
    inputs: tuple[PipelineInputSpec, ...]
    outputs: tuple[PipelineOutputSpec, ...]
    topology: CompiledGraph
    findings: tuple[HealthFinding, ...]

    def graph_for(self, graph: GraphConfig, name: str) -> GraphConfig:
        # Graph rules may limit the caller's Nodeset definitions. Carry that
        # scope into the entry rather than restoring the unscoped registry.
        return replace(graph, nodes=self.nodes, edges=self.edges, inputs=self.inputs,
            outputs=self.outputs, entries={}, default_entry="", selected_entry=name)


def project_entry(graph, compiled, selected):
    """Project the caller's graph using an already selected entry."""
    if selected is None:
        return graph, compiled
    result = compiled.entries[selected]
    return result.graph_for(graph, selected), result.topology


def entry_memberships(entries, compiled):
    """Find the calls reached by each start using the resolved schedule edges."""
    outgoing = {}
    for edge in compiled.schedule_edges:
        outgoing.setdefault(edge.source, []).append(edge.target)
    for name, definition in entries.items():
        start = definition.start
        if start not in compiled.flow_topology.entries:
            raise ValueError(f"entry '{name}' must start at a terminal without incoming schedule edges")
        active, pending = set(), [start]
        while pending:
            current = pending.pop()
            if current not in active:
                active.add(current)
                pending.extend(outgoing.get(current, ()))
        yield name, active


def project_entry_config(graph, selected, active):
    """Filter a checked graph using a previously prepared entry selection."""
    definition = graph.entries[selected]
    keep_edges = lambda values: tuple(e for e in values if e.source in active and e.target in active)
    return replace(graph, nodes=tuple(n for n in graph.nodes if n.id in active),
        edges=keep_edges(graph.edges),
        inputs=graph.inputs if definition.inputs is None else definition.inputs,
        outputs=graph.outputs if definition.outputs is None else definition.outputs,
        entries={}, default_entry="", selected_entry=selected)

def project_execution_entry(compilation: CoreCompilation, name) -> CoreCompilation:
    """Project checked execution facts and diagnostics for the selected name."""
    from vibeflow.core.nodeset_dependencies import reachable_nodeset_types

    graph = compilation.workflow.graph
    if name is None:
        return compilation
    compiled = compilation.compiled_graph
    if compiled.execution_entry is not None and name != compiled.execution_entry:
        from vibeflow.core.compiler import GraphCompileError
        raise GraphCompileError(f"entry '{name}' was outside the checked execution scope "
                                f"'{compiled.execution_entry}'", "GRAPH.ENTRY.EXECUTION_SCOPE")
    checked = compiled.entries[name]
    selected = checked.graph_for(graph, name)
    selected = replace(selected, nodeset_types=reachable_nodeset_types(selected))
    return replace(compilation, workflow=replace(compilation.workflow, graph=selected),
                   compiled_graph=checked.topology, findings=checked.findings)
