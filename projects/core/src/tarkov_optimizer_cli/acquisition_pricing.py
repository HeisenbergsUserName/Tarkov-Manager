"""Deterministic flea price-mode selection for acquisition and sale views."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Literal

PriceMode = Literal["smart", "composite", "avg24h", "last_low"]

_GAP_THRESHOLDS = {"pve": Decimal("0.45"), "pvp": Decimal("0.35"), "pvps": Decimal("0.37")}
_DEPTH_P90 = {"pve": 31, "pvp": 18, "pvps": 25}


@dataclass(frozen=True, slots=True)
class SelectedFleaPrice:
    price_rub: int | None
    mode: PriceMode
    significant: bool
    reasons: tuple[str, ...] = ()


def select_flea_price(
    mode: str,
    price_mode: PriceMode,
    *,
    last_low_price_rub: int | None,
    avg_24h_price_rub: int | None,
    offer_count: int | None,
) -> SelectedFleaPrice:
    if mode not in _GAP_THRESHOLDS:
        raise ValueError("mode must be pve, pvp, or pvps")
    if price_mode not in {"smart", "composite", "avg24h", "last_low"}:
        raise ValueError("unsupported price mode")
    last_low = _positive_optional(last_low_price_rub, "last_low_price_rub")
    average = _positive_optional(avg_24h_price_rub, "avg_24h_price_rub")
    if offer_count is not None and (
        isinstance(offer_count, bool) or not isinstance(offer_count, int) or offer_count < 0
    ):
        raise ValueError("offer_count must be a nonnegative integer or None")
    if last_low is None and average is None:
        return SelectedFleaPrice(None, price_mode, False, ("flea_prices_missing",))
    if last_low is None:
        return SelectedFleaPrice(average, price_mode, False, ("single_price_fallback", "last_low_missing"))
    if average is None:
        return SelectedFleaPrice(last_low, price_mode, False, ("single_price_fallback", "avg24h_missing"))

    gap = abs(Decimal(last_low) / Decimal(average) - Decimal(1))
    significant = gap >= _GAP_THRESHOLDS[mode] and abs(last_low - average) >= 1_000
    if price_mode == "smart":
        return SelectedFleaPrice(last_low if significant else average, price_mode, significant)
    if price_mode == "avg24h":
        return SelectedFleaPrice(average, price_mode, significant)
    if price_mode == "last_low":
        return SelectedFleaPrice(last_low, price_mode, significant)

    count = offer_count or 0
    if count == 0:
        spot_weight = Decimal(0)
    else:
        with localcontext() as context:
            context.prec = 40
            depth_ratio = Decimal(1 + count).ln() / Decimal(1 + _DEPTH_P90[mode]).ln()
        spot_weight = Decimal("0.25") + Decimal("0.50") * min(Decimal(1), depth_ratio)
    if significant and count > 0:
        spot_weight = max(spot_weight, Decimal("0.75"))
    selected = (Decimal(average) * (Decimal(1) - spot_weight) + Decimal(last_low) * spot_weight).quantize(
        Decimal(1), rounding=ROUND_HALF_UP
    )
    return SelectedFleaPrice(int(selected), price_mode, significant)


def _positive_optional(value: int | None, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer or None")
    return value
