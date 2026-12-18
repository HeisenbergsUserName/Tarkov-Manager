"""Pure instance-level purchase and recovery accounting for M3 incremental loadouts."""

from __future__ import annotations

from dataclasses import dataclass

MAX_RUB = 9_223_372_036_854_775_807


class IncrementalCostError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class PurchaseInstance:
    instance_id: str
    path: str
    item_id: str
    complete_cost_rub: int | None
    missing_reason: str | None = None


@dataclass(frozen=True, slots=True)
class RemovedInstanceRecovery:
    instance_id: str
    path: str
    item_id: str
    trader_rub: int | None
    flea_gross_rub: int | None = None
    flea_fee_rub: int | None = None
    flea_eligible: bool = False
    flea_ineligible_reason: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryAllocation:
    instance_id: str
    path: str
    item_id: str
    source: str
    recovery_rub: int
    advantage_rub: int | None
    consumes_flea_slot: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class RecoveryAllocationResult:
    allocations: tuple[RecoveryAllocation, ...]
    flea_instance_ids: tuple[str, ...]
    trader_instance_ids: tuple[str, ...]
    used_flea_slots: int
    recovery_net_rub: int
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IncrementalCostResult:
    incremental_purchase_rub: int | None
    removed_recovery_net_rub: int
    net_upgrade_rub: int | None
    budget_max_rub: int | None
    budget_satisfied: bool | None
    procurement_complete: bool
    missing_purchase_instance_ids: tuple[str, ...]
    warnings: tuple[str, ...]
    recovery: RecoveryAllocationResult


def allocate_removed_recovery(
    removed: tuple[RemovedInstanceRecovery, ...], *, flea_resale_item_limit: int = 0
) -> RecoveryAllocationResult:
    limit = _integer(flea_resale_item_limit, "flea_resale_item_limit", 0, 2_147_483_647)
    checked = tuple(_recovery(value) for value in removed)
    if len({value.instance_id for value in checked}) != len(checked):
        raise IncrementalCostError("recovery_instance_duplicate", "removed instance ids must be unique")
    eligible: list[tuple[int, int, str, str, str]] = []
    for value in checked:
        trader = value.trader_rub or 0
        if value.flea_gross_rub is None:
            continue
        assert value.flea_fee_rub is not None
        candidate_net = value.flea_gross_rub - value.flea_fee_rub
        candidate_advantage = candidate_net - trader
        if value.flea_eligible and candidate_advantage > 0:
            eligible.append((-candidate_advantage, -candidate_net, value.path, value.item_id, value.instance_id))
    selected_order = tuple(row[-1] for row in sorted(eligible)[:limit])
    selected = set(selected_order)
    allocations: list[RecoveryAllocation] = []
    warnings: set[str] = set()
    total = 0
    for value in sorted(checked, key=lambda row: (row.path, row.item_id, row.instance_id)):
        trader = value.trader_rub or 0
        if value.trader_rub is None:
            warnings.add(f"missing_recovery_quote:{value.instance_id}")
        flea_net = (
            None
            if value.flea_gross_rub is None
            else value.flea_gross_rub - (value.flea_fee_rub if value.flea_fee_rub is not None else 0)
        )
        advantage = None if flea_net is None else flea_net - trader
        if value.instance_id in selected:
            assert flea_net is not None
            source, recovery, consumes, reason = "flea", flea_net, True, None
        else:
            source, recovery, consumes = "trader", trader, False
            if flea_net is None:
                reason = "flea_evidence_missing"
            elif not value.flea_eligible:
                reason = value.flea_ineligible_reason
            elif advantage is not None and advantage <= 0:
                reason = "flea_not_better"
            elif limit == 0:
                reason = "flea_limit_zero"
            else:
                reason = "flea_limit_exhausted"
        total = _add_rub(total, recovery)
        allocations.append(
            RecoveryAllocation(
                value.instance_id,
                value.path,
                value.item_id,
                source,
                recovery,
                advantage,
                consumes,
                reason,
            )
        )
    return RecoveryAllocationResult(
        tuple(allocations),
        selected_order,
        tuple(value.instance_id for value in allocations if value.source == "trader"),
        len(selected),
        total,
        tuple(sorted(warnings)),
    )


