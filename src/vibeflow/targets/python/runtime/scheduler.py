"""One ready/dispatch state machine with synchronous and asyncio execution."""
import asyncio
from dataclasses import dataclass

from vibeflow.coordination.async_support import cancel_once
from vibeflow.core.contracts import CARDINALITY_EXACTLY_ONE
from vibeflow.core.flow import JOIN_POLICY_ALL, JOIN_POLICY_ANY_ACTIVE
from .errors import PipelineRuntimeError, WorkflowEndNotReached
from .edge_plugins import edge_decision
from .lifecycle import CancellationSignal


@dataclass(eq=False)
class _Dispatch:
    limit: int
    active: int = 0


class _Schedule:
    def __init__(self, runtime, state):
        self.runtime, self.state = runtime, state
        block = runtime._plan.block
        self.pending: dict[str, set[_Dispatch]] = {name: set() for name in block.entries}
        self.readiness = block.readiness
        self.active: dict[str, set[_Dispatch]] = {}
        self.last = ("", {})

    def _trigger_ready(self, check):
        active = self.state.active_edges
        if check.policy == JOIN_POLICY_ALL:
            return all(token in active for token in check.tokens)
        if check.policy == JOIN_POLICY_ANY_ACTIVE:
            return any(token in active for token in check.tokens)
        return True

    def _inputs_ready(self, frame):
        inbox = self.state.inboxes[frame.id]
        return all(
            requirement.cardinality != CARDINALITY_EXACTLY_ONE
            or any(envelope.type == requirement.type for envelope in inbox)
            for requirement in frame.requires
        )

    def admit(self, running, supervisor=None):
        runtime, state = self.runtime, self.state
        result = []
        # A trigger survives until admission. Only a scheduling edge adds a
        # trigger, and later transfers can satisfy its input requirements.
        for name, dispatches in tuple(self.pending.items()):
            if name in running:
                continue
            if supervisor is not None and supervisor.skipped(name):
                del self.pending[name]
                result.append((name, {}))
                continue
            if any(d.active >= d.limit for d in dispatches):
                continue
            frame = runtime._frames[name]
            check = self.readiness[name]
            if not self._trigger_ready(check) or not self._inputs_ready(frame):
                continue
            if runtime.trace.step_count >= runtime._plan.block.max_steps:
                runtime.trace.stop_reason = "max_steps"
                raise PipelineRuntimeError(f"pipeline exceeded max_steps={runtime._plan.block.max_steps}")
            del self.pending[name]
            for dispatch in dispatches:
                dispatch.active += 1
            self.active[name] = dispatches
            inputs = runtime._resolve_inputs(frame, state)
            state.last_inputs[name] = inputs
            state.inboxes[name] = []
            if check.policy == JOIN_POLICY_ALL:
                state.active_edges.difference_update(check.tokens)
            runtime.trace.step_count += 1
            result.append((name, inputs))
        return result

    def complete(self, name, outputs):
        runtime, state = self.runtime, self.state
        for dispatch in self.active.pop(name, ()):
            dispatch.active -= 1
        runtime.trace.current_node = name
        self.last = (name, outputs)
        frame = runtime._frames[name]
        schedule_routes = frame.schedule_outgoing
        for edge in schedule_routes:
            if edge.condition is not None or edge.optional_trigger:
                state.active_edges.discard(edge.pair)
        values = runtime._condition_values(name, outputs, state)
        scheduled, transfers = {}, {}
        for edge in frame.outgoing:
            if edge.condition is not None and not edge.condition.matches(values):
                continue
            trigger, delivered, events = edge_decision(edge, runtime._plan.edge_handlers[edge.runtime], values,
                outputs, frame.provides, runtime._frames[edge.target].require_types)
            runtime.trace.record_edge(edge.source, edge.target)
            if trigger:
                state.active_edges.add(edge.pair)
                scheduled[edge.target] = None
            if delivered:
                transfers.setdefault(edge.target, set()).update(delivered)
            for event in events:
                runtime._record_runtime_event(event, name, frame.definition_id, details={"target": edge.target})
        runtime._publish_outputs(frame, outputs, transfers, state)
        dispatch = _Dispatch(frame.max_concurrency) if len({edge.target for edge in schedule_routes}) > 1 else None
        for target in scheduled:
            dispatches = self.pending.setdefault(target, set())
            if dispatch is not None:
                dispatches.add(dispatch)
        if name in runtime._plan.block.exits:
            runtime.trace.stop_reason = "completed"

    def finish(self):
        runtime = self.runtime
        trace = runtime.trace
        # No work can deliver more data now. A selected call still waiting
        # for inputs must surface its normal input error before publishing.
        for name in self.pending:
            if self._trigger_ready(self.readiness[name]):
                trace.current_node = name
                runtime._resolve_inputs(runtime._frames[name], self.state)
        if not trace.stop_reason:
            trace.stop_reason = "no_ready_nodes"
            exits = runtime._plan.block.exits
            if exits:
                detail = f"no declared end node completed (expected: {', '.join(sorted(exits))})"
                if self.pending:
                    detail += f"; waiting calls: {', '.join(sorted(self.pending))}"
                raise WorkflowEndNotReached(detail)
        return self.last


