"""Foreground orchestration for proven loadout sensitivity points.

The runner deliberately knows nothing about a concrete solver.  A caller
supplies one point solver and receives the same absolute deadline and stop
token for every invocation.  This keeps proof bookkeeping independent from
the eventual CP-SAT adapter and makes partial results fail closed.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from itertools import pairwise

from tarkov_optimizer_cli.loadout_execution import CancellationReason, ExecutionControl, MonotonicDeadline, StopToken
from tarkov_optimizer_cli.loadout_sensitivity import (
    WEIGHT_POINT_COUNT,
    budget_points,
    normalized_slider_index,
    recoil_weight_grid,
)


class SensitivityAxis(StrEnum):
    BUDGET = "budget"
    RECOIL_WEIGHT = "recoil_weight"


class PointSolveStatus(StrEnum):
    OPTIMAL = "OPTIMAL"
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    UNKNOWN = "UNKNOWN"
    CANCELLED = "CANCELLED"


class BoundaryRole(StrEnum):
    RANGE_START = "range_start"
    ERGONOMICS_DROP = "ergonomics_drop"
    CURRENT = "current"
    RANGE_END = "range_end"
    CONTINUITY_ANCHOR = "continuity_anchor"


@dataclass(frozen=True, slots=True)
class SensitivityPointRequest:
    axis: SensitivityAxis
    deadline: MonotonicDeadline
    stop_token: StopToken
    budget_max_rub: int | None = None
    slider_index: int | None = None
    slider: Decimal | None = None
    recoil_weight: Decimal | None = None
    proof_from: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.axis, SensitivityAxis):
            raise ValueError("axis must be a SensitivityAxis")
        if self.axis is SensitivityAxis.BUDGET:
            if self.budget_max_rub is None or self.budget_max_rub < 0:
                raise ValueError("budget point requires a nonnegative budget")
            if any(value is not None for value in (self.slider_index, self.slider, self.recoil_weight)):
                raise ValueError("budget point cannot contain recoil-weight coordinates")
        else:
            if self.budget_max_rub is not None:
                raise ValueError("recoil-weight point cannot contain a budget-axis coordinate")
            if self.slider_index is None or self.slider is None or self.recoil_weight is None:
                raise ValueError("recoil-weight point requires its complete grid coordinate")


@dataclass(frozen=True, slots=True)
class PointSolveResult:
    status: PointSolveStatus
    solution_id: str | None
    ergonomics_milli: int | None
    recoil_percentage_milli: int | None
    cost_rub: int | None
    score_milli: int | None
    procurement_proof_complete: bool
    candidate_set_complete: bool
    independently_validated: bool
    best_bound_milli: int | None = None
    elapsed_ms: int = 0
    performance_only: bool = False
    proof_from: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, PointSolveStatus):
            raise ValueError("status must be a PointSolveStatus")
        for value in (
            self.procurement_proof_complete,
            self.candidate_set_complete,
            self.independently_validated,
        ):
            if not isinstance(value, bool):
                raise ValueError("proof flags must be boolean")
        payload = (
            self.solution_id,
            self.ergonomics_milli,
            self.recoil_percentage_milli,
            self.score_milli,
        )
        has_solution = self.status in (PointSolveStatus.OPTIMAL, PointSolveStatus.FEASIBLE)
        if (not self.performance_only or self.cost_rub is not None) and has_solution != (self.cost_rub is not None):
            raise ValueError("priced solutions require a cost")
        if has_solution != all(value is not None for value in payload):
            raise ValueError("solution payload must be complete exactly for OPTIMAL or FEASIBLE")
        if not has_solution and any(value is not None for value in payload):
            raise ValueError("non-solution status cannot carry a solution payload")
        if self.solution_id is not None:
            _stable(self.solution_id, "solution_id")
        if self.cost_rub is not None and (isinstance(self.cost_rub, bool) or not isinstance(self.cost_rub, int)):
            raise ValueError("cost_rub must be an integer")
        if self.best_bound_milli is not None and (
            isinstance(self.best_bound_milli, bool) or not isinstance(self.best_bound_milli, int)
        ):
            raise ValueError("best_bound_milli must be an integer or None")
        if isinstance(self.elapsed_ms, bool) or not isinstance(self.elapsed_ms, int) or self.elapsed_ms < 0:
            raise ValueError("elapsed_ms must be a nonnegative integer")

    @classmethod
    def unknown(cls) -> PointSolveResult:
        return cls(PointSolveStatus.UNKNOWN, None, None, None, None, None, True, True, False)

    @property
    def proven(self) -> bool:
        return (
            self.status in (PointSolveStatus.OPTIMAL, PointSolveStatus.INFEASIBLE)
            and (self.performance_only or self.procurement_proof_complete)
            and self.candidate_set_complete
            and self.independently_validated
        )

    @property
    def solution_publishable(self) -> bool:
        return (
            self.status in (PointSolveStatus.OPTIMAL, PointSolveStatus.FEASIBLE)
            and (self.performance_only or self.procurement_proof_complete)
            and self.independently_validated
        )


PointSolver = Callable[[SensitivityPointRequest], PointSolveResult]


@dataclass(frozen=True, slots=True)
class SensitivitySolution:
    solution_id: str
    ergonomics_milli: int
    recoil_percentage_milli: int


@dataclass(frozen=True, slots=True)
class BudgetSensitivityPoint:
    ordinal: int
    budget_max_rub: int
    status: PointSolveStatus
    solution_id: str | None
    score_milli: int | None
    proven: bool
    not_proven_reasons: tuple[str, ...]
    ergonomics_milli: int | None
    recoil_percentage_milli: int | None
    cost_rub: int | None
    best_bound_milli: int | None
    elapsed_ms: int
    candidate_set_complete: bool
    procurement_proof_complete: bool
    independently_validated: bool
    proof_from: int | None = None


@dataclass(frozen=True, slots=True)
class BudgetSensitivityReport:
    points: tuple[BudgetSensitivityPoint, ...]
    solutions: tuple[SensitivitySolution, ...]
    partial: bool
    incomplete_reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WeightSensitivityPoint:
    slider_index: int
    slider: Decimal
    recoil_weight: Decimal
    status: PointSolveStatus
    solution_id: str | None
    ergonomics_milli: int | None
    recoil_percentage_milli: int | None
    cost_rub: int | None
    score_milli: int | None
    proven: bool
    not_proven_reasons: tuple[str, ...]
    best_bound_milli: int | None
    elapsed_ms: int
    candidate_set_complete: bool
    procurement_proof_complete: bool
    independently_validated: bool

    proof_from: int | None = None

    @property
    def has_proven_solution(self) -> bool:
        return self.proven and self.status is PointSolveStatus.OPTIMAL and self.solution_id is not None


@dataclass(frozen=True, slots=True)
class WeightBoundary:
    point: WeightSensitivityPoint
    roles: tuple[BoundaryRole, ...]

    @property
    def proves_ergonomics_boundary(self) -> bool:
        return BoundaryRole.ERGONOMICS_DROP in self.roles and self.point.has_proven_solution


@dataclass(frozen=True, slots=True)
class WeightSensitivityReport:
    grid_point_count: int
    evaluated_point_count: int
    search_method: str
    evaluated_points: tuple[WeightSensitivityPoint, ...]
    boundaries: tuple[WeightBoundary, ...]
    solutions: tuple[SensitivitySolution, ...]
    boundaries_proven: bool
    partial: bool
    incomplete_reasons: tuple[str, ...]


def run_budget_sensitivity(
    solve_point: PointSolver,
    *,
    control: ExecutionControl,
    budget_max_rub: int | None = None,
    boundary_count: int = 6,
    verify_inherited: PointSolver | None = None,
) -> BudgetSensitivityReport:
    """Bisect the sampled budgets. A proven upper solution covers every budget down to its cost."""
    axis = budget_points(budget_max_rub, boundary_count=boundary_count)
    rows: list[BudgetSensitivityPoint] = []
    solutions: dict[str, SensitivitySolution] = {}
    incomplete: set[str] = set()
    values = sorted(set(axis))
    solved: dict[int, PointSolveResult] = {}

    def evaluate(index: int, source: int | None = None) -> None:
        budget = values[index]
        if budget in solved or control.poll().requested:
            return
        request = SensitivityPointRequest(
            SensitivityAxis.BUDGET, control.deadline, control.stop_token, budget_max_rub=budget, proof_from=source
        )
        try:
            if source is None:
                result = solve_point(request)
            elif verify_inherited is not None:
                result = verify_inherited(request)
            else:
                result = replace(solved[source], proof_from=source, elapsed_ms=0)
        except KeyboardInterrupt:
            control.cancel_from_keyboard_interrupt()
            result = _cancelled_result()
        solved[budget] = result
        if result.status is PointSolveStatus.CANCELLED and not control.stop_token.is_stop_requested():
            control.stop_token.request_stop(CancellationReason.EXPLICIT)

    def bisect(lo: int, hi: int) -> None:
        if lo > hi or control.poll().requested:
            return
        evaluate(hi)
        upper = solved.get(values[hi])
        if upper is None or lo == hi:
            return
        if upper.proven and upper.status is PointSolveStatus.INFEASIBLE:
            # No solution at the largest admissible budget implies no solution below it.
            for i in range(lo, hi):
                solved.setdefault(values[i], replace(upper, elapsed_ms=0, proof_from=values[hi]))
            return
        if upper.proven and upper.status is PointSolveStatus.OPTIMAL and upper.cost_rub is not None:
            # Locate the first covered sample. Revalidate its witness separately
            # at each covered budget without searching for the same optimum again.
            first = bisect_left(values, upper.cost_rub, lo, hi)
            for i in range(first, hi):
                if control.poll().requested:
                    return
                evaluate(i, values[hi])
            hi = first
        if lo >= hi:
            return
        mid = (lo + hi - 1) // 2
        evaluate(mid)
        bisect(lo, mid)
        bisect(mid + 1, hi - 1)

    evaluate(0)
    bisect(0, len(values) - 1)
    for ordinal, budget in enumerate(axis):
        result = solved.get(budget, _cancelled_result())
        reasons = _not_proven_reasons(result)
        if control.poll().requested and not result.proven:
            reasons = tuple(sorted({*reasons, _cancellation_reason(control)}))
        if result.status is PointSolveStatus.CANCELLED:
            reasons = tuple(sorted({*reasons, _cancellation_reason(control)}))
        incomplete.update(reasons)
        _register_solution(solutions, result)
        publish_solution = result.solution_publishable
        rows.append(
            BudgetSensitivityPoint(
                ordinal,
                budget,
                result.status,
                result.solution_id if publish_solution else None,
                result.score_milli if publish_solution else None,
                result.proven,
                reasons,
                result.ergonomics_milli if publish_solution else None,
                result.recoil_percentage_milli if publish_solution else None,
                result.cost_rub if publish_solution else None,
                result.best_bound_milli,
                result.elapsed_ms,
                result.candidate_set_complete,
                result.procurement_proof_complete,
                result.independently_validated,
                result.proof_from,
            )
        )
        if result.status is PointSolveStatus.CANCELLED and not control.stop_token.is_stop_requested():
            control.stop_token.request_stop(CancellationReason.EXPLICIT)
    ordered_reasons = tuple(sorted(incomplete))
    return BudgetSensitivityReport(
        tuple(rows),
        _ordered_solutions(solutions),
        bool(ordered_reasons),
        ordered_reasons,
    )


def run_weight_sensitivity(
    solve_point: PointSolver,
    *,
    control: ExecutionControl,
    current_slider: Decimal | int | str,
    verify_inherited: PointSolver | None = None,
) -> WeightSensitivityReport:
    """Certify every discrete score by bisection of the upper envelope of affine scores."""
    grid = recoil_weight_grid()
    grid_by_index = {point.index: point for point in grid}
    current_index = normalized_slider_index(current_slider)
    points: dict[int, WeightSensitivityPoint] = {}
    direct: dict[int, PointSolveResult] = {}
    solutions: dict[str, SensitivitySolution] = {}
    incomplete: set[str] = set()
    ergonomics_boundaries: set[int] = set()

    def evaluate(index: int, source: int | None = None) -> WeightSensitivityPoint | None:
        cached = points.get(index)
        if cached is not None:
            return cached
        if control.poll().requested:
            incomplete.add(_cancellation_reason(control))
            return None
        coordinate = grid_by_index[index]
        request = SensitivityPointRequest(
            SensitivityAxis.RECOIL_WEIGHT,
            control.deadline,
            control.stop_token,
            slider_index=coordinate.index,
            slider=coordinate.slider,
            recoil_weight=coordinate.weight,
            proof_from=source,
        )
        try:
            if source is None:
                result = solve_point(request)
                direct[index] = result
            else:
                expected = score(points[source], index)
                if verify_inherited is None:
                    result = replace(
                        direct[source], score_milli=expected, best_bound_milli=expected, elapsed_ms=0, proof_from=source
                    )
                else:
                    result = verify_inherited(request)
                    if result.proven and (
                        result.solution_id != direct[source].solution_id or result.score_milli != expected
                    ):
                        raise ValueError("inherited weight witness does not match its certificate")
        except KeyboardInterrupt:
            control.cancel_from_keyboard_interrupt()
            result = _cancelled_result()
        reasons = _not_proven_reasons(result)
        if control.poll().requested:
            reasons = tuple(sorted({*reasons, _cancellation_reason(control)}))
        if result.status is PointSolveStatus.CANCELLED:
            reasons = tuple(sorted({*reasons, _cancellation_reason(control)}))
        incomplete.update(reasons)
        _register_solution(solutions, result)
        publish_solution = result.solution_publishable
        if result.status is PointSolveStatus.INFEASIBLE:
            incomplete.add("weight_point_infeasible")
        point = WeightSensitivityPoint(
            coordinate.index,
            coordinate.slider,
            coordinate.weight,
            result.status,
            result.solution_id if publish_solution else None,
            result.ergonomics_milli if publish_solution else None,
            result.recoil_percentage_milli if publish_solution else None,
            result.cost_rub if publish_solution else None,
            result.score_milli if publish_solution else None,
            result.proven,
            reasons,
            result.best_bound_milli,
            result.elapsed_ms,
            result.candidate_set_complete,
            result.procurement_proof_complete,
            result.independently_validated,
            result.proof_from,
        )
        points[index] = point
        if point.status is PointSolveStatus.CANCELLED and not control.stop_token.is_stop_requested():
            control.stop_token.request_stop(CancellationReason.EXPLICIT)
        if _has_monotonicity_violation(tuple(points.values())):
            incomplete.add("ergonomics_monotonicity_violation")
        return point

    first, last = grid[0].index, grid[-1].index
    anchors = tuple(dict.fromkeys((current_index, first, last)))
    for index in anchors:
        point = evaluate(index)
        if point is None or not point.has_proven_solution or incomplete:
            break

    def score(point: WeightSensitivityPoint, index: int) -> int:
        assert point.ergonomics_milli is not None and point.recoil_percentage_milli is not None
        weight = int((grid_by_index[index].weight * 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        return point.ergonomics_milli * 1000 - point.recoil_percentage_milli * weight

    def prove_segment(start: int, end: int) -> bool:
        if end - start <= 1:
            return not incomplete
        left, right = points[start], points[end]
        if incomplete or not left.has_proven_solution or not right.has_proven_solution:
            return False
        # Do not interpolate scores in slider space. The objective is affine
        # in the rounded weight. A common endpoint maximizer dominates every
        # competitor throughout the interval, even on a tie at one endpoint.
        for witness, other in ((left, right), (right, left)):
            if score(witness, other.slider_index) != score(other, other.slider_index):
                continue
            for i in range(start + 1, end):
                member = evaluate(i, witness.slider_index)
                if member is None or not member.has_proven_solution or incomplete:
                    return False
            return True
        mid = (start + end) // 2
        center = evaluate(mid)
        if center is None or not center.has_proven_solution or incomplete:
            return False
        return prove_segment(start, mid) and prove_segment(mid, end)

    segments_proven = False
    if not incomplete and all(points.get(i) is not None for i in anchors):
        segments_proven = prove_segment(first, current_index) and prove_segment(current_index, last)
    for start, end in ((first, current_index), (current_index, last)):
        if start not in points:
            continue
        anchor = points[start].ergonomics_milli
        for i in range(start + 1, end + 1):
            row = points.get(i)
            if row is None or not row.has_proven_solution or anchor is None:
                break
            if row.ergonomics_milli is not None and row.ergonomics_milli <= anchor - 5000:
                ergonomics_boundaries.add(i)
                anchor = row.ergonomics_milli

    ordered_points = tuple(points[index] for index in sorted(points))
    boundaries = _adaptive_weight_boundaries(
        ordered_points,
        current_index=current_index,
        ergonomics_boundaries=ergonomics_boundaries,
    )
    boundary_by_index = {boundary.point.slider_index: boundary for boundary in boundaries}
    required_proven = all(
        index in boundary_by_index and boundary_by_index[index].point.has_proven_solution for index in anchors
    )
    if not required_proven:
        incomplete.add("required_anchor_not_proven")
    reasons = tuple(sorted(incomplete))
    boundaries_proven = segments_proven and len(points) == len(grid) and required_proven and not reasons
    return WeightSensitivityReport(
        grid_point_count=len(grid),
        evaluated_point_count=sum(p.proof_from is None for p in ordered_points),
        search_method="affine_interval_bisection_v1",
        evaluated_points=ordered_points,
        boundaries=boundaries,
        solutions=_ordered_solutions(solutions),
        boundaries_proven=boundaries_proven,
        partial=not boundaries_proven,
        incomplete_reasons=reasons,
    )


def _adaptive_weight_boundaries(
    points: tuple[WeightSensitivityPoint, ...],
    *,
    current_index: int,
    ergonomics_boundaries: set[int],
) -> tuple[WeightBoundary, ...]:
    if not points:
        return ()
    by_index = {point.slider_index: point for point in points}
    roles: dict[int, set[BoundaryRole]] = {}

    def add(index: int, role: BoundaryRole) -> None:
        if index in by_index:
            roles.setdefault(index, set()).add(role)

    add(0, BoundaryRole.RANGE_START)
    add(current_index, BoundaryRole.CURRENT)
    add(WEIGHT_POINT_COUNT - 1, BoundaryRole.RANGE_END)
    for index in ergonomics_boundaries:
        add(index, BoundaryRole.ERGONOMICS_DROP)

    unproven_indexes = {point.slider_index for point in points if not point.has_proven_solution}
    if unproven_indexes:
        proven_indexes = sorted(point.slider_index for point in points if point.has_proven_solution)
        for index in unproven_indexes:
            lower = tuple(value for value in proven_indexes if value < index)
            upper = tuple(value for value in proven_indexes if value > index)
            if lower:
                add(lower[-1], BoundaryRole.CONTINUITY_ANCHOR)
            if upper:
                add(upper[0], BoundaryRole.CONTINUITY_ANCHOR)
    elif points and points[-1].slider_index < WEIGHT_POINT_COUNT - 1 and points[-1].has_proven_solution:
        add(points[-1].slider_index, BoundaryRole.CONTINUITY_ANCHOR)

    role_order = {role: ordinal for ordinal, role in enumerate(BoundaryRole)}
    return tuple(
        WeightBoundary(
            by_index[index],
            tuple(sorted(point_roles, key=role_order.__getitem__)),
        )
        for index, point_roles in sorted(roles.items())
    )


def _has_monotonicity_violation(points: tuple[WeightSensitivityPoint, ...]) -> bool:
    proven = tuple(
        sorted(
            (point for point in points if point.has_proven_solution),
            key=lambda point: point.slider_index,
        )
    )
    for left, right in pairwise(proven):
        assert left.ergonomics_milli is not None and right.ergonomics_milli is not None
        if right.ergonomics_milli > left.ergonomics_milli:
            return True
    return False


def _not_proven_reasons(result: PointSolveResult) -> tuple[str, ...]:
    reasons: set[str] = set()
    if result.status is PointSolveStatus.FEASIBLE:
        reasons.add("solver_not_optimal")
    elif result.status is PointSolveStatus.UNKNOWN:
        reasons.add("solver_unknown")
    elif result.status is PointSolveStatus.CANCELLED:
        reasons.add("cancelled")
    if result.status in (PointSolveStatus.OPTIMAL, PointSolveStatus.FEASIBLE):
        if not result.performance_only and not result.procurement_proof_complete:
            reasons.add("procurement_proof_incomplete")
        if not result.candidate_set_complete:
            reasons.add("candidate_frontier_truncated")
        if not result.independently_validated:
            reasons.add("independent_validation_missing")
    return tuple(sorted(reasons))


def _register_solution(
    solutions: dict[str, SensitivitySolution],
    result: PointSolveResult,
) -> None:
    if not result.solution_publishable or result.solution_id is None:
        return
    assert result.ergonomics_milli is not None
    assert result.recoil_percentage_milli is not None
    snapshot = SensitivitySolution(
        result.solution_id,
        result.ergonomics_milli,
        result.recoil_percentage_milli,
    )
    existing = solutions.get(result.solution_id)
    if existing is not None and existing != snapshot:
        raise ValueError("one solution_id cannot describe different solution facts")
    solutions[result.solution_id] = snapshot


def _ordered_solutions(solutions: dict[str, SensitivitySolution]) -> tuple[SensitivitySolution, ...]:
    return tuple(solutions[key] for key in sorted(solutions))


def _cancelled_result() -> PointSolveResult:
    return PointSolveResult(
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


def _cancellation_reason(control: ExecutionControl) -> str:
    status = control.poll()
    if status.reason is CancellationReason.DEADLINE_EXCEEDED:
        return "deadline_exceeded"
    if status.reason is CancellationReason.CTRL_C:
        return "ctrl_c"
    return "cancelled"


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be a trimmed nonempty string")
    return value