def calculate_incremental_cost(
    purchases: tuple[PurchaseInstance, ...],
    removed: tuple[RemovedInstanceRecovery, ...],
    *,
    flea_resale_item_limit: int = 0,
    budget_max_rub: int | None = None,
) -> IncrementalCostResult:
    checked_purchases = tuple(_purchase(value) for value in purchases)
    if len({value.instance_id for value in checked_purchases}) != len(checked_purchases):
        raise IncrementalCostError("purchase_instance_duplicate", "purchase instance ids must be unique")
    if budget_max_rub is not None:
        _integer(budget_max_rub, "budget_max_rub", 0, MAX_RUB)
    missing = tuple(sorted(value.instance_id for value in checked_purchases if value.complete_cost_rub is None))
    recovery = allocate_removed_recovery(removed, flea_resale_item_limit=flea_resale_item_limit)
    warnings = set(recovery.warnings)
    warnings.update(f"missing_purchase_route:{instance_id}" for instance_id in missing)
    if missing:
        purchase_total = None
        net = None
        satisfied = None
    else:
        purchase_total = 0
        for value in checked_purchases:
            assert value.complete_cost_rub is not None
            purchase_total = _add_rub(purchase_total, value.complete_cost_rub)
        net = purchase_total - recovery.recovery_net_rub
        satisfied = budget_max_rub is None or net <= budget_max_rub
    return IncrementalCostResult(
        purchase_total,
        recovery.recovery_net_rub,
        net,
        budget_max_rub,
        satisfied,
        not missing,
        missing,
        tuple(sorted(warnings)),
        recovery,
    )


def _purchase(value: PurchaseInstance) -> PurchaseInstance:
    instance_id = _stable(value.instance_id, "instance_id")
    path = _stable(value.path, "path")
    item_id = _stable(value.item_id, "item_id")
    if value.complete_cost_rub is None:
        if value.missing_reason is None:
            raise IncrementalCostError("purchase_missing_reason_required", "missing purchase cost needs a reason")
        reason = _stable(value.missing_reason, "missing_reason")
    else:
        _integer(value.complete_cost_rub, "complete_cost_rub", 0, MAX_RUB)
        if value.missing_reason is not None:
            raise IncrementalCostError("purchase_reason_conflict", "priced purchase cannot have a missing reason")
        reason = None
    return PurchaseInstance(instance_id, path, item_id, value.complete_cost_rub, reason)


def _recovery(value: RemovedInstanceRecovery) -> RemovedInstanceRecovery:
    instance_id = _stable(value.instance_id, "instance_id")
    path = _stable(value.path, "path")
    item_id = _stable(value.item_id, "item_id")
    if value.trader_rub is not None:
        _integer(value.trader_rub, "trader_rub", 0, MAX_RUB)
    flea_values = (value.flea_gross_rub, value.flea_fee_rub)
    if (flea_values[0] is None) != (flea_values[1] is None):
        raise IncrementalCostError("flea_evidence_incomplete", "flea gross and fee must both exist or both be absent")
    if value.flea_gross_rub is not None:
        _integer(value.flea_gross_rub, "flea_gross_rub", 0, MAX_RUB)
        assert value.flea_fee_rub is not None
        _integer(value.flea_fee_rub, "flea_fee_rub", 0, value.flea_gross_rub)
    if not isinstance(value.flea_eligible, bool):
        raise IncrementalCostError("flea_eligibility_invalid", "flea eligibility must be boolean")
    if value.flea_eligible:
        if value.flea_gross_rub is None or value.flea_ineligible_reason is not None:
            raise IncrementalCostError("flea_eligibility_conflict", "eligible flea evidence must be complete")
        reason = None
    else:
        reason = None if value.flea_ineligible_reason is None else _stable(value.flea_ineligible_reason, "reason")
    return RemovedInstanceRecovery(
        instance_id,
        path,
        item_id,
        value.trader_rub,
        value.flea_gross_rub,
        value.flea_fee_rub,
        value.flea_eligible,
        reason,
    )


def _add_rub(left: int, right: int) -> int:
    result = left + right
    if result > MAX_RUB:
        raise IncrementalCostError("rub_overflow", "RUB total exceeds signed 64-bit range")
    return result


def _integer(value: object, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise IncrementalCostError("integer_invalid", f"{field} is outside its integer range")
    return value


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise IncrementalCostError("stable_id_invalid", f"{field} must be a trimmed nonempty string")
    return value
