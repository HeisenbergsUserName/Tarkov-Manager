from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError

import pytest

from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    CancellationStatus,
    ExecutionControl,
    ExecutionPhase,
    MonotonicDeadline,
    PartialCandidate,
    PhaseContext,
    ProgressSnapshot,
    StopToken,
    ValidatedPartialAccumulator,
    validate_timeout_seconds,
)


class FakeClock:
    def __init__(self, value: float = 100.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


@pytest.mark.parametrize("value", [0.1, 0.5, 1, 10.0, 99.9, 100])
def test_timeout_accepts_inclusive_seconds_contract(value: float) -> None:
    assert validate_timeout_seconds(value) == value


@pytest.mark.parametrize("value", [True, False, 0, 0.099, 100.1, 120, float("nan"), float("inf"), "10", None])
def test_timeout_rejects_non_numeric_and_out_of_range_values(value: object) -> None:
    with pytest.raises(ValueError, match=r"0\.1 through 100"):
        validate_timeout_seconds(value)


def test_all_phases_share_one_absolute_deadline_without_renewal() -> None:
    clock = FakeClock()
    control = ExecutionControl.start(100, clock=clock)

    prepare = control.phase(ExecutionPhase.PREPARE)
    clock.value = 150.0
    solve = control.phase(ExecutionPhase.SOLVE)
    clock.value = 199.0
    package = control.phase(ExecutionPhase.PACKAGE)

    assert prepare.deadline is solve.deadline is package.deadline is control.deadline
    assert prepare.stop_token is solve.stop_token is package.stop_token is control.stop_token
    assert control.deadline.started_at == 100.0
    assert control.deadline.expires_at == 200.0
    assert control.deadline.remaining_seconds() == 1.0


def test_deadline_expiry_requests_stop_and_never_extends_expiry() -> None:
    clock = FakeClock()
    control = ExecutionControl.start(10, clock=clock)
    expires_at = control.deadline.expires_at
    clock.value = expires_at

    status = control.poll()

    assert status.requested
    assert status.reason is CancellationReason.DEADLINE_EXCEEDED
    assert control.deadline.remaining_seconds() == 0.0
    assert control.deadline.expires_at == expires_at


def test_deadline_defensive_invariants_fail_closed() -> None:
    with pytest.raises(ValueError, match="timestamps"):
        MonotonicDeadline(float("inf"), float("inf"), 10, FakeClock())
    with pytest.raises(ValueError, match="expires_at"):
        MonotonicDeadline(100.0, 111.0, 10, FakeClock())
    deadline = MonotonicDeadline.start(clock=lambda: 100.0)
    object.__setattr__(deadline, "_clock", lambda: float("inf"))
    with pytest.raises(ValueError, match="finite"):
        deadline.remaining_seconds()


def test_ctrl_c_mapping_is_stable_and_first_cancellation_reason_wins() -> None:
    control = ExecutionControl.start()
    first = control.cancel_from_keyboard_interrupt()
    second_write = control.stop_token.request_stop(CancellationReason.EXPLICIT)

    assert first.requested
    assert first.reason is CancellationReason.CTRL_C
    assert not second_write
    assert control.poll().reason is CancellationReason.CTRL_C


def test_stop_token_is_thread_safe_and_only_one_request_wins() -> None:
    token = StopToken()
    reasons = tuple(CancellationReason)
    with ThreadPoolExecutor(max_workers=len(reasons)) as executor:
        outcomes = tuple(executor.map(token.request_stop, reasons))

    assert sum(outcomes) == 1
    assert token.is_stop_requested()
    assert token.status().reason in reasons


def test_cancellation_status_and_stop_reason_fail_closed() -> None:
    token = StopToken()
    assert token.status() == CancellationStatus(requested=False, reason=None)
    with pytest.raises(ValueError, match="present exactly"):
        CancellationStatus(requested=True, reason=None)
    with pytest.raises(ValueError, match="CancellationReason"):
        token.request_stop("ctrl_c")  # type: ignore[arg-type]


def test_progress_and_phase_context_are_frozen_snapshots() -> None:
    progress = ProgressSnapshot(ExecutionPhase.SOLVE, completed_units=2, total_units=3, message="solving")
    phase = ExecutionControl.start().phase(ExecutionPhase.SOLVE)

    assert progress.percent == 66
    with pytest.raises(FrozenInstanceError):
        progress.completed_units = 3  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        phase.phase = ExecutionPhase.PACKAGE  # type: ignore[misc]


def test_progress_and_phase_context_validate_phase_and_empty_progress() -> None:
    control = ExecutionControl.start()
    with pytest.raises(ValueError, match="ExecutionPhase"):
        ProgressSnapshot("solve", 0, 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="nonempty"):
        ProgressSnapshot(ExecutionPhase.SOLVE, 0, 1, message=" ")
    assert ProgressSnapshot(ExecutionPhase.PREPARE, 0, 0).percent == 0
    with pytest.raises(ValueError, match="ExecutionPhase"):
        PhaseContext("solve", control.deadline, control.stop_token)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="ExecutionPhase"):
        control.phase("solve")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("completed", "total"),
    [(True, 1), (0, True), (-1, 1), (2, 1), (0, -1)],
)
def test_progress_rejects_invalid_counts(completed: object, total: object) -> None:
    with pytest.raises(ValueError):
        ProgressSnapshot(ExecutionPhase.PREPARE, completed, total)  # type: ignore[arg-type]


def test_partial_accumulator_accepts_only_completed_independently_validated_values() -> None:
    accumulator: ValidatedPartialAccumulator[str] = ValidatedPartialAccumulator()
    with pytest.raises(ValueError, match="completed"):
        accumulator.accept(PartialCandidate("unfinished", "x", completed=False, independently_validated=True))
    with pytest.raises(ValueError, match="independently validated"):
        accumulator.accept(PartialCandidate("unvalidated", "y", completed=True, independently_validated=False))

    accumulator.accept(PartialCandidate("point-1", "validated", completed=True, independently_validated=True))

    assert accumulator.snapshot().values == ("validated",)
    with pytest.raises(ValueError, match="duplicate"):
        accumulator.accept(PartialCandidate("point-1", "replacement", completed=True, independently_validated=True))


def test_partial_accumulator_is_thread_safe_and_snapshot_is_frozen() -> None:
    accumulator: ValidatedPartialAccumulator[int] = ValidatedPartialAccumulator()
    candidates = tuple(
        PartialCandidate(f"{index:02d}", index, completed=True, independently_validated=True) for index in range(20)
    )
    with ThreadPoolExecutor(max_workers=4) as executor:
        tuple(executor.map(accumulator.accept, candidates))

    snapshot = accumulator.snapshot()
    assert set(snapshot.values) == set(range(20))
    with pytest.raises(FrozenInstanceError):
        snapshot.values = ()  # type: ignore[misc]


def test_partial_snapshot_is_sorted_by_stable_key_and_rejects_invalid_keys() -> None:
    accumulator: ValidatedPartialAccumulator[str] = ValidatedPartialAccumulator()
    accumulator.accept(PartialCandidate("b", "second", True, True))
    accumulator.accept(PartialCandidate("a", "first", True, True))

    assert accumulator.snapshot().values == ("first", "second")
    with pytest.raises(ValueError, match="trimmed"):
        PartialCandidate(" bad", "x", True, True)


def test_monotonic_deadline_rejects_non_finite_clock() -> None:
    with pytest.raises(ValueError, match="finite"):
        MonotonicDeadline.start(clock=lambda: float("nan"))
