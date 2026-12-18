"""Bounded exact oracle for ordinary default-preset incremental optimization.

The caller must project compatibility, price, recovery, capacity, and attribute
facts before constructing this model.  This module deliberately knows nothing
about persistence, API payloads, or joint default-preset procurement.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

MAX_INT64 = 9_223_372_036_854_775_807
MAX_INCREMENTAL_SLOTS = 16
MAX_INCREMENTAL_CANDIDATES = 128
MAX_INCREMENTAL_COMPLETE_ASSIGNMENTS = 100_000


class IncrementalSolveStatus(StrEnum):
    OPTIMAL = "OPTIMAL"
    INFEASIBLE = "INFEASIBLE"


class IncrementalSolveError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class BaselineInstance:
    """One owned installation instance; equal item IDs remain distinct."""

    instance_id: str
    path: str
    item_id: str
    recovery_rub: int | None


@dataclass(frozen=True, slots=True)
class IncrementalCandidate:
    """One already-projected final placement and its independent route facts."""

    candidate_id: str
    path: str
    item_id: str
    ergonomics_milli: int
    recoil_percentage_milli: int
    reuse_instance_id: str | None = None
    purchase_cost_rub: int | None = None
    missing_price_reason: str | None = None
    route_id: str | None = None
    route_units: int = 0
    procurement_source_kind: str | None = None
    conflicting_item_ids: tuple[str, ...] = ()
    available: bool = True


@dataclass(frozen=True, slots=True)
class IncrementalSlot:
    path: str
    candidate_ids: tuple[str, ...]
    required: bool = True
    active_when_candidate_id: str | None = None
    active_when_path: str | None = None


@dataclass(frozen=True, slots=True)
class IncrementalRouteCapacity:
    route_id: str
    maximum_units: int


@dataclass(frozen=True, slots=True)
class IncrementalSolveRequest:
    root_item_id: str
    root_ergonomics_milli: int
    root_recoil_percentage_milli: int
    recoil_weight_milli: int
    baseline_instances: tuple[BaselineInstance, ...]
    slots: tuple[IncrementalSlot, ...]
    candidates: tuple[IncrementalCandidate, ...]
    route_capacities: tuple[IncrementalRouteCapacity, ...] = ()
    locked_paths: tuple[str, ...] = ()
    locked_subtree_paths: tuple[str, ...] = ()
    disabled_item_ids: frozenset[str] = frozenset()
    budget_max_rub: int | None = None
    minimum_ergonomics_milli: int | None = None
    minimum_recoil_percentage_milli: int | None = None
    maximum_recoil_percentage_milli: int | None = None


@dataclass(frozen=True, slots=True)
class IncrementalSolution:
    status: IncrementalSolveStatus
    selections: tuple[tuple[str, str, str], ...]
    selected_candidate_ids: tuple[str, ...]
    retained_baseline_instance_ids: tuple[str, ...]
    removed_baseline_instance_ids: tuple[str, ...]
    purchased_candidate_ids: tuple[str, ...]
    incremental_purchase_rub: int | None
    known_purchase_rub: int | None
    unpriced_purchase_count: int | None
    removed_recovery_net_rub: int | None
    net_upgrade_rub: int | None
    known_net_upgrade_rub: int | None
    ergonomics_milli: int | None
    recoil_percentage_milli: int | None
    score_milli: int | None
    capacity_usage: tuple[tuple[str, int, int], ...]
    warnings: tuple[str, ...]
    diagnostics: tuple[str, ...]
    evaluated_complete_assignments: int
    optimal: bool


@dataclass(frozen=True, slots=True)
class _CheckedRequest:
    request: IncrementalSolveRequest
    baseline_by_id: dict[str, BaselineInstance]
    candidates_by_id: dict[str, IncrementalCandidate]
    capacities: dict[str, int]
    slots: tuple[IncrementalSlot, ...]
    locked_instance_ids: frozenset[str]
    locked_paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Evaluation:
    solution: IncrementalSolution
    objective_key: tuple[int, int, int, tuple[tuple[str, str, str, str, str], ...]]


def solve_incremental(request: IncrementalSolveRequest) -> IncrementalSolution:
    """Exhaustively prove the lexicographic optimum within explicit small bounds."""
    checked = _validate_request(request)
    missing_locked_paths = _unselectable_locked_paths(checked)
    if missing_locked_paths:
        return _infeasible(
            0,
            tuple(f"locked_constraint_infeasible:{path}" for path in missing_locked_paths),
        )

    best: _Evaluation | None = None
    evaluated = 0
    selected: dict[str, str] = {}

    def search(index: int) -> None:
        nonlocal best, evaluated
        if index == len(checked.slots):
            evaluated += 1
            evaluation = _evaluate(checked, selected, evaluated)
            if evaluation is not None and (best is None or evaluation.objective_key < best.objective_key):
                best = evaluation
            return

        slot = checked.slots[index]
        active = _slot_is_active(slot, selected)
        if not active:
            search(index + 1)
            return
        ordered_candidate_ids = tuple(
            sorted(
                slot.candidate_ids,
                key=lambda candidate_id: _candidate_structure_key(checked.candidates_by_id[candidate_id]),
            )
        )
        choices: tuple[str | None, ...] = ordered_candidate_ids
        if not slot.required:
            choices = (None, *choices)
        for candidate_id in choices:
            if candidate_id is None:
                search(index + 1)
                continue
            candidate = checked.candidates_by_id[candidate_id]
            if not candidate.available or candidate.item_id in request.disabled_item_ids:
                continue
            selected[slot.path] = candidate_id
            search(index + 1)
            selected.pop(slot.path)

    search(0)
    if best is None:
        diagnostics = (
            tuple(f"locked_constraint_infeasible:{path}" for path in checked.locked_paths)
            if checked.locked_paths
            else ("no_feasible_solution",)
        )
        return _infeasible(evaluated, diagnostics)
    solution = best.solution
    return IncrementalSolution(
        solution.status,
        solution.selections,
        solution.selected_candidate_ids,
        solution.retained_baseline_instance_ids,
        solution.removed_baseline_instance_ids,
        solution.purchased_candidate_ids,
        solution.incremental_purchase_rub,
        solution.known_purchase_rub,
        solution.unpriced_purchase_count,
        solution.removed_recovery_net_rub,
        solution.net_upgrade_rub,
        solution.known_net_upgrade_rub,
        solution.ergonomics_milli,
        solution.recoil_percentage_milli,
        solution.score_milli,
        solution.capacity_usage,
        solution.warnings,
        solution.diagnostics,
        evaluated,
        True,
    )


def _evaluate(checked: _CheckedRequest, selected: dict[str, str], evaluated: int) -> _Evaluation | None:
    request = checked.request
    chosen = tuple(checked.candidates_by_id[selected[path]] for path in sorted(selected))
    item_ids = tuple(candidate.item_id for candidate in chosen)
    if len(set(item_ids)) != len(item_ids) or request.root_item_id in item_ids:
        return None
    chosen_items = frozenset((*item_ids, request.root_item_id))
    if any(chosen_items.intersection(candidate.conflicting_item_ids) for candidate in chosen):
        return None

    retained = tuple(
        sorted(candidate.reuse_instance_id for candidate in chosen if candidate.reuse_instance_id is not None)
    )
    if len(set(retained)) != len(retained) or not checked.locked_instance_ids <= set(retained):
        return None
    removed = tuple(sorted(set(checked.baseline_by_id) - set(retained)))

    recovery = 0
    warnings: list[str] = []
    for instance_id in removed:
        value = checked.baseline_by_id[instance_id].recovery_rub
        if value is None:
            warnings.append(f"missing_recovery_quote:{instance_id}")
        else:
            recovery = _add(recovery, value, "recovery_overflow")

    purchased = tuple(candidate for candidate in chosen if candidate.reuse_instance_id is None)
    known_purchase = 0
    unpriced = 0
    route_usage: dict[str, int] = {}
    for candidate in purchased:
        if candidate.purchase_cost_rub is None:
            unpriced += 1
        else:
            known_purchase = _add(known_purchase, candidate.purchase_cost_rub, "purchase_overflow")
        assert candidate.route_id is not None
        route_usage[candidate.route_id] = _add(
            route_usage.get(candidate.route_id, 0), candidate.route_units, "route_usage_overflow"
        )
    if any(route_usage.get(route_id, 0) > limit for route_id, limit in checked.capacities.items()):
        return None
    known_net = _signed_subtract(known_purchase, recovery, "net_cost_overflow")
    if request.budget_max_rub is not None and (unpriced or known_net > request.budget_max_rub):
        return None

    ergonomics = request.root_ergonomics_milli
    recoil = request.root_recoil_percentage_milli
    for candidate in chosen:
        ergonomics = _add_signed(ergonomics, candidate.ergonomics_milli, "attribute_overflow")
        recoil = _add_signed(recoil, candidate.recoil_percentage_milli, "attribute_overflow")
    if request.minimum_ergonomics_milli is not None and ergonomics < request.minimum_ergonomics_milli:
        return None
    if request.minimum_recoil_percentage_milli is not None and recoil < request.minimum_recoil_percentage_milli:
        return None
    if request.maximum_recoil_percentage_milli is not None and recoil > request.maximum_recoil_percentage_milli:
        return None
    score = _add_signed(ergonomics, -_multiply_divide(request.recoil_weight_milli, recoil, 1000), "score_overflow")

    selections = tuple((candidate.path, candidate.item_id, candidate.candidate_id) for candidate in chosen)
    structure_key = tuple(_candidate_structure_key(candidate) for candidate in chosen)
    complete_purchase = known_purchase if unpriced == 0 else None
    net = known_net if unpriced == 0 else None
    capacity_usage = tuple(
        (route_id, route_usage.get(route_id, 0), limit)
        for route_id, limit in sorted(checked.capacities.items())
        if route_usage.get(route_id, 0) > 0
    )
    solution = IncrementalSolution(
        IncrementalSolveStatus.OPTIMAL,
        selections,
        tuple(sorted(candidate.candidate_id for candidate in chosen)),
        retained,
        removed,
        tuple(sorted(candidate.candidate_id for candidate in purchased)),
        complete_purchase,
        known_purchase,
        unpriced,
        recovery,
        net,
        known_net,
        ergonomics,
        recoil,
        score,
        capacity_usage,
        tuple(sorted(warnings)),
        (),
        evaluated,
        True,
    )
    return _Evaluation(solution, (-score, unpriced, known_net, structure_key))


def _validate_request(request: IncrementalSolveRequest) -> _CheckedRequest:
    if not isinstance(request, IncrementalSolveRequest):
        raise IncrementalSolveError("request_invalid", "request has the wrong type")
    _stable(request.root_item_id, "root_item_id")
    for field, value in (
        ("root_ergonomics_milli", request.root_ergonomics_milli),
        ("root_recoil_percentage_milli", request.root_recoil_percentage_milli),
        ("recoil_weight_milli", request.recoil_weight_milli),
    ):
        _integer(value, field, -MAX_INT64, MAX_INT64)
    if request.recoil_weight_milli < 0:
        raise IncrementalSolveError("recoil_weight_invalid", "recoil weight cannot be negative")
    if len(request.slots) > MAX_INCREMENTAL_SLOTS or len(request.candidates) > MAX_INCREMENTAL_CANDIDATES:
        raise IncrementalSolveError("search_bound_exceeded", "input exceeds the bounded oracle dimensions")

    baseline_ids = tuple(instance.instance_id for instance in request.baseline_instances)
    baseline_paths = tuple(instance.path for instance in request.baseline_instances)
    if len(set(baseline_ids)) != len(baseline_ids) or len(set(baseline_paths)) != len(baseline_paths):
        raise IncrementalSolveError("baseline_identity_duplicate", "baseline instance IDs and paths must be unique")
    baseline_by_id: dict[str, BaselineInstance] = {}
    baseline_by_path: dict[str, BaselineInstance] = {}
    for instance in request.baseline_instances:
        _stable(instance.instance_id, "baseline instance_id")
        _stable(instance.path, "baseline path")
        _stable(instance.item_id, "baseline item_id")
        if instance.recovery_rub is not None:
            _integer(instance.recovery_rub, "recovery_rub", 0, MAX_INT64)
        baseline_by_id[instance.instance_id] = instance
        baseline_by_path[instance.path] = instance

    candidate_ids = tuple(candidate.candidate_id for candidate in request.candidates)
    if len(set(candidate_ids)) != len(candidate_ids):
        raise IncrementalSolveError("candidate_duplicate", "candidate IDs must be unique")
    candidates_by_id = {candidate.candidate_id: candidate for candidate in request.candidates}
    known_item_ids = {candidate.item_id for candidate in request.candidates}
    for candidate in request.candidates:
        _validate_candidate(candidate, baseline_by_id, known_item_ids | {request.root_item_id})

    slot_paths = tuple(slot.path for slot in request.slots)
    if len(set(slot_paths)) != len(slot_paths):
        raise IncrementalSolveError("slot_duplicate", "slot paths must be unique")
    slots_by_path = {slot.path: slot for slot in request.slots}
    assignment_bound = 1
    for slot in request.slots:
        _stable(slot.path, "slot path")
        if not slot.candidate_ids or len(set(slot.candidate_ids)) != len(slot.candidate_ids):
            raise IncrementalSolveError("slot_candidates_invalid", "slot candidates must be nonempty and unique")
        if not set(slot.candidate_ids) <= set(candidates_by_id):
            raise IncrementalSolveError("slot_candidate_missing", "slot references an unknown candidate")
        if any(candidates_by_id[candidate_id].path != slot.path for candidate_id in slot.candidate_ids):
            raise IncrementalSolveError("candidate_path_mismatch", "candidate path must equal its slot path")
        if not isinstance(slot.required, bool):
            raise IncrementalSolveError("slot_required_invalid", "required must be boolean")
        _validate_slot_activation(slot, slots_by_path, candidates_by_id)
        assignment_bound *= len(slot.candidate_ids) + (0 if slot.required else 1)
        if assignment_bound > MAX_INCREMENTAL_COMPLETE_ASSIGNMENTS:
            raise IncrementalSolveError("search_bound_exceeded", "input exceeds the bounded oracle search space")

    capacity_ids = tuple(capacity.route_id for capacity in request.route_capacities)
    if len(set(capacity_ids)) != len(capacity_ids):
        raise IncrementalSolveError("route_capacity_duplicate", "route capacity IDs must be unique")
    capacities: dict[str, int] = {}
    for capacity in request.route_capacities:
        _stable(capacity.route_id, "route_id")
        _integer(capacity.maximum_units, "maximum_units", 0, MAX_INT64)
        capacities[capacity.route_id] = capacity.maximum_units

    locked_paths = _expanded_locked_paths(request, baseline_by_path)
    locked_instance_ids = frozenset(baseline_by_path[path].instance_id for path in locked_paths)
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
    if (
        request.minimum_recoil_percentage_milli is not None
        and request.maximum_recoil_percentage_milli is not None
        and request.minimum_recoil_percentage_milli > request.maximum_recoil_percentage_milli
    ):
        raise IncrementalSolveError("attribute_bounds_invalid", "minimum recoil exceeds maximum recoil")
    slots = tuple(sorted(request.slots, key=lambda slot: (_depth(slot.path), slot.path)))
    return _CheckedRequest(
        request, baseline_by_id, candidates_by_id, capacities, slots, locked_instance_ids, locked_paths
    )


def _validate_candidate(
    candidate: IncrementalCandidate,
    baseline_by_id: dict[str, BaselineInstance],
    known_item_ids: set[str],
) -> None:
    _stable(candidate.candidate_id, "candidate_id")
    _stable(candidate.path, "candidate path")
    _stable(candidate.item_id, "candidate item_id")
    _integer(candidate.ergonomics_milli, "candidate ergonomics_milli", -MAX_INT64, MAX_INT64)
    _integer(candidate.recoil_percentage_milli, "candidate recoil_percentage_milli", -MAX_INT64, MAX_INT64)
    if not isinstance(candidate.available, bool):
        raise IncrementalSolveError("candidate_availability_invalid", "available must be boolean")
    if len(set(candidate.conflicting_item_ids)) != len(candidate.conflicting_item_ids):
        raise IncrementalSolveError("candidate_conflicts_invalid", "candidate conflicts must be unique")
    for item_id in candidate.conflicting_item_ids:
        _stable(item_id, "conflicting item_id")
    if not set(candidate.conflicting_item_ids) <= known_item_ids:
        raise IncrementalSolveError("candidate_conflict_orphan", "candidate conflict references an unknown item")

    if candidate.reuse_instance_id is not None:
        instance = baseline_by_id.get(_stable(candidate.reuse_instance_id, "reuse_instance_id"))
        if instance is None or instance.item_id != candidate.item_id:
            raise IncrementalSolveError(
                "reuse_instance_invalid", "reused baseline instance is missing or has another item"
            )
        if (
            any(
                value is not None
                for value in (
                    candidate.purchase_cost_rub,
                    candidate.missing_price_reason,
                    candidate.route_id,
                    candidate.procurement_source_kind,
                )
            )
            or candidate.route_units != 0
        ):
            raise IncrementalSolveError(
                "reuse_procurement_conflict", "reused instances cannot contain procurement facts"
            )
        return

    if candidate.procurement_source_kind != "route":
        if candidate.procurement_source_kind == "default_preset":
            raise IncrementalSolveError(
                "joint_preset_source_forbidden",
                "ordinary incremental optimization cannot consume a joint default-preset source",
            )
        raise IncrementalSolveError("procurement_source_invalid", "new candidates require an independent route source")
    if candidate.route_id is None:
        raise IncrementalSolveError("route_missing", "new candidates require a route ID")
    _stable(candidate.route_id, "route_id")
    _integer(candidate.route_units, "route_units", 1, MAX_INT64)
    if candidate.purchase_cost_rub is None:
        if candidate.missing_price_reason is None:
            raise IncrementalSolveError("missing_price_reason_required", "unpriced purchase requires a reason")
        _stable(candidate.missing_price_reason, "missing_price_reason")
    else:
        _integer(candidate.purchase_cost_rub, "purchase_cost_rub", 0, MAX_INT64)
        if candidate.missing_price_reason is not None:
            raise IncrementalSolveError("purchase_price_conflict", "priced purchase cannot have a missing-price reason")


def _validate_slot_activation(
    slot: IncrementalSlot,
    slots_by_path: dict[str, IncrementalSlot],
    candidates_by_id: dict[str, IncrementalCandidate],
) -> None:
    if slot.active_when_path is not None and slot.active_when_candidate_id is None:
        raise IncrementalSolveError("slot_activation_invalid", "activation path requires an activation candidate")
    if slot.active_when_candidate_id is None:
        return
    candidate_id = _stable(slot.active_when_candidate_id, "active_when_candidate_id")
    if candidate_id not in candidates_by_id:
        raise IncrementalSolveError("slot_activation_candidate_missing", "activation candidate is unknown")
    parent_path = slot.active_when_path if slot.active_when_path is not None else slot.path.rpartition("/")[0]
    if parent_path not in slots_by_path or candidate_id not in slots_by_path[parent_path].candidate_ids:
        raise IncrementalSolveError(
            "slot_activation_parent_invalid", "activation candidate is not selectable at parent"
        )
    if _depth(parent_path) >= _depth(slot.path):
        raise IncrementalSolveError("slot_activation_depth_invalid", "activation parent must be shallower")


def _expanded_locked_paths(
    request: IncrementalSolveRequest,
    baseline_by_path: dict[str, BaselineInstance],
) -> tuple[str, ...]:
    requested = (*request.locked_paths, *request.locked_subtree_paths)
    if len(set(requested)) != len(requested):
        raise IncrementalSolveError("locked_path_duplicate", "locked paths must be unique")
    for path in requested:
        _stable(path, "locked path")
        if path not in baseline_by_path:
            raise IncrementalSolveError("locked_path_missing", "locked path is absent from the baseline")
    expanded: set[str] = set()
    for path in request.locked_paths:
        expanded.add(path)
        expanded.update(candidate for candidate in baseline_by_path if path.startswith(f"{candidate}/"))
    for path in request.locked_subtree_paths:
        expanded.add(path)
        expanded.update(
            candidate
            for candidate in baseline_by_path
            if path.startswith(f"{candidate}/") or candidate.startswith(f"{path}/")
        )
    return tuple(sorted(expanded))


def _unselectable_locked_paths(checked: _CheckedRequest) -> tuple[str, ...]:
    candidates = tuple(checked.candidates_by_id.values())
    missing: list[str] = []
    for path in checked.locked_paths:
        instance = next(value for value in checked.baseline_by_id.values() if value.path == path)
        if not any(
            candidate.path == path
            and candidate.reuse_instance_id == instance.instance_id
            and candidate.available
            and candidate.item_id not in checked.request.disabled_item_ids
            for candidate in candidates
        ):
            missing.append(path)
    return tuple(missing)


def _slot_is_active(slot: IncrementalSlot, selected: dict[str, str]) -> bool:
    if slot.active_when_candidate_id is None:
        return True
    parent_path = slot.active_when_path if slot.active_when_path is not None else slot.path.rpartition("/")[0]
    return selected.get(parent_path) == slot.active_when_candidate_id


def _candidate_structure_key(candidate: IncrementalCandidate) -> tuple[str, str, str, str, str]:
    return (
        candidate.path,
        candidate.item_id,
        candidate.reuse_instance_id or "",
        candidate.route_id or "",
        candidate.candidate_id,
    )


def _infeasible(evaluated: int, diagnostics: tuple[str, ...]) -> IncrementalSolution:
    return IncrementalSolution(
        IncrementalSolveStatus.INFEASIBLE,
        (),
        (),
        (),
        (),
        (),
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        (),
        (),
        tuple(sorted(diagnostics)),
        evaluated,
        True,
    )


def _multiply_divide(left: int, right: int, divisor: int) -> int:
    product = left * right
    if product % divisor:
        raise IncrementalSolveError("score_scale_invalid", "scaled score multiplication must divide exactly")
    return _integer(product // divisor, "weighted_recoil", -MAX_INT64, MAX_INT64)


def _add(left: int, right: int, code: str) -> int:
    result = left + right
    if result > MAX_INT64:
        raise IncrementalSolveError(code, "integer expression exceeds the supported range")
    return result


def _add_signed(left: int, right: int, code: str) -> int:
    result = left + right
    if not -MAX_INT64 <= result <= MAX_INT64:
        raise IncrementalSolveError(code, "signed integer expression exceeds the supported range")
    return result


def _signed_subtract(left: int, right: int, code: str) -> int:
    return _add_signed(left, -right, code)


def _integer(value: object, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise IncrementalSolveError("integer_invalid", f"{field} is outside its integer range")
    return value


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise IncrementalSolveError("stable_id_invalid", f"{field} must be a trimmed nonempty string")
    return value


def _depth(path: str) -> int:
    return path.count("/")


__all__ = [
    "MAX_INCREMENTAL_CANDIDATES",
    "MAX_INCREMENTAL_COMPLETE_ASSIGNMENTS",
    "MAX_INCREMENTAL_SLOTS",
    "BaselineInstance",
    "IncrementalCandidate",
    "IncrementalRouteCapacity",
    "IncrementalSlot",
    "IncrementalSolution",
    "IncrementalSolveError",
    "IncrementalSolveRequest",
    "IncrementalSolveStatus",
    "solve_incremental",
]
