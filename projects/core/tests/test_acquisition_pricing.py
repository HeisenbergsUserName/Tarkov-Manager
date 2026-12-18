from __future__ import annotations

import pytest

from tarkov_optimizer_cli.acquisition_pricing import PriceMode, select_flea_price


def test_smart_uses_average_normally_and_spot_for_signed_significant_gap() -> None:
    normal = select_flea_price("pve", "smart", last_low_price_rub=120_000, avg_24h_price_rub=100_000, offer_count=10)
    significant = select_flea_price(
        "pve", "smart", last_low_price_rub=150_000, avg_24h_price_rub=100_000, offer_count=10
    )
    assert (normal.price_rub, normal.significant) == (100_000, False)
    assert (significant.price_rub, significant.significant) == (150_000, True)


def test_composite_depth_weights_and_rounds_half_up() -> None:
    no_depth = select_flea_price("pve", "composite", last_low_price_rub=101, avg_24h_price_rub=100, offer_count=0)
    full_depth = select_flea_price("pve", "composite", last_low_price_rub=102, avg_24h_price_rub=100, offer_count=31)
    assert no_depth.price_rub == 100
    assert full_depth.price_rub == 102


@pytest.mark.parametrize(
    ("price_mode", "expected"),
    [("avg24h", 100), ("last_low", 200)],
)
def test_manual_modes_and_single_price_fallback(price_mode: PriceMode, expected: int) -> None:
    selected = select_flea_price("pvp", price_mode, last_low_price_rub=200, avg_24h_price_rub=100, offer_count=None)
    fallback = select_flea_price("pvp", price_mode, last_low_price_rub=None, avg_24h_price_rub=100, offer_count=None)
    assert selected.price_rub == expected
    assert fallback.price_rub == 100
    assert "single_price_fallback" in fallback.reasons


def test_missing_and_invalid_values_fail_closed() -> None:
    assert (
        select_flea_price("pvps", "smart", last_low_price_rub=None, avg_24h_price_rub=None, offer_count=0).price_rub
        is None
    )
    with pytest.raises(ValueError):
        select_flea_price("pve", "smart", last_low_price_rub=0, avg_24h_price_rub=1, offer_count=1)
