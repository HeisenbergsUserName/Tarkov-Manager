from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from tarkov_optimizer_cli.economy_sell import calculate_flea_fee


def _fixture() -> dict[str, Any]:
    path = Path(__file__).parent / "golden" / "m4-market-intelligence.json"
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def test_hand_derived_cash_fee_is_rounded_per_unit_before_batch_multiplication() -> None:
    case = _fixture()["cashPriceGap"]
    expected = case["expected"]
    unit = calculate_flea_fee(case["basePriceRUB"], case["sellUnitRUB"], count=1, require_all=False)
    assert unit.available and unit.fee_rub == expected["unitFeeRUB"]
    fee = cast(int, unit.fee_rub) * case["quantity"]
    assert fee == expected["feeRUB"]
    assert case["acquisitionUnitRUB"] * case["quantity"] == expected["acquisitionCostRUB"]


def test_hand_derived_barter_cost_and_fee_use_whole_batches() -> None:
    case = _fixture()["barterPriceGap"]
    expected = case["expected"]
    cost = sum(row["quantityPerBatch"] * case["batchCount"] * row["unitPriceRUB"] for row in case["inputs"])
    unit = calculate_flea_fee(case["basePriceRUB"], case["sellUnitRUB"], count=1, require_all=False)
    assert unit.fee_rub == expected["unitFeeRUB"]
    batch_fee = cast(int, unit.fee_rub) * case["outputPerBatch"]
    assert batch_fee * case["batchCount"] == expected["feeRUB"]
    assert cost == expected["acquisitionCostRUB"]
