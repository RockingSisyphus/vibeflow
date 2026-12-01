"""Runtime interface for a FlowKind that operates on its bound link."""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Generator, Mapping
from dataclasses import dataclass
from typing import NoReturn, Protocol, TYPE_CHECKING, TypeAlias

from vibeflow.targets.python.runtime.errors import PipelineRuntimeError

if TYPE_CHECKING:
    from vibeflow.core.contracts import RunResult
    from vibeflow.targets.python.runtime.lifecycle import CancellationSignal


class LinkedChildSupervisor(Protocol):
    """Optional async execution policy for direct calls in a linked graph."""

    def contains(self, name: str) -> bool: ...
    def skipped(self, name: str) -> bool: ...

    async def run_child(self, invoke: Callable[[], Awaitable[RunResult]], parent: CancellationSignal) -> RunResult: ...

    async def run_call(self, name: str, invoke: Callable[[], Awaitable[Mapping[str, object]]],
                       stop: Callable[[str], None]) -> Mapping[str, object]: ...


@dataclass(frozen=True)
class _ChildRequest:
    inputs: Mapping[str, object]
    segment: str | None
    supervisor: LinkedChildSupervisor | None


@dataclass(frozen=True)
class CompositeContext:
    binding: Mapping[str, object]
    options: Mapping[str, object]
    inputs: Mapping[str, object]
    child_input_keys: tuple[str, ...]
    trace: Callable[..., None]

    @staticmethod
    def run_child(
        inputs: Mapping[str, object], segment: str | None = None, *,
        supervisor: LinkedChildSupervisor | None = None,
    ) -> Generator[_ChildRequest, dict[str, object], dict[str, object]]:
        """Delegate with yield from to receive the linked child's public outputs."""
        if segment is not None and (not isinstance(segment, str) or not segment):
            raise PipelineRuntimeError("linked child trace segment must be a non-empty string")
        return (yield _ChildRequest(inputs, segment, supervisor))

    @staticmethod
    def fail(message: str) -> NoReturn:
        raise PipelineRuntimeError(message)


CompositeRuntime: TypeAlias = Callable[
    [CompositeContext], Generator[_ChildRequest, dict[str, object], Mapping[str, object]]
]
