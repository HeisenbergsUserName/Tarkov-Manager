"""Execution ports. Hosts select the backend and own request validation and persistence."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class WorkerFailure(RuntimeError):
    """Execution failed before the host could publish a complete response."""


class ExecutionBackend[Request, Ack, Result](Protocol):
    """Run one validated request and send each output event to the host in order."""

    def run(self, request: Request, emit: Callable[[bytes], Ack], /) -> Result: ...


@dataclass(frozen=True, slots=True)
class Command:
    cwd: Path
    argv: tuple[str, ...]
    output_limit: int


@dataclass(frozen=True, slots=True)
class CommandResult:
    exit_code: int
    output: bytes


class CommandBackend(ExecutionBackend[Command, None, CommandResult], Protocol):
    """One instance per job. Cancellation may race startup or completion."""

    def cancel(self) -> None: ...


class StreamingBackend(ExecutionBackend[bytes, Awaitable[None], Awaitable[None]], Protocol):
    """An application-scoped service with a single computation slot."""

    @property
    def ready(self) -> bool: ...

    def lifecycle(self, app: object) -> AsyncIterator[None]: ...
