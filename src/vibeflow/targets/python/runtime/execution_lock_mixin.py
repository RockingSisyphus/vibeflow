"""Runtime integration for execution leases and ambient-state scopes."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, AsyncIterator, Iterator

from vibeflow.core.constants import FlowKind
from vibeflow.targets.python.runtime.errors import PipelineRuntimeError, finish_actions
from vibeflow.targets.python.runtime.execution_locks import (
    CURRENT_EXECUTION_LEASE,
    PROCESS_EXECUTION_LOCK_COORDINATOR,
    ExecutionLease,
    ExecutionLockAcquisition,
    ExecutionLockToken,
)

if TYPE_CHECKING:
    from vibeflow.targets.python.runtime.planning import NodeFrame


_CURRENT_EXECUTION_LOCK_STACK: ContextVar[tuple[tuple[str, str], ...]] = ContextVar(
    "vibeflow_python_execution_lock_stack",
    default=(),
)


@dataclass(frozen=True)
class _HeldExecutionLock:
    token: ExecutionLockToken
    context_token: object
    scope: str


class RuntimeExecutionLockMixin:
    def _reset_execution_lock_state(self) -> None:
        self._lease: ExecutionLease | None = None
        self._lease_context_token = None
        self._run_lock_tokens: list[_HeldExecutionLock] = []
        self._global_state_started = False
        self._global_state_nodes: list[str] = []

    @contextmanager
    def _start_execution_lease(self):
        self._lease = CURRENT_EXECUTION_LEASE.get() or ExecutionLease.create()
        self._lease_context_token = CURRENT_EXECUTION_LEASE.set(self._lease)
        try:
            yield self._plan.block.execution_lock
        except BaseException as error:
            finish_actions((self._release_run_execution_locks, self._reset_lease_context), primary=error)
            raise

    def _begin_execution_lease(self) -> None:
        with self._start_execution_lease() as lock:
            if lock is not None:
                held = self._acquire_execution_lock(lock.key, mode="exclusive", scope=lock.scope)
                self._run_lock_tokens.append(held)

    async def _begin_execution_lease_async(self) -> None:
        with self._start_execution_lease() as lock:
            if lock is not None:
                held = await self._acquire_execution_lock_async(lock.key, mode="exclusive", scope=lock.scope)
                self._run_lock_tokens.append(held)

    def _end_execution_lease(self) -> None:
        try:
            self._release_run_execution_locks()
        finally:
            self._reset_lease_context()
            self._lease = None

    def _reset_lease_context(self) -> None:
        token = self._lease_context_token
        self._lease_context_token = None
        if token is not None:
            CURRENT_EXECUTION_LEASE.reset(token)

    def _release_run_execution_locks(self) -> None:
        pending = list(reversed(self._run_lock_tokens))
        self._run_lock_tokens = []
        first_error: BaseException | None = None
        for held in pending:
            try:
                self._release_execution_lock(held)
            except BaseException as exc:
                # One trace or release failure must never strand the other
                # execution domains held by this root lease.
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    def _prepare_lock_acquisition(self, key, *, mode, scope, node_name, definition_id):
        lease = self._lease
        if lease is None:  # pragma: no cover - guarded by run lifecycle
            raise RuntimeError("execution lock acquired without a run lease")
        details = {
            "run_id": lease.run_id,
            "lease_id": lease.lease_id,
            "key": key,
            "domain": key,
            "scope": scope,
            "mode": mode,
            "wait_ms": 0.0,
        }
        self._record_runtime_event(
            "lock_wait",
            node_name,
            definition_id,
            details=details,
        )
        lock_stack = _CURRENT_EXECUTION_LOCK_STACK.get()
        active_user_keys = tuple(
            held_key
            for held_key, _held_scope in lock_stack
            if not held_key.startswith("vibeflow.")
        )
        if (
            not key.startswith("vibeflow.")
            and any(held_key != key for held_key in active_user_keys)
        ):
            raise PipelineRuntimeError(
                f"cannot acquire execution lock '{key}' while user lock "
                f"'{active_user_keys[-1]}' is held"
            )
        request = {"key": key, "mode": mode, "lease": lease,
            "allow_reentrant": any(held_key == key for held_key, _ in lock_stack)}
        return request, details, lock_stack

    def _acquire_execution_lock(
        self, key: str, *, mode: str, scope: str,
        node_name: str = "pipeline", definition_id: str = "pipeline",
    ) -> _HeldExecutionLock:
        request, details, lock_stack = self._prepare_lock_acquisition(
            key, mode=mode, scope=scope, node_name=node_name, definition_id=definition_id)
        acquisition = PROCESS_EXECUTION_LOCK_COORDINATOR.acquire(**request)
        return self._complete_lock_acquisition(acquisition, details, lock_stack, node_name, definition_id)

    async def _acquire_execution_lock_async(
        self, key: str, *, mode: str, scope: str,
        node_name: str = "pipeline", definition_id: str = "pipeline",
    ) -> _HeldExecutionLock:
        from vibeflow.targets.python.runtime.lifecycle import NodeCancelled

        request, details, lock_stack = self._prepare_lock_acquisition(
            key, mode=mode, scope=scope, node_name=node_name, definition_id=definition_id)
        self._signal.throw_if_aborted()
        loop, task = asyncio.get_running_loop(), asyncio.current_task()
        unsubscribe = self._signal.subscribe(lambda reason: loop.call_soon_threadsafe(task.cancel))
        try:
            acquisition = await PROCESS_EXECUTION_LOCK_COORDINATOR.acquire_async(**request)
        except asyncio.CancelledError:
            if self._signal.aborted:
                raise NodeCancelled("VF_ABORTED: cancelled while waiting for execution lock")
            raise
        finally:
            unsubscribe()
        return self._complete_lock_acquisition(acquisition, details, lock_stack, node_name, definition_id)

    def _complete_lock_acquisition(
        self, acquisition: ExecutionLockAcquisition, details, lock_stack, node_name, definition_id,
    ) -> _HeldExecutionLock:
        acquired_details = dict(details)
        acquired_details["wait_ms"] = acquisition.waited_ms
        acquired_details["reentrant"] = acquisition.token.reentrant
        try:
            self._record_runtime_event(
                "lock_acquired",
                node_name,
                definition_id,
                details=acquired_details,
            )
        except BaseException:
            # The coordinator already granted the lock. If trace persistence
            # fails before the handle is returned to a caller, release it here
            # because no outer finally block can know about the token yet.
            PROCESS_EXECUTION_LOCK_COORDINATOR.release(acquisition.token)
            raise
        scope = details["scope"]
        context_token = _CURRENT_EXECUTION_LOCK_STACK.set((*lock_stack, (acquisition.token.key, scope)))
        return _HeldExecutionLock(acquisition.token, context_token, scope)

    def _release_execution_lock(
        self,
        held: _HeldExecutionLock,
        *,
        node_name: str = "pipeline",
        definition_id: str = "pipeline",
    ) -> None:
        token = held.token
        try:
            PROCESS_EXECUTION_LOCK_COORDINATOR.release(token)
        finally:
            _CURRENT_EXECUTION_LOCK_STACK.reset(held.context_token)
        lease = self._lease
        self._record_runtime_event(
            "lock_released",
            node_name,
            definition_id,
            details={
                "run_id": lease.run_id if lease is not None else "",
                "lease_id": token.lease_id,
                "key": token.key,
                "domain": token.key,
                "scope": held.scope,
                "mode": token.mode,
                "reentrant": token.reentrant,
            },
        )

    @contextmanager
    def _frame_execution_scope(self, frame: NodeFrame) -> Iterator[None]:
        lock = None if frame.is_planned else frame.execution_lock
        held = self._acquire_execution_lock(lock.key, mode="exclusive", scope=lock.scope,
            node_name=frame.id, definition_id=frame.definition_id) if lock is not None else None
        with self._locked_frame_scope(frame, held):
            yield

    @asynccontextmanager
    async def _frame_execution_scope_async(self, frame: NodeFrame) -> AsyncIterator[None]:
        lock = None if frame.is_planned else frame.execution_lock
        held = await self._acquire_execution_lock_async(lock.key, mode="exclusive", scope=lock.scope,
            node_name=frame.id, definition_id=frame.definition_id) if lock is not None else None
        with self._locked_frame_scope(frame, held):
            yield

    @contextmanager
    def _locked_frame_scope(self, frame: NodeFrame, held_lock: _HeldExecutionLock | None) -> Iterator[None]:
        node_name = frame.id
        definition_id = frame.definition_id
        is_global_state = not frame.is_planned and frame.flow_kind is FlowKind.GLOBAL_STATE
        global_state_entered = False
        primary_error: BaseException | None = None
        try:
            # A ready invocation may have waited for another execution domain.
            self._signal.throw_if_aborted()
            if is_global_state:
                self._record_runtime_event(
                    "global_state_enter",
                    node_name,
                    definition_id,
                    details=self._lease_details(),
                )
                self._global_state_started = True
                self._global_state_nodes.append(node_name)
                if self._lease is not None:
                    qualified = ".".join(
                        self._trace_event_path((node_name,))
                    )
                    self._lease.global_state_nodes.append(
                        qualified or node_name
                    )
                global_state_entered = True
            yield
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            cleanup_error: BaseException | None = None
            if global_state_entered:
                try:
                    details = self._lease_details()
                    details["failed"] = primary_error is not None
                    self._record_runtime_event(
                        "global_state_exit",
                        node_name,
                        definition_id,
                        details=details,
                    )
                except BaseException as exc:
                    cleanup_error = exc
            try:
                if held_lock is not None:
                    self._release_execution_lock(
                        held_lock,
                        node_name=node_name,
                        definition_id=definition_id,
                    )
            except BaseException as exc:
                if cleanup_error is None:
                    cleanup_error = exc
            if primary_error is None and cleanup_error is not None:
                raise cleanup_error

    def _lease_details(self) -> dict[str, object]:
        lease = self._lease
        lock_stack = _CURRENT_EXECUTION_LOCK_STACK.get()
        effective_key, effective_scope = (
            lock_stack[-1] if lock_stack else (None, None)
        )
        return {
            "run_id": lease.run_id if lease is not None else "",
            "lease_id": lease.lease_id if lease is not None else "",
            "key": effective_key,
            "domain": effective_key,
            "scope": effective_scope,
        }

__all__ = ["RuntimeExecutionLockMixin"]
