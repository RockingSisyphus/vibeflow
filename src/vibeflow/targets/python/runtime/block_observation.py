"""Optional block events and hooks around the Python graph scheduler."""
from time import perf_counter

from vibeflow.core.compiler import explicit_flow_cycles
from .errors import DelegateCliExit, PipelineRuntimeError
from .helpers import elapsed_ms
from .options import BlockTracePolicy
from .scheduler import run_graph, run_graph_async
from .summaries import summarize_mapping


def graph_trace_failures(workflow):
    """Derive which graphs can provide block events from the executable plan."""
    reasons = {}

    def visit(block):
        if block.id in reasons:
            return reasons[block.id]
        nodes = {node.id: node for node in block.nodes}
        children = {node.id: visit(workflow.block(node.child_block)) for node in block.nodes if node.child_block}
        reason = ""
        if not block.order:
            reason = "empty_graph"
        elif explicit_flow_cycles(nodes, tuple(route for route in block.routes if route.schedule)):
            reason = "explicit_flow_cycle"
        else:
            for name in block.order:
                node = nodes[name]
                if node.planned_behavior == "python_stub":
                    reason = f"{name}:planned_stub"
                elif node.is_nodeset:
                    if name not in children:
                        reason = f"{name}:missing_subplan"
                    elif children[name]:
                        reason = f"{name}:body_not_graph_compiled:{children[name]}"
                if reason:
                    break
        reasons[block.id] = reason
        return reason

    visit(workflow.block(workflow.entry_block))
    return reasons


def _observe(runtime):
    policy = runtime.runtime_options.block_trace
    if policy is BlockTracePolicy.OFF:
        return False
    reason = runtime._plan.block_trace_failure
    if reason and policy is BlockTracePolicy.REQUIRED:
        raise PipelineRuntimeError(f"block execution requires block observation: pipeline: {reason}")
    return not reason


def _record_exit(runtime, name, started, outputs):
    options = runtime.runtime_options
    summary = {"output_summary": summarize_mapping(outputs)} if options.trace == "full" or options.node_hooks else {}
    runtime._record_runtime_event("block_exit", name, "block", elapsed_ms=elapsed_ms(started), **summary)


def _record_failure(runtime, name, started, error):
    runtime._record_failure_event("block_failed", name, "block", failure=str(error),
                                  elapsed_ms=elapsed_ms(started), error=error)


def execute_graph(runtime, state):
    if not _observe(runtime):
        return run_graph(runtime, state)
    nodes = runtime._plan.order
    name, started = f"graph:{nodes[0]}", perf_counter()
    runtime._record_runtime_event("block_enter", name, "block")
    runtime._call_runtime_plugins("before_block", name, nodes)
    try:
        last, outputs = run_graph(runtime, state)
        _record_exit(runtime, name, started, outputs)
        runtime._call_runtime_plugins("after_block", name, nodes)
        return last, outputs
    except DelegateCliExit:
        raise
    except BaseException as error:
        _record_failure(runtime, name, started, error)
        runtime._call_runtime_plugins("block_failed", name, nodes, str(error), primary=error)
        raise


async def execute_graph_async(runtime, state, *, supervisor=None):
    if not _observe(runtime):
        return await run_graph_async(runtime, state, supervisor=supervisor)
    nodes = runtime._plan.order
    name, started = f"graph:{nodes[0]}", perf_counter()
    runtime._record_runtime_event("block_enter", name, "block")
    await runtime._call_runtime_plugins_async("before_block", name, nodes)
    try:
        last, outputs = await run_graph_async(runtime, state, supervisor=supervisor)
        _record_exit(runtime, name, started, outputs)
        await runtime._call_runtime_plugins_async("after_block", name, nodes)
        return last, outputs
    except DelegateCliExit:
        raise
    except BaseException as error:
        _record_failure(runtime, name, started, error)
        await runtime._call_runtime_plugins_async("block_failed", name, nodes, str(error), primary=error)
        raise
