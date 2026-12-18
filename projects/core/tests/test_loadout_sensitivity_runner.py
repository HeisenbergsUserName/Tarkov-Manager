from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal

import pytest

from tarkov_optimizer_cli.loadout_execution import CancellationReason, ExecutionControl
from tarkov_optimizer_cli.loadout_sensitivity_runner import (
    BoundaryRole,
    PointSolveResult,
    PointSolveStatus,
    SensitivityAxis,
    SensitivityPointRequest,
    run_budget_sensitivity,
    run_weight_sensitivity,
)


class FakeClock:
    def __init__(self, value: float = 100.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


def _optimal(
    request: SensitivityPointRequest,
    *,
    solution_id: str = "same-tree",
    ergonomics_milli: int = 60_000,
    procurement_proof_complete: bool = True,
    candidate_set_complete: bool = True,
) -> PointSolveResult:
    return PointSolveResult(
        status=PointSolveStatus.OPTIMAL,
        solution_id=solution_id,
        ergonomics_milli=ergonomics_milli,
        recoil_percentage_milli=-20_000,
        cost_rub=0,
        score_milli=ergonomics_milli + 1_000,
        procurement_proof_complete=procurement_proof_complete,
        candidate_set_complete=candidate_set_complete,
        independently_validated=True,
    )


def test_budget_rows_are_preserved_while_solution_payloads_are_deduplicated() -> None:
    control = ExecutionControl.start()
    requests: list[SensitivityPointRequest] = []

    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        requests.append(request)
        return _optimal(request)

    report = run_budget_sensitivity(solve, control=control)

    assert [row.budget_max_rub for row in report.points] == [
        150_000,
        200_000,
        250_000,
        300_000,
        350_000,
        400_000,
        450_000,
    ]
    assert [row.solution_id for row in report.points] == ["same-tree"] * 7
    assert len(report.solutions) == 1
    assert report.solutions[0].solution_id == "same-tree"
    assert all(row.proven for row in report.points)
    assert all(request.axis is SensitivityAxis.BUDGET for request in requests)
    assert all(request.deadline is control.deadline for request in requests)
    assert all(request.stop_token is control.stop_token for request in requests)


def test_duplicate_integer_budget_values_remain_distinct_axis_rows() -> None:
    report = run_budget_sensitivity(
        _optimal,
        control=ExecutionControl.start(),
        budget_max_rub=1,
        boundary_count=20,
    )

    assert len(report.points) == 21
    assert [row.budget_max_rub for row in report.points].count(0) > 1
    assert [row.ordinal for row in report.points] == list(range(21))
    assert len(report.solutions) == 1


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (
            PointSolveResult(
                PointSolveStatus.FEASIBLE,
                "candidate",
                60_000,
                -20_000,
                100_000,
                61_000,
                True,
                True,
                True,
            ),
            "solver_not_optimal",
        ),
        (
            PointSolveResult(
                PointSolveStatus.UNKNOWN,
                None,
                None,
                None,
                None,
                None,
                True,
                True,
                False,
            ),
            "solver_unknown",
        ),
        (
            PointSolveResult(
                PointSolveStatus.OPTIMAL,
                "candidate",
                60_000,
                -20_000,
                100_000,
                61_000,
                False,
                True,
                True,
            ),
            "procurement_proof_incomplete",
        ),
        (
            PointSolveResult(
                PointSolveStatus.OPTIMAL,
                "candidate",
                60_000,
                -20_000,
                100_000,
                61_000,
                True,
                False,
                True,
            ),
            "candidate_frontier_truncated",
        ),
    ],
)
def test_unproven_solver_or_procurement_outcomes_never_claim_proof(
    result: PointSolveResult,
    reason: str,
) -> None:
    report = run_budget_sensitivity(
        lambda _request: result,
        control=ExecutionControl.start(),
        boundary_count=1,
    )

    assert all(not row.proven for row in report.points)
    assert reason in report.incomplete_reasons
    assert report.partial


def test_budget_cancellation_keeps_every_row_and_does_not_start_later_solves() -> None:
    control = ExecutionControl.start()
    call_count = 0

    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        nonlocal call_count
        call_count += 1
        control.stop_token.request_stop(CancellationReason.EXPLICIT)
        return _optimal(request)

    report = run_budget_sensitivity(solve, control=control, boundary_count=2)

    assert call_count == 1
    assert len(report.points) == 3
    assert report.points[0].status is PointSolveStatus.OPTIMAL
    assert [row.status for row in report.points[1:]] == [
        PointSolveStatus.CANCELLED,
        PointSolveStatus.CANCELLED,
    ]
    assert report.partial
    assert "cancelled" in report.incomplete_reasons


