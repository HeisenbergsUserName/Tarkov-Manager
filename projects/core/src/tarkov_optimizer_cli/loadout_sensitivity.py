"""Pure, solver-independent contracts for M3 sensitivity axes and identities."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext
from functools import cache

MAX_RUB = 9_223_372_036_854_775_807
LOG_MIN_TENTHS = -100
LOG_MAX_TENTHS = 100
WEIGHT_POINT_COUNT = LOG_MAX_TENTHS - LOG_MIN_TENTHS + 1


@dataclass(frozen=True, slots=True)
class WeightGridPoint:
    index: int
    slider: Decimal
    weight: Decimal


@dataclass(frozen=True, slots=True)
class ProvenWeightResult:
    index: int
    ergonomics: Decimal
    solution_id: str
    optimal: bool = True


def budget_points(budget_max_rub: int | None = None, *, boundary_count: int = 6) -> tuple[int, ...]:
    """Return the signed c+1 hard-budget points without floating arithmetic."""
    if isinstance(boundary_count, bool) or not isinstance(boundary_count, int) or not 1 <= boundary_count <= 20:
        raise ValueError("boundary_count must be an integer from 1 through 20")
    if budget_max_rub is None:
        lower, upper = 150_000, 450_000
    else:
        if isinstance(budget_max_rub, bool) or not isinstance(budget_max_rub, int) or budget_max_rub < 0:
            raise ValueError("budget_max_rub must be a nonnegative integer or None")
        lower = budget_max_rub * 65 // 100
        upper = (budget_max_rub * 150 + 99) // 100
        if upper > MAX_RUB:
            raise ValueError("derived budget exceeds signed 64-bit RUB range")
    span = upper - lower
    return (*tuple(lower + index * span // boundary_count for index in range(boundary_count)), upper)


@cache
def recoil_weight_grid() -> tuple[WeightGridPoint, ...]:
    """Materialize the fixed -10.0..10.0 logical grid using Decimal exp/ln."""
    points: list[WeightGridPoint] = []
    with localcontext() as context:
        context.prec = 40
        base = Decimal(10) / Decimal(3)
        for index in range(WEIGHT_POINT_COUNT):
            slider = Decimal(index + LOG_MIN_TENTHS) / Decimal(10)
            weight = Decimal(3) * base ** (slider / Decimal(10))
            points.append(WeightGridPoint(index, slider, weight))
    return tuple(points)


def display_weight(weight: Decimal) -> Decimal:
    return weight.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def normalized_slider_index(value: Decimal | int | str) -> int:
    try:
        slider = Decimal(value)
    except Exception as error:
        raise ValueError("slider must be a finite decimal") from error
    if not slider.is_finite() or slider < Decimal("-10") or slider > Decimal("10"):
        raise ValueError("slider must be between -10.0 and 10.0")
    tenths = int((slider * Decimal(10)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return tenths - LOG_MIN_TENTHS


def major_weight_boundaries(
    results: tuple[ProvenWeightResult, ...],
    *,
    current_index: int,
    ergonomics_step: Decimal = Decimal(5),
) -> tuple[ProvenWeightResult, ...]:
    """Project already proven grid points to stable major boundaries.

    Search scheduling/bisection belongs to the solver service. This projection
    refuses unproven points and preserves start, end and the current position.
    """
    if ergonomics_step <= 0:
        raise ValueError("ergonomics_step must be positive")
    ordered = tuple(sorted(results, key=lambda value: value.index))
    if not ordered or any(not value.optimal for value in ordered):
        raise ValueError("all boundary inputs must be proven OPTIMAL")
    if len({value.index for value in ordered}) != len(ordered):
        raise ValueError("weight result indices must be unique")
    by_index = {value.index: value for value in ordered}
    if current_index not in by_index:
        raise ValueError("current_index must have a proven result")
    selected: list[ProvenWeightResult] = [ordered[0]]
    anchor = ordered[0]
    for result in ordered[1:-1]:
        if anchor.ergonomics - result.ergonomics >= ergonomics_step:
            selected.append(result)
            anchor = result
    selected.extend((by_index[current_index], ordered[-1]))
    return tuple(sorted({value.index: value for value in selected}.values(), key=lambda value: value.index))
