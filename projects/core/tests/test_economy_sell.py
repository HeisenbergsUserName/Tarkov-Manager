from __future__ import annotations

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from tarkov_optimizer_cli import economy_sell
from tarkov_optimizer_cli.economy_sell import (
    FLEA_FEE_FORMULA_VERSION,
    TraderSellOffer,
    calculate_flea_fee,
    calculate_flea_profit,
    calculate_trader_profit,
)


@pytest.mark.parametrize(
    ("count", "require_all", "sell_price", "expected_gross", "expected_fee"),
    (
        (1, False, 25, 25, 2),
        (5, False, 25, 125, 8),
        (2, True, 50, 50, 3),
    ),
)
def test_fee_uses_count_offer_basis_and_half_up_rounding(
    count: int,
    require_all: bool,
    sell_price: int,
    expected_gross: int,
    expected_fee: int,
) -> None:
    # With equal appraised and offered value both exponents are zero.  The
    # independent arithmetic is (value * .03 + value * .03) * Q.
    result = calculate_flea_fee(25, sell_price, count=count, require_all=require_all)

    assert result.available is True
    assert result.gross_rub == expected_gross
    assert result.fee_rub == expected_fee
    assert result.formula_version == FLEA_FEE_FORMULA_VERSION == 1
    assert result.require_all is require_all


def test_fee_applies_intelligence_center_three_discount_before_rounding() -> None:
    # 25 * 3% * 2 = 1.5; a 30% reduction gives 1.05, which rounds to 1.
    result = calculate_flea_fee(25, 25, intelligence_center_level=3)

    assert result.fee_rub == 1
    assert result.discount_rate == Decimal("0.30")


@pytest.mark.parametrize(
    ("center", "management", "discount", "fee"),
    [
        (0, 0, "0", 600),
        (1, 51, "0", 600),
        (2, 50, "0", 600),
        (3, 0, "0.30", 420),
        (3, 1, "0.303", 418),
        (3, 25, "0.375", 375),
        (3, 50, "0.45", 330),
        (3, 51, "0.45", 330),
    ],
)
def test_intelligence_discount_caps_management_at_fifty(center: int, management: int, discount: str, fee: int) -> None:
    result = calculate_flea_fee(10000, 10000, intelligence_center_level=center, hideout_management_level=management)
    assert result.discount_rate == Decimal(discount)
    assert result.fee_rub == fee


def test_fee_v1_uses_documented_ratio_exponents() -> None:
    # Hand-calculated from v1: raw fee is 10.742254..., hence 11 half-up.
    assert calculate_flea_fee(100, 200).fee_rub == 11
    assert calculate_flea_fee(200, 100).fee_rub == 11


def test_flea_profit_reports_gross_fee_net_profit_and_rate() -> None:
    result = calculate_flea_profit(
        base_price_rub=100,
        sell_price_rub=100,
        acquisition_cost_rub=400,
        count=5,
    )

    assert result.available is True
    assert result.gross_rub == 500
    assert result.fee_rub == 30
    assert result.net_rub == 470
    assert result.profit_rub == 70
    assert result.profit_rate == Decimal("0.175")
    assert result.profit_rate_reason is None
    assert result.missing == ()


def test_zero_acquisition_cost_has_defined_null_profit_rate() -> None:
    result = calculate_flea_profit(100, 100, 0)

    assert result.available is True
    assert result.profit_rub == 94
    assert result.profit_rate is None
    assert result.profit_rate_reason == "zero_acquisition_cost"


@pytest.mark.parametrize(
    ("base", "sell", "cost", "missing_field"),
    (
        (None, 100, 50, "base_price_rub"),
        (100, None, 50, "sell_price_rub"),
        (100, 100, None, "acquisition_cost_rub"),
        (0, 100, 50, "base_price_rub"),
        (100, 0, 50, "sell_price_rub"),
    ),
)
def test_missing_profit_inputs_are_structured_and_never_replaced_with_zero(
    base: int | None,
    sell: int | None,
    cost: int | None,
    missing_field: str,
) -> None:
    result = calculate_flea_profit(base, sell, cost)

    assert result.available is False
    assert missing_field in {missing.field for missing in result.missing}
    assert result.profit_rub is None
    if missing_field in {"base_price_rub", "sell_price_rub"}:
        assert result.fee_rub is None
        assert "fee_rub" in {missing.field for missing in result.missing}


