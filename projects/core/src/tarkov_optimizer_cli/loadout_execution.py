"""Solver-independent execution controls for foreground loadout work."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from threading import Event, Lock
from typing import Protocol

MIN_TIMEOUT_SECONDS = 0.1
MAX_TIMEOUT_SECONDS = 100
DEFAULT_TIMEOUT_SECONDS = MAX_TIMEOUT_SECONDS
OPTIMIZE_TIMEOUT_SECONDS = 40


class ExecutionPhase(StrEnum):
    VALIDATE = "validate"
    SNAPSHOT = "snapshot"
    MODEL = "model"
    CANONICALIZE = "canonical_result"
    REVALIDATE = "revalidate"
    DELIVER = "deliver"
    COMPLETE = "complete"

    # Retained for existing domain runners.  Application-kernel code uses the
    # more precise phases above.
    PREPARE = "prepare"
    SOLVE = "solve"
    PACKAGE = "package"


APPLICATION_PHASE_SEQUENCE = (
    ExecutionPhase.VALIDATE,
    ExecutionPhase.SNAPSHOT,
    ExecutionPhase.MODEL,
    ExecutionPhase.SOLVE,
    ExecutionPhase.CANONICALIZE,
    ExecutionPhase.REVALIDATE,
    ExecutionPhase.DELIVER,
    ExecutionPhase.COMPLETE,
)


class CancellationReason(StrEnum):
    CTRL_C = "ctrl_c"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    EXPLICIT = "explicit"


def validate_timeout_seconds(value: object) -> float:
    """Accept fractional seconds for one shared loadout deadline."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (float, int))
        or not MIN_TIMEOUT_SECONDS <= value <= MAX_TIMEOUT_SECONDS
    ):
        raise ValueError("timeout_seconds must be a number from 0.1 through 100")
    return float(value)


@dataclass(frozen=True, slots=True)
class MonotonicDeadline:
    """One absolute deadline captured once and shared by every execution phase."""

    started_at: float
    expires_at: float
    timeout_seconds: float
    _clock: Callable[[], float] = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        timeout = validate_timeout_seconds(self.timeout_seconds)
        if not isfinite(self.started_at) or not isfinite(self.expires_at):
            raise ValueError("deadline timestamps must be finite")
        if self.expires_at != self.started_at + timeout:
            raise ValueError("expires_at must equal started_at plus timeout_seconds")

    @classmethod
    def start(
        cls,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> MonotonicDeadline:
        timeout = validate_timeout_seconds(timeout_seconds)
        started_at = clock()
        if not isinstance(started_at, (int, float)) or not isfinite(float(started_at)):
            raise ValueError("monotonic clock must return a finite number")
        return cls(
            started_at=float(started_at),
            expires_at=float(started_at) + timeout,
            timeout_seconds=timeout,
            _clock=clock,
        )

    def remaining_seconds(self) -> float:
        current = float(self._clock())
        if not isfinite(current):
            raise ValueError("monotonic clock must return a finite number")
        return max(0.0, self.expires_at - current)

    def is_expired(self) -> bool:
        return self.remaining_seconds() == 0.0

    def elapsed_milliseconds(self) -> int:
        current = float(self._clock())
        if not isfinite(current):
            raise ValueError("monotonic clock must return a finite number")
        return max(0, int((current - self.started_at) * 1000))


@dataclass(frozen=True, slots=True)
class CancellationStatus:
    requested: bool
    reason: CancellationReason | None

    def __post_init__(self) -> None:
        if self.requested != (self.reason is not None):
            raise ValueError("cancellation reason must be present exactly when cancellation is requested")


class StopToken:
    """First-writer-wins cooperative stop token safe for worker threads."""

    def __init__(self) -> None:
        self._event = Event()
        self._lock = Lock()
        self._reason: CancellationReason | None = None

    def request_stop(self, reason: CancellationReason) -> bool:
        if not isinstance(reason, CancellationReason):
            raise ValueError("reason must be a CancellationReason")
        with self._lock:
            if self._event.is_set():
                return False
            self._reason = reason
            self._event.set()
            return True

    def is_stop_requested(self) -> bool:
        return self._event.is_set()

    def status(self) -> CancellationStatus:
        with self._lock:
            reason = self._reason
            return CancellationStatus(requested=reason is not None, reason=reason)


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    phase: ExecutionPhase
    completed_units: int
    total_units: int
    message: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.phase, ExecutionPhase):
            raise ValueError("phase must be an ExecutionPhase")
        if isinstance(self.completed_units, bool) or not isinstance(self.completed_units, int):
            raise ValueError("completed_units must be an integer")
        if isinstance(self.total_units, bool) or not isinstance(self.total_units, int):
            raise ValueError("total_units must be an integer")
        if self.total_units < 0 or not 0 <= self.completed_units <= self.total_units:
            raise ValueError("progress units must satisfy 0 <= completed <= total")
        if self.message is not None and not self.message.strip():
            raise ValueError("message must be nonempty when supplied")

    @property
    def percent(self) -> int:
        if self.total_units == 0:
            return 0
        return self.completed_units * 100 // self.total_units