def run_graph(runtime, state):
    schedule = _Schedule(runtime, state)
    while schedule.pending:
        runtime._signal.throw_if_aborted()
        admitted = schedule.admit(())
        if not admitted:
            break
        for name, inputs in admitted:
            runtime.trace.current_node = name
            schedule.complete(name, runtime._execute_frame(runtime._frames[name], inputs))
    return schedule.finish()


async def _execute_async(runtime, name, inputs, supervisor):
    frame = runtime._frames[name]
    if supervisor is None or not supervisor.contains(name):
        return await runtime._execute_frame_async(frame, inputs)
    parent = runtime._signal
    signal = CancellationSignal()
    task = asyncio.current_task()

    def stop(reason):
        signal.request_stop(reason)
        if task is not asyncio.current_task():
            cancel_once(task)

    async def invoke():
        unsubscribe = parent.subscribe(signal.request_stop)
        try:
            with runtime._with_call_signal(signal):
                return await runtime._execute_frame_async(frame, inputs)
        except BaseException as error:
            # The call's ledger also owns failures raised during nested cleanup.
            failure = signal.record_error(error)
            if parent.aborted:
                parent.record_error(failure, cleanup=True)
            if failure is error:
                raise
            raise failure from error
        finally:
            unsubscribe()

    result = await supervisor.run_call(name, invoke, stop)
    parent.throw_if_aborted()
    return result


async def run_graph_async(runtime, state, *, supervisor=None):
    schedule = _Schedule(runtime, state)
    running = {}
    failure = None
    loop = asyncio.get_running_loop()
    def stop(reason):
        def cancel():
            for task in tuple(running.values()):
                cancel_once(task)
        loop.call_soon_threadsafe(cancel)
    unsubscribe = runtime._signal.subscribe(stop)
    try:
        while schedule.pending or running:
            runtime._signal.throw_if_aborted()
            for name, inputs in schedule.admit(running, supervisor):
                running[name] = asyncio.create_task(_execute_async(runtime, name, inputs, supervisor),
                                                     name=f"vibeflow-node:{name}")
            if not running:
                break
            done, _ = await asyncio.wait(tuple(running.values()), return_when=asyncio.FIRST_COMPLETED)
            for name, task in tuple(running.items()):
                if task not in done:
                    continue
                del running[name]
                runtime.trace.current_node = name
                schedule.complete(name, task.result())
    except BaseException as error:
        failure = runtime._signal.fail(error)
    finally:
        unsubscribe()
        for task in running.values():
            cancel_once(task)
        outcomes = asyncio.gather(*running.values(), return_exceptions=True)
        while not outcomes.done():
            try:
                await asyncio.shield(outcomes)
            except asyncio.CancelledError:
                continue
        for outcome in outcomes.result():
            if isinstance(outcome, BaseException):
                runtime._signal.record_error(outcome)
    if failure is not None:
        raise runtime._signal.error
    return schedule.finish()
