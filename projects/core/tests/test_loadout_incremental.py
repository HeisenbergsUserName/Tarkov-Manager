from __future__ import annotations

import json
from pathlib import Path

import pytest

from tarkov_optimizer_cli.loadout_incremental import (
    MAX_RUB,
    IncrementalCostError,
    PurchaseInstance,
    RemovedInstanceRecovery,
    allocate_removed_recovery,
    calculate_incremental_cost,
)

GOLDEN = Path(__file__).resolve().parents[3] / "docs" / "development" / "golden"


def _flea_fixture() -> tuple[RemovedInstanceRecovery, ...]:
    payload = json.loads((GOLDEN / "m3-flea-recovery-allocation.json").read_text(encoding="utf-8"))
    return tuple(
        RemovedInstanceRecovery(
            row["instance_id"],
            row["path"],
            row["item_id"],
            row["trader_rub"],
            row["flea_gross_rub"],
            row["flea_fee_rub"],
            row["eligible"],
            row.get("ineligible_reason"),
        )
        for row in payload["removed_instances"]
    )


@pytest.mark.parametrize(
    ("limit", "flea_ids", "trader_ids", "used", "total"),
    [
        (1, ("r-b",), ("r-a", "r-c", "r-d", "r-e"), 1, 66_000),
        (2, ("r-b", "r-a"), ("r-c", "r-d", "r-e"), 2, 74_000),
        (4, ("r-b", "r-a"), ("r-c", "r-d", "r-e"), 2, 74_000),
    ],
)
def test_flea_recovery_golden_uses_only_positive_advantage(
    limit: int, flea_ids: tuple[str, ...], trader_ids: tuple[str, ...], used: int, total: int
) -> None:
    result = allocate_removed_recovery(_flea_fixture(), flea_resale_item_limit=limit)

    assert result.flea_instance_ids == flea_ids
    assert tuple(sorted(result.trader_instance_ids)) == trader_ids
    assert result.used_flea_slots == used
    assert result.recovery_net_rub == total
    reasons = {row.instance_id: row.reason for row in result.allocations}
    assert reasons["r-c"] == "flea_not_better"
    assert reasons["r-d"] == "no_flea"
    assert reasons["r-e"] == "robust_24h_confidence_below_high"


def test_equal_advantage_uses_net_recovery_then_stable_path() -> None:
    result = allocate_removed_recovery(_flea_fixture(), flea_resale_item_limit=1)
    assert result.flea_instance_ids == ("r-b",)


def test_incremental_net_budget_golden_excludes_initial_preset_value() -> None:
    purchases = (
        PurchaseInstance("new-stock", "root/stock", "stock-new", 60_000),
        PurchaseInstance("new-laser", "root/handguard/laser", "laser-new", 30_000),
    )
    removed = (
        RemovedInstanceRecovery("old-stock", "root/stock", "stock-old", 20_000),
        RemovedInstanceRecovery("old-grip", "root/grip", "grip-old", 10_000),
        RemovedInstanceRecovery("old-adapter", "root/adapter", "adapter-missing-quote", None),
    )

    exact = calculate_incremental_cost(purchases, removed, budget_max_rub=60_000)
    one_less = calculate_incremental_cost(purchases, removed, budget_max_rub=59_999)

    assert exact.incremental_purchase_rub == 90_000
    assert exact.removed_recovery_net_rub == 30_000
    assert exact.net_upgrade_rub == 60_000
    assert exact.budget_satisfied is True
    assert one_less.budget_satisfied is False
    assert exact.warnings == ("missing_recovery_quote:old-adapter",)


def test_missing_purchase_stays_unknown_and_negative_net_upgrade_is_preserved() -> None:
    missing = calculate_incremental_cost(
        (PurchaseInstance("new", "root/new", "new", None, "route_unavailable"),),
        (),
        budget_max_rub=10,
    )
    negative = calculate_incremental_cost(
        (PurchaseInstance("new", "root/new", "new", 10),),
        (RemovedInstanceRecovery("old", "root/old", "old", 20),),
        budget_max_rub=0,
    )

    assert missing.incremental_purchase_rub is None
    assert missing.net_upgrade_rub is None
    assert missing.budget_satisfied is None
    assert missing.procurement_complete is False
    assert negative.net_upgrade_rub == -10
    assert negative.budget_satisfied is True


@pytest.mark.parametrize(
    ("action", "code"),
    [
        (
            lambda: calculate_incremental_cost(
                (PurchaseInstance("x", "p", "i", None),),
                (),
            ),
            "purchase_missing_reason_required",
        ),
        (
            lambda: calculate_incremental_cost(
                (PurchaseInstance("x", "p", "i", 1, "missing"),),
                (),
            ),
            "purchase_reason_conflict",
        ),
        (
            lambda: allocate_removed_recovery((RemovedInstanceRecovery("x", "p", "i", 1, flea_gross_rub=2),)),
            "flea_evidence_incomplete",
        ),
        (
            lambda: allocate_removed_recovery(
                (
                    RemovedInstanceRecovery("x", "p", "i", 1),
                    RemovedInstanceRecovery("x", "p2", "i2", 1),
                )
            ),
            "recovery_instance_duplicate",
        ),
        (
            lambda: calculate_incremental_cost(
                (
                    PurchaseInstance("x", "p", "i", MAX_RUB),
                    PurchaseInstance("y", "q", "j", 1),
                ),
                (),
            ),
            "rub_overflow",
        ),
    ],
)
def test_incremental_evidence_and_integer_failures_are_explicit(action: object, code: str) -> None:
    with pytest.raises(IncrementalCostError) as error:
        action()  # type: ignore[operator]
    assert error.value.code == code