class ProgressSink(Protocol):
    """Presentation-neutral receiver for stable application phase events."""

    def emit(self, progress: ProgressSnapshot) -> None: ...


class NullProgressSink:
    def emit(self, progress: ProgressSnapshot) -> None:
        del progress


@dataclass(frozen=True, slots=True)
class PhaseContext:
    phase: ExecutionPhase
    deadline: MonotonicDeadline
    stop_token: StopToken

    def __post_init__(self) -> None:
        if not isinstance(self.phase, ExecutionPhase):
            raise ValueError("phase must be an ExecutionPhase")


class ExecutionControl:
    """Own the one deadline and stop token for a complete foreground command."""

    def __init__(
        self,
        deadline: MonotonicDeadline,
        stop_token: StopToken | None = None,
        progress_sink: ProgressSink | None = None,
    ) -> None:
        self._deadline = deadline
        self._stop_token = stop_token if stop_token is not None else StopToken()
        self._progress_sink = progress_sink if progress_sink is not None else NullProgressSink()

    @classmethod
    def start(
        cls,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        progress_sink: ProgressSink | None = None,
    ) -> ExecutionControl:
        return cls(MonotonicDeadline.start(timeout_seconds, clock=clock), progress_sink=progress_sink)

    @property
    def deadline(self) -> MonotonicDeadline:
        return self._deadline

    @property
    def stop_token(self) -> StopToken:
        return self._stop_token

    @property
    def progress_sink(self) -> ProgressSink:
        return self._progress_sink

    def phase(self, phase: ExecutionPhase) -> PhaseContext:
        if not isinstance(phase, ExecutionPhase):
            raise ValueError("phase must be an ExecutionPhase")
        return PhaseContext(phase=phase, deadline=self._deadline, stop_token=self._stop_token)

    def poll(self) -> CancellationStatus:
        if self._deadline.is_expired():
            self._stop_token.request_stop(CancellationReason.DEADLINE_EXCEEDED)
        return self._stop_token.status()

    def report(
        self,
        phase: ExecutionPhase,
        completed_units: int,
        total_units: int,
        *,
        message: str | None = None,
    ) -> ProgressSnapshot:
        progress = ProgressSnapshot(phase, completed_units, total_units, message)
        self._progress_sink.emit(progress)
        return progress

    def cancel_from_keyboard_interrupt(self) -> CancellationStatus:
        """Map a caught foreground KeyboardInterrupt to stable cancellation state."""
        self._stop_token.request_stop(CancellationReason.CTRL_C)
        return self._stop_token.status()


@dataclass(frozen=True, slots=True)
class PartialCandidate[T]:
    key: str
    value: T
    completed: bool
    independently_validated: bool

    def __post_init__(self) -> None:
        if not self.key.strip() or self.key != self.key.strip():
            raise ValueError("partial candidate key must be a trimmed nonempty string")


@dataclass(frozen=True, slots=True)
class PartialSnapshot[T]:
    values: tuple[T, ...]


class ValidatedPartialAccumulator[T]:
    """Accumulate only complete points that passed independent validation."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._values: dict[str, T] = {}

    def accept(self, candidate: PartialCandidate[T]) -> None:
        if not candidate.completed:
            raise ValueError("partial candidate must be completed")
        if not candidate.independently_validated:
            raise ValueError("partial candidate must be independently validated")
        with self._lock:
            if candidate.key in self._values:
                raise ValueError("duplicate partial candidate key")
            self._values[candidate.key] = candidate.value

    def snapshot(self) -> PartialSnapshot[T]:
        with self._lock:
            return PartialSnapshot(values=tuple(self._values[key] for key in sorted(self._values)))