def test_trader_profit_selects_highest_legal_rub_offer_deterministically() -> None:
    offers = (
        TraderSellOffer("z-tie", "therapist", 70, 1, "USD"),
        TraderSellOffer("low", "mechanic", 60, 60, "RUB"),
        TraderSellOffer("a-tie", "ragman", 70, 70, "RUB"),
        TraderSellOffer("illegal", "fence", 999, 999, "RUB", legal=False),
    )

    result = calculate_trader_profit(offers, quantity=2, acquisition_cost_rub=100)

    assert result.available is True
    assert result.selected_offer is not None
    assert result.selected_offer.offer_id == "a-tie"
    assert result.gross_rub == 140
    assert result.profit_rub == 40
    assert result.profit_rate == Decimal("0.4")


def test_trader_profit_preserves_missing_semantics() -> None:
    no_price = TraderSellOffer("missing", "mechanic", None, None, "RUB", missing_reason="price_missing")

    result = calculate_trader_profit((no_price,), quantity=1, acquisition_cost_rub=None)

    assert result.available is False
    assert result.gross_rub is None
    assert result.profit_rub is None
    assert {missing.field for missing in result.missing} == {
        "acquisition_cost_rub",
        "trader_sell_price_rub",
    }


def test_domain_dtos_are_frozen() -> None:
    fee = calculate_flea_fee(100, 100)
    flea_profit = calculate_flea_profit(100, 100, 50)
    offer = TraderSellOffer("offer", "trader", 10, 10, "RUB")
    trader_profit = calculate_trader_profit((offer,), quantity=1, acquisition_cost_rub=5)

    with pytest.raises(FrozenInstanceError):
        fee.fee_rub = 0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        flea_profit.profit_rub = 0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        offer.price_rub = 0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        trader_profit.profit_rub = 0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    (
        ({"count": True}, "count"),
        ({"count": 0}, "count"),
        ({"count": 10_001}, "count"),
        ({"base_price_rub": -1}, "base_price_rub"),
        ({"sell_price_rub": 9_223_372_036_854_775_808}, "sell_price_rub"),
    ),
)
def test_fee_rejects_invalid_present_values(kwargs: dict[str, object], message: str) -> None:
    values: dict[str, object] = {"base_price_rub": 100, "sell_price_rub": 100}
    values.update(kwargs)
    with pytest.raises(ValueError, match=message):
        calculate_flea_fee(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    (
        ({"require_all": 1}, "require_all"),
        ({"intelligence_center_level": True}, "intelligence_center_level"),
        ({"intelligence_center_level": -1}, "intelligence_center_level"),
        ({"intelligence_center_level": 4}, "intelligence_center_level"),
        ({"hideout_management_level": False}, "hideout_management_level"),
        ({"hideout_management_level": -1}, "hideout_management_level"),
        ({"hideout_management_level": 52}, "hideout_management_level"),
        ({"hideout_management_level": 1.5}, "hideout_management_level"),
    ),
)
def test_fee_rejects_invalid_switches_and_levels(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        calculate_flea_fee(100, 100, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("args", "message"),
    (
        (("offer", "trader", None, None, "RUB"), "requires missing_reason"),
        (("offer", "trader", 10, 10, "RUB", True, "unexpected"), "mutually exclusive"),
        (("offer", "trader", 10, 10, "RUB", 1), "legal must be bool"),
        ((" offer", "trader", 10, 10, "RUB"), "offer_id"),
        (("offer", "", 10, 10, "RUB"), "trader_id"),
        (("offer", "trader", 10, 10, " RUB"), "currency"),
    ),
)
def test_trader_offer_rejects_ambiguous_or_inconsistent_facts(
    args: tuple[object, ...],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        TraderSellOffer(*args)  # type: ignore[arg-type]


def test_trader_profit_rejects_non_offer_records() -> None:
    with pytest.raises(ValueError, match="TraderSellOffer"):
        calculate_trader_profit((object(),), quantity=1, acquisition_cost_rub=1)  # type: ignore[arg-type]


def test_gross_overflow_is_rejected_before_fee_calculation() -> None:
    with pytest.raises(ValueError, match="gross_rub exceeds"):
        calculate_flea_fee(1, 9_223_372_036_854_775_807, count=2)


def test_formula_fee_overflow_is_rejected() -> None:
    with pytest.raises(ValueError, match="fee_rub exceeds"):
        calculate_flea_fee(9_223_372_036_854_775_807, 1)


def test_private_defensive_guards_fail_closed_for_impossible_internal_states() -> None:
    missing_offer = TraderSellOffer(
        "missing",
        "trader",
        None,
        None,
        "RUB",
        missing_reason="price_missing",
    )
    with pytest.raises(ValueError, match="requires price_rub"):
        economy_sell._priced_offer_sort_key(missing_offer)
    with pytest.raises(ValueError, match="signed 64-bit"):
        economy_sell._checked_signed_subtract(
            -9_223_372_036_854_775_807,
            1,
            "test_result",
        )