def test_weight_axis_proves_201_grid_with_adaptive_earliest_five_point_drops() -> None:
    seen_requests: list[SensitivityPointRequest] = []

    # The two crossings lie between slider values -4.2/-4.1 and 1.8/1.9.
    alternatives = ((60000, -20000), (55000, -22731), (50000, -24057))

    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        seen_requests.append(request)
        assert request.recoil_weight is not None
        weight = int((request.recoil_weight * 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        value, ergo, recoil = max((e * 1000 - r * weight, e, r) for e, r in alternatives)
        return replace(
            _optimal(request, solution_id=f"tree-{ergo}", ergonomics_milli=ergo),
            recoil_percentage_milli=recoil,
            score_milli=value,
            best_bound_milli=value,
            cost_rub=None,
            procurement_proof_complete=False,
            performance_only=True,
        )

    report = run_weight_sensitivity(
        solve,
        control=ExecutionControl.start(),
        current_slider=Decimal("0.04"),
    )

    assert report.grid_point_count == 201
    assert report.evaluated_point_count == len(seen_requests)
    assert len(report.evaluated_points) == 201
    for row in report.evaluated_points:
        w = int((row.recoil_weight * 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        assert row.score_milli == max(e * 1000 - r * w for e, r in alternatives)
        assert row.proven and row.independently_validated
        assert row.cost_rub is None
    assert report.evaluated_point_count < 30
    assert report.search_method == "affine_interval_bisection_v1"
    boundary_indexes = [boundary.point.slider_index for boundary in report.boundaries]
    assert boundary_indexes == [0, 59, 100, 119, 200]
    roles = {boundary.point.slider_index: boundary.roles for boundary in report.boundaries}
    assert BoundaryRole.RANGE_START in roles[0]
    assert BoundaryRole.ERGONOMICS_DROP in roles[59]
    assert BoundaryRole.CURRENT in roles[100]
    assert BoundaryRole.ERGONOMICS_DROP in roles[119]
    assert BoundaryRole.RANGE_END in roles[200]
    assert report.boundaries_proven
    assert not report.partial
    assert len(report.solutions) == 3
    assert all(request.axis is SensitivityAxis.RECOIL_WEIGHT for request in seen_requests)
    by_index = {request.slider_index: request for request in seen_requests}
    assert by_index[0].slider == Decimal("-10")
    assert by_index[200].slider == Decimal("10")
    assert by_index[100].recoil_weight == Decimal(3)


def test_unknown_weight_gap_produces_not_proven_continuity_anchors() -> None:
    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        assert request.slider_index is not None
        if request.slider_index == 50:
            return PointSolveResult.unknown()
        ergonomics = 60_000 if request.slider_index < 50 else 50_000
        return _optimal(request, solution_id=f"tree-{request.slider_index}", ergonomics_milli=ergonomics)

    report = run_weight_sensitivity(solve, control=ExecutionControl.start(), current_slider=0)

    boundaries = {boundary.point.slider_index: boundary for boundary in report.boundaries}
    assert BoundaryRole.CONTINUITY_ANCHOR in boundaries[0].roles
    assert BoundaryRole.CONTINUITY_ANCHOR in boundaries[100].roles
    assert not boundaries[100].proves_ergonomics_boundary
    assert not boundaries[0].proves_ergonomics_boundary
    assert not report.boundaries_proven
    assert report.partial
    assert "solver_unknown" in report.incomplete_reasons


def test_weight_cancellation_reports_actual_solve_count_and_shared_control() -> None:
    control = ExecutionControl.start()
    requests: list[SensitivityPointRequest] = []

    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        requests.append(request)
        if len(requests) == 3:
            request.stop_token.request_stop(CancellationReason.EXPLICIT)
        return _optimal(request, solution_id=f"tree-{len(requests)}")

    report = run_weight_sensitivity(solve, control=control, current_slider=0)

    assert report.grid_point_count == 201
    assert report.evaluated_point_count == 3
    assert len(requests) == 3
    assert all(request.deadline is control.deadline for request in requests)
    assert all(request.stop_token is control.stop_token for request in requests)
    assert report.partial
    assert not report.boundaries_proven
    assert "cancelled" in report.incomplete_reasons
    assert not any(boundary.proves_ergonomics_boundary for boundary in report.boundaries)


def test_weight_monotonicity_violation_stops_analysis_and_is_not_proven() -> None:
    calls = 0

    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        nonlocal calls
        calls += 1
        ergonomics = 60_000 if calls == 1 else 61_000
        return _optimal(request, solution_id=f"tree-{calls}", ergonomics_milli=ergonomics)

    report = run_weight_sensitivity(solve, control=ExecutionControl.start(), current_slider=0)

    assert calls == 3
    assert report.evaluated_point_count == 3
    assert report.partial
    assert not report.boundaries_proven
    assert "ergonomics_monotonicity_violation" in report.incomplete_reasons


def test_deadline_is_polled_between_points_without_creating_a_new_control() -> None:
    clock = FakeClock()
    control = ExecutionControl.start(10, clock=clock)
    requests: list[SensitivityPointRequest] = []

    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        requests.append(request)
        clock.value = 110.0
        return _optimal(request)

    report = run_budget_sensitivity(solve, control=control, boundary_count=1)

    assert len(requests) == 1
    assert report.points[1].status is PointSolveStatus.CANCELLED
    assert control.stop_token.status().reason is CancellationReason.DEADLINE_EXCEEDED


def test_solver_cancelled_result_stops_both_axis_runners() -> None:
    cancelled = PointSolveResult(
        PointSolveStatus.CANCELLED,
        None,
        None,
        None,
        None,
        None,
        True,
        True,
        False,
    )
    budget_control = ExecutionControl.start()
    budget = run_budget_sensitivity(lambda _request: cancelled, control=budget_control, boundary_count=1)
    assert [point.status for point in budget.points] == [PointSolveStatus.CANCELLED] * 2
    assert budget_control.stop_token.status().reason is CancellationReason.EXPLICIT

    weight_calls = 0

    def cancel_weight(_request: SensitivityPointRequest) -> PointSolveResult:
        nonlocal weight_calls
        weight_calls += 1
        return cancelled

    weight = run_weight_sensitivity(cancel_weight, control=ExecutionControl.start(), current_slider=0)
    assert weight_calls == 1
    assert weight.evaluated_point_count == 1
    assert "cancelled" in weight.incomplete_reasons
    assert "required_anchor_not_proven" in weight.incomplete_reasons


def test_infeasible_budget_rows_are_complete_no_solution_results() -> None:
    infeasible = PointSolveResult(
        PointSolveStatus.INFEASIBLE,
        None,
        None,
        None,
        None,
        None,
        True,
        True,
        True,
    )
    report = run_budget_sensitivity(lambda _request: infeasible, control=ExecutionControl.start(), boundary_count=1)

    assert not report.partial
    assert not report.solutions
    assert all(point.proven and not point.not_proven_reasons for point in report.points)


@pytest.mark.parametrize(
    "result",
    [
        PointSolveResult(
            PointSolveStatus.OPTIMAL,
            "unvalidated",
            60_000,
            -20_000,
            100_000,
            61_000,
            True,
            True,
            False,
        ),
        PointSolveResult(
            PointSolveStatus.OPTIMAL,
            "unpriced",
            60_000,
            -20_000,
            100_000,
            61_000,
            False,
            True,
            True,
        ),
    ],
)
def test_unvalidated_or_procurement_incomplete_solutions_are_not_published(result: PointSolveResult) -> None:
    report = run_budget_sensitivity(
        lambda _request: result,
        control=ExecutionControl.start(),
        boundary_count=1,
    )

    assert report.solutions == ()
    assert all(point.solution_id is None and point.score_milli is None for point in report.points)
    assert report.partial


def test_validated_feasible_solution_may_be_displayed_but_never_proves_a_point() -> None:
    feasible = PointSolveResult(
        PointSolveStatus.FEASIBLE,
        "valid-feasible",
        60_000,
        -20_000,
        100_000,
        61_000,
        True,
        False,
        True,
    )

    report = run_budget_sensitivity(
        lambda _request: feasible,
        control=ExecutionControl.start(),
        boundary_count=1,
    )

    assert [solution.solution_id for solution in report.solutions] == ["valid-feasible"]
    assert all(point.solution_id == "valid-feasible" and not point.proven for point in report.points)
    assert "solver_not_optimal" in report.incomplete_reasons


def test_point_request_validation_fails_closed_for_mixed_or_missing_coordinates() -> None:
    control = ExecutionControl.start()
    invalid_arguments = (
        ("budget", control.deadline, control.stop_token, 1, None, None, None),
        (SensitivityAxis.BUDGET, control.deadline, control.stop_token, -1, None, None, None),
        (SensitivityAxis.BUDGET, control.deadline, control.stop_token, 1, 0, Decimal(0), Decimal(3)),
        (SensitivityAxis.RECOIL_WEIGHT, control.deadline, control.stop_token, 1, 0, Decimal(0), Decimal(3)),
        (SensitivityAxis.RECOIL_WEIGHT, control.deadline, control.stop_token, None, None, None, None),
    )
    for arguments in invalid_arguments:
        with pytest.raises(ValueError):
            SensitivityPointRequest(*arguments)


@pytest.mark.parametrize(
    "arguments",
    [
        ("OPTIMAL", "x", 1, 1, 1, 1, True, True, True),
        (PointSolveStatus.OPTIMAL, "x", 1, 1, 1, 1, 1, True, True),
        (PointSolveStatus.OPTIMAL, " x", 1, 1, 1, 1, True, True, True),
        (PointSolveStatus.OPTIMAL, "x", 1, 1, True, 1, True, True, True),
        (PointSolveStatus.OPTIMAL, "x", 1, 1, 1, 1, True, True, True, True),
        (PointSolveStatus.OPTIMAL, "x", 1, 1, 1, 1, True, True, True, None, -1),
        (PointSolveStatus.UNKNOWN, None, 1, None, None, None, True, True, True),
    ],
)
def test_point_result_rejects_invalid_status_flags_identity_cost_or_partial_payload(
    arguments: tuple[object, ...],
) -> None:
    with pytest.raises(ValueError):
        PointSolveResult(*arguments)  # type: ignore[arg-type]


def test_same_solution_identity_cannot_describe_different_facts() -> None:
    calls = 0

    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        nonlocal calls
        calls += 1
        return _optimal(request, ergonomics_milli=60_000 - calls)

    with pytest.raises(ValueError, match="different solution facts"):
        run_budget_sensitivity(solve, control=ExecutionControl.start(), boundary_count=1)


def test_same_structure_identity_allows_point_specific_procurement_costs() -> None:
    calls = 0

    def solve(request: SensitivityPointRequest) -> PointSolveResult:
        nonlocal calls
        calls += 1
        result = _optimal(request)
        return PointSolveResult(
            result.status,
            result.solution_id,
            result.ergonomics_milli,
            result.recoil_percentage_milli,
            calls * 10_000,
            result.score_milli,
            result.procurement_proof_complete,
            result.candidate_set_complete,
            result.independently_validated,
        )

    report = run_budget_sensitivity(solve, control=ExecutionControl.start(), boundary_count=1)

    assert len(report.solutions) == 1
    assert [point.cost_rub for point in report.points] == [10_000, 20_000]


def test_missing_independent_validation_is_an_explicit_incomplete_reason() -> None:
    result = PointSolveResult(
        PointSolveStatus.OPTIMAL,
        "candidate",
        60_000,
        -20_000,
        100_000,
        61_000,
        True,
        True,
        False,
    )
    report = run_budget_sensitivity(lambda _request: result, control=ExecutionControl.start(), boundary_count=1)
    assert "independent_validation_missing" in report.incomplete_reasons


@pytest.mark.parametrize(
    "factory",
    [
        lambda: PointSolveResult(
            PointSolveStatus.OPTIMAL,
            None,
            1,
            1,
            1,
            1,
            True,
            True,
            True,
        ),
        lambda: PointSolveResult(
            PointSolveStatus.UNKNOWN,
            "unexpected",
            1,
            1,
            1,
            1,
            True,
            True,
            True,
        ),
    ],
)
def test_point_result_rejects_incoherent_payloads(factory: Callable[[], PointSolveResult]) -> None:
    with pytest.raises(ValueError):
        factory()


def test_weight_keyboard_interrupt_returns_ctrl_c_partial_without_crossing_gap() -> None:
    calls = 0

    def interrupt(request: SensitivityPointRequest) -> PointSolveResult:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt
        return _optimal(request)

    report = run_weight_sensitivity(interrupt, control=ExecutionControl.start(), current_slider=0)

    assert calls == 2
    assert report.partial is True
    assert report.boundaries_proven is False
    assert "ctrl_c" in report.incomplete_reasons


def test_weight_interval_endpoint_does_not_hide_a_better_interior_solution() -> None:
    choices = ((60000, 0), (57000, -2000), (50000, -4000))

    def probe(request: SensitivityPointRequest) -> PointSolveResult:
        assert request.recoil_weight is not None
        w = int((request.recoil_weight * 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        score, ergo, recoil = max((e * 1000 - r * w, e, r) for e, r in choices)
        return replace(
            _optimal(request, solution_id=str(ergo), ergonomics_milli=ergo),
            recoil_percentage_milli=recoil,
            score_milli=score,
        )

    report = run_weight_sensitivity(probe, control=ExecutionControl.start(), current_slider=-10)
    assert report.boundaries_proven and len(report.evaluated_points) == 201
    assert len(report.solutions) == 3
    for pt in report.evaluated_points:
        w = int((pt.recoil_weight * 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        assert pt.score_milli == max(e * 1000 - r * w for e, r in choices)


def test_weight_unchanged_tree_needs_only_anchors_and_rechecks_every_cell() -> None:
    direct = []

    def probe(request: SensitivityPointRequest) -> PointSolveResult:
        direct.append(request.slider_index)
        return _optimal(request)

    report = run_weight_sensitivity(probe, control=ExecutionControl.start(), current_slider=0)
    assert direct == [100, 0, 200]
    assert report.boundaries_proven and len(report.evaluated_points) == 201
    assert sum(p.proof_from is not None for p in report.evaluated_points) == 198
