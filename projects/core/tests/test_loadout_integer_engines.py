"""Integer backend, cooperative stop and optional native engine contracts."""

from __future__ import annotations

import time
from concurrent.futures import wait
from threading import Event
from typing import Any, cast

import pytest
from ortools.sat.python import cp_model as cp

from tarkov_optimizer_cli import loadout_cp_search as search
from tarkov_optimizer_cli import loadout_mip as mip
from tarkov_optimizer_cli.loadout_execution import CancellationReason, MonotonicDeadline, StopToken


def _program() -> cp.CpModel:
    model = cp.CpModel()
    x = model.new_bool_var("x")
    y = model.new_bool_var("y")
    z = model.new_int_var(0, 3, "z")
    model.add(x + y == 1)
    model.add(z >= x + 2 * y)
    model.add(z <= 2)
    model.minimize(600 * z - 300 * x)
    return model


def test_auxiliaries_use_same_integer_matrix_and_never_certify() -> None:
    model = _program()
    rows = mip._linearize(model)
    assert not rows.accepts([0, 0, 0])
    assert not rows.accepts([1, 0, 4])
    assert not rows.accepts([1, 0])
    assert rows.accepts([0, 1, 2])
    assert rows.objective == {0: -1, 2: 2}
    diag: set[str] = set()
    hint = mip.warm_start(model, 10, lambda: False, diag)
    assert hint == [1, 0, 1]
    assert "scip_verified_hint" in diag
    assert mip.warm_start(model, 0, lambda: False, set()) is None
    assert mip._scip(rows, time.monotonic() + 5, lambda: True) == []


def test_zero_gap_does_not_turn_an_infeasible_model_into_a_hint() -> None:
    model = _program()
    model.add(False)
    rows = mip._linearize(model)
    assert not rows.accepts([1, 0, 1])
    diag: set[str] = set()
    assert mip.warm_start(model, 4, lambda: False, diag) is None
    assert "scip_no_hint" in diag


def test_unsupported_constraints_never_get_dropped_in_translation() -> None:
    model = _program()
    x, y = [model.get_int_var_from_proto_index(i) for i in range(2)]
    model.add(x == 0).only_enforce_if(y)
    with pytest.raises(ValueError, match="conditional"):
        mip._linearize(model)
    model = cp.CpModel()
    x, y = model.new_bool_var("a"), model.new_bool_var("b")
    model.add_bool_xor(x, y)
    with pytest.raises(ValueError, match="unsupported"):
        mip._linearize(model)


def test_scip_failures_are_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*args: object) -> None:
        raise RuntimeError("unavailable")

    d: set[str] = set()
    monkeypatch.setattr(mip, "_scip", denied)
    assert mip.warm_start(_program(), 3, lambda: False, d) is None
    assert d == {"scip_unavailable"}
    monkeypatch.setattr(mip, "_scip", lambda *args: [0, 0, 0])
    assert mip.warm_start(_program(), 3, lambda: False, d) is None
    assert "scip_invalid_hint" in d


@pytest.mark.parametrize("keyboard", [False, True])
def test_interrupt_native_search_before_first_solution(monkeypatch: pytest.MonkeyPatch, keyboard: bool) -> None:
    stopped = Event()
    stop = StopToken()

    class Slow:
        def solve(self, model: cp.CpModel) -> Any:
            assert stopped.wait(2)
            return cp.UNKNOWN

        def stop_search(self) -> None:
            stopped.set()

    solver = cast(cp.CpSolver, Slow())
    if keyboard:
        original = wait

        def interrupt(*args: Any, **kwargs: Any) -> Any:
            monkeypatch.setattr(search, "wait", original)
            raise KeyboardInterrupt

        monkeypatch.setattr(search, "wait", interrupt)
        with pytest.raises(KeyboardInterrupt):
            search._run(solver, _program(), stop)
    else:
        stop.request_stop(CancellationReason.EXPLICIT)
        assert search._run(solver, _program(), stop) == cp.UNKNOWN
    assert stopped.is_set()


def test_expired_before_start_and_stopped_before_proof(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    def fixture() -> Any:
        m = _program()
        return SimpleNamespace(
            model=m,
            edges=list(range(256)),
            order=[],
            rules=SimpleNamespace(minimize_cost=True),
            stages=[m.get_int_var_from_proto_index(2)],
        )

    diag: set[str] = set()
    expired = MonotonicDeadline(0.0, 10.0, 10, lambda: 12.0)
    assert search.optimize(fixture(), expired, StopToken(), diag).values is None
    assert "deadline_exceeded" in diag
    stop = StopToken()

    def cancel(*args: object) -> None:
        stop.request_stop(CancellationReason.EXPLICIT)

    monkeypatch.setattr(search, "warm_start", cancel)
    result = search.optimize(fixture(), MonotonicDeadline.start(10), stop, set())
    assert not result.optimal and result.values is None
