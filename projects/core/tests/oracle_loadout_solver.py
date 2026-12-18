"""Small exact, solver-independent oracle for M3 from-zero loadout selection."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

MAX_INT64 = 9_223_372_036_854_775_807


class SolveStatus(StrEnum):
    OPTIMAL = "OPTIMAL"
    INFEASIBLE = "INFEASIBLE"


class LoadoutSolveError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class SolverCandidate:
    item_id: str
    cost_rub: int
    ergonomics_milli: int
    recoil_percentage_milli: int
    route_id: str
    route_units: int = 1
    conflicting_item_ids: tuple[str, ...] = ()
    available: bool = True


@dataclass(frozen=True, slots=True)
class SolverSlot:
    path: str
    allowed_item_ids: tuple[str, ...]
    required: bool = True
    active_when_item_id: str | None = None
    active_when_path: str | None = None


@dataclass(frozen=True, slots=True)
class RouteCapacity:
    route_id: str
    maximum_units: int


@dataclass(frozen=True, slots=True)
class FromZeroRequest:
    root_item_id: str
    root_ergonomics_milli: int
    root_recoil_percentage_milli: int
    recoil_weight_milli: int
    slots: tuple[SolverSlot, ...]
    candidates: tuple[SolverCandidate, ...]
    route_capacities: tuple[RouteCapacity, ...] = ()
    disabled_item_ids: frozenset[str] = frozenset()
    budget_max_rub: int | None = None
    minimum_ergonomics_milli: int | None = None
    minimum_recoil_percentage_milli: int | None = None
    maximum_recoil_percentage_milli: int | None = None


@dataclass(frozen=True, slots=True)
class FromZeroSolution:
    status: SolveStatus
    selections: tuple[tuple[str, str], ...]
    selected_item_ids: tuple[str, ...]
    complete_cost_rub: int | None
    ergonomics_milli: int | None
    recoil_percentage_milli: int | None
    score_milli: int | None
    evaluated_complete_trees: int
    optimal: bool


def solve_from_zero(request: FromZeroRequest) -> FromZeroSolution:
    """Exhaustively prove the optimum for a bounded, already-projected graph."""
    checked = _validate_request(request)
    candidates = {candidate.item_id: candidate for candidate in checked.candidates}
    capacities = {capacity.route_id: capacity.maximum_units for capacity in checked.route_capacities}
    slots = tuple(sorted(checked.slots, key=lambda slot: (_depth(slot.path), slot.path)))
    best: tuple[tuple[int, int, tuple[tuple[str, str], ...]], FromZeroSolution] | None = None
    evaluated = 0

    def search(index: int, selected: dict[str, str]) -> None:
        nonlocal best, evaluated
        if index == len(slots):
            evaluated += 1
            solution = _evaluate(checked, selected, candidates, capacities, evaluated)
            if solution is None:
                return
            assert solution.score_milli is not None and solution.complete_cost_rub is not None
            key = (-solution.score_milli, solution.complete_cost_rub, solution.selections)
            if best is None or key < best[0]:
                best = key, solution
            return

        slot = slots[index]
        activation_path = _activation_path(slot)
        active = slot.active_when_item_id is None or selected.get(activation_path) == slot.active_when_item_id
        if not active:
            search(index + 1, selected)
            return
        choices: tuple[str | None, ...] = tuple(sorted(slot.allowed_item_ids))
        if not slot.required:
            choices = (None, *choices)
        for item_id in choices:
            if item_id is None:
                search(index + 1, selected)
                continue
            candidate = candidates[item_id]
            if not candidate.available or item_id in checked.disabled_item_ids or item_id in selected.values():
                continue
            selected[slot.path] = item_id
            search(index + 1, selected)
            selected.pop(slot.path)

    search(0, {})
    if best is None:
        return FromZeroSolution(SolveStatus.INFEASIBLE, (), (), None, None, None, None, evaluated, True)
    solution = best[1]
    return FromZeroSolution(
        solution.status,
        solution.selections,
        solution.selected_item_ids,
        solution.complete_cost_rub,
        solution.ergonomics_milli,
        solution.recoil_percentage_milli,
        solution.score_milli,
        evaluated,
        True,
    )


def _evaluate(
    request: FromZeroRequest,
    selected: dict[str, str],
    candidates: dict[str, SolverCandidate],
    capacities: dict[str, int],
    evaluated: int,
) -> FromZeroSolution | None:
    selected_ids = frozenset(selected.values())
    for item_id in sorted(selected_ids):
        candidate = candidates[item_id]
        if (selected_ids | {request.root_item_id}).intersection(candidate.conflicting_item_ids):
            return None
    route_usage: dict[str, int] = {}
    cost = 0
    ergonomics = request.root_ergonomics_milli
    recoil = request.root_recoil_percentage_milli
    for item_id in sorted(selected_ids):
        candidate = candidates[item_id]
        cost = _add(cost, candidate.cost_rub, "cost_overflow")
        ergonomics = _add(ergonomics, candidate.ergonomics_milli, "attribute_overflow")
        recoil = _add(recoil, candidate.recoil_percentage_milli, "attribute_overflow")
        route_usage[candidate.route_id] = _add(
            route_usage.get(candidate.route_id, 0), candidate.route_units, "route_usage_overflow"
        )
    if any(used > capacities.get(route_id, MAX_INT64) for route_id, used in route_usage.items()):
        return None
    if request.budget_max_rub is not None and cost > request.budget_max_rub:
        return None
    if request.minimum_ergonomics_milli is not None and ergonomics < request.minimum_ergonomics_milli:
        return None
    if request.minimum_recoil_percentage_milli is not None and recoil < request.minimum_recoil_percentage_milli:
        return None
    if request.maximum_recoil_percentage_milli is not None and recoil > request.maximum_recoil_percentage_milli:
        return None
    weighted_recoil = _multiply_divide(request.recoil_weight_milli, recoil, 1000)
    score = _add(ergonomics, -weighted_recoil, "score_overflow")
    selections = tuple(sorted(selected.items()))
    return FromZeroSolution(
        SolveStatus.OPTIMAL,
        selections,
        tuple(sorted(selected_ids)),
        cost,
        ergonomics,
        recoil,
        score,
        evaluated,
        True,
    )


def _validate_request(request: FromZeroRequest) -> FromZeroRequest:
    _stable(request.root_item_id, "root_item_id")
    for field, value in (
        ("root_ergonomics_milli", request.root_ergonomics_milli),
        ("root_recoil_percentage_milli", request.root_recoil_percentage_milli),
        ("recoil_weight_milli", request.recoil_weight_milli),
    ):
        _integer(value, field, -MAX_INT64, MAX_INT64)
    if request.recoil_weight_milli < 0:
        raise LoadoutSolveError("recoil_weight_invalid", "recoil weight cannot be negative")
    candidate_ids = tuple(candidate.item_id for candidate in request.candidates)
    if len(set(candidate_ids)) != len(candidate_ids):
        raise LoadoutSolveError("candidate_duplicate", "candidate item ids must be unique")
    known = set(candidate_ids)
    for candidate in request.candidates:
        _candidate(candidate)
        if not set(candidate.conflicting_item_ids) <= known | {request.root_item_id}:
            raise LoadoutSolveError("candidate_conflict_orphan", "candidate conflict references an unknown item")
    paths = tuple(slot.path for slot in request.slots)
    if len(set(paths)) != len(paths):
        raise LoadoutSolveError("slot_duplicate", "slot paths must be unique")
    slots_by_path = {slot.path: slot for slot in request.slots}
    for slot in request.slots:
        _stable(slot.path, "slot path")
        if not slot.allowed_item_ids or len(set(slot.allowed_item_ids)) != len(slot.allowed_item_ids):
            raise LoadoutSolveError("slot_candidates_invalid", "slot candidates must be nonempty and unique")
        if not set(slot.allowed_item_ids) <= known:
            raise LoadoutSolveError("slot_candidate_missing", "slot references an unknown candidate")
        if slot.active_when_item_id is not None and slot.active_when_item_id not in known:
            raise LoadoutSolveError("slot_parent_missing", "conditional slot references an unknown parent item")
        if slot.active_when_path is not None and slot.active_when_item_id is None:
            raise LoadoutSolveError(
                "slot_parent_condition_invalid",
                "conditional parent path requires an active parent item",
            )
        if slot.active_when_item_id is not None:
            activation_path = _activation_path(slot)
            parent_slot = slots_by_path.get(activation_path)
            if parent_slot is None:
                raise LoadoutSolveError("slot_parent_path_missing", "conditional slot parent path is unknown")
            if _depth(activation_path) >= _depth(slot.path):
                raise LoadoutSolveError("slot_parent_path_invalid", "conditional slot parent must be shallower")
            if slot.active_when_item_id not in parent_slot.allowed_item_ids:
                raise LoadoutSolveError(
                    "slot_parent_candidate_invalid",
                    "conditional item is not selectable at its parent path",
                )
    capacity_ids = tuple(capacity.route_id for capacity in request.route_capacities)
    if len(set(capacity_ids)) != len(capacity_ids):
        raise LoadoutSolveError("route_capacity_duplicate", "route capacities must be unique")
    for capacity in request.route_capacities:
        _stable(capacity.route_id, "route_id")
        _integer(capacity.maximum_units, "maximum_units", 0, MAX_INT64)
    for item_id in request.disabled_item_ids:
        _stable(item_id, "disabled_item_id")
    if request.budget_max_rub is not None:
        _integer(request.budget_max_rub, "budget_max_rub", 0, MAX_INT64)
    for field, optional_value in (
        ("minimum_ergonomics_milli", request.minimum_ergonomics_milli),
        ("minimum_recoil_percentage_milli", request.minimum_recoil_percentage_milli),
        ("maximum_recoil_percentage_milli", request.maximum_recoil_percentage_milli),
    ):
        if optional_value is not None:
            _integer(optional_value, field, -MAX_INT64, MAX_INT64)
    return request


def _candidate(candidate: SolverCandidate) -> None:
    _stable(candidate.item_id, "candidate item_id")
    _stable(candidate.route_id, "candidate route_id")
    _integer(candidate.cost_rub, "candidate cost_rub", 0, MAX_INT64)
    _integer(candidate.ergonomics_milli, "candidate ergonomics_milli", -MAX_INT64, MAX_INT64)
    _integer(candidate.recoil_percentage_milli, "candidate recoil_percentage_milli", -MAX_INT64, MAX_INT64)
    _integer(candidate.route_units, "candidate route_units", 1, MAX_INT64)
    if not isinstance(candidate.available, bool):
        raise LoadoutSolveError("candidate_availability_invalid", "candidate available must be boolean")
    if len(set(candidate.conflicting_item_ids)) != len(candidate.conflicting_item_ids):
        raise LoadoutSolveError("candidate_conflicts_invalid", "candidate conflicts must be unique")
    for item_id in candidate.conflicting_item_ids:
        _stable(item_id, "conflicting_item_id")


def _multiply_divide(left: int, right: int, divisor: int) -> int:
    product = left * right
    if product % divisor:
        raise LoadoutSolveError("score_scale_invalid", "scaled score multiplication must divide exactly")
    return _integer(product // divisor, "weighted_recoil", -MAX_INT64, MAX_INT64)


def _add(left: int, right: int, code: str) -> int:
    result = left + right
    if not -MAX_INT64 <= result <= MAX_INT64:
        raise LoadoutSolveError(code, "integer expression exceeds the supported range")
    return result


def _integer(value: object, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise LoadoutSolveError("integer_invalid", f"{field} is outside its signed integer range")
    return value


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise LoadoutSolveError("stable_id_invalid", f"{field} must be a trimmed nonempty string")
    return value


def _depth(path: str) -> int:
    return path.count("/")


def _activation_path(slot: SolverSlot) -> str:
    if slot.active_when_path is not None:
        return slot.active_when_path
    return slot.path.rpartition("/")[0]
