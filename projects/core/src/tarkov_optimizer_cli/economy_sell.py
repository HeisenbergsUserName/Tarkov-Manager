"""Pure sale-fee and profit calculations for Economy snapshots.

The module has no storage or network dependencies.  Missing source facts are
returned as structured values; invalid facts that are present are rejected.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

MAX_RUB = 9_223_372_036_854_775_807
MAX_QUANTITY = 10_000
FLEA_FEE_FORMULA_VERSION = 1
FLEA_FEE_SOURCE_URL = "https://escapefromtarkov.fandom.com/wiki/Trading"

_TAX_RATE = Decimal("0.03")
_INTELLIGENCE_CENTER_THREE_DISCOUNT = Decimal("0.30")
_POWER_ADJUSTMENT = Decimal("1.08")
_FOUR = Decimal(4)


@dataclass(frozen=True, slots=True, order=True)
class MissingValue:
    """A stable explanation for a value that cannot be calculated."""

    field: str
    reason: str


@dataclass(frozen=True, slots=True)
class FleaFeeResult:
    available: bool
    fee_rub: int | None
    gross_rub: int | None
    base_price_rub: int | None
    sell_price_rub: int | None
    count: int
    require_all: bool
    tax_rate: Decimal
    discount_rate: Decimal
    formula_version: int
    source_url: str
    missing: tuple[MissingValue, ...] = ()


@dataclass(frozen=True, slots=True)
class FleaProfitResult:
    available: bool
    gross_rub: int | None
    fee_rub: int | None
    net_rub: int | None
    acquisition_cost_rub: int | None
    profit_rub: int | None
    profit_rate: Decimal | None
    profit_rate_reason: str | None
    fee: FleaFeeResult
    missing: tuple[MissingValue, ...] = ()


@dataclass(frozen=True, slots=True)
class TraderSellOffer:
    """One normalized trader recovery quote.

    ``price_rub`` is authoritative for comparison.  ``original_price`` and
    ``currency`` are retained only for explanation.
    """

    offer_id: str
    trader_id: str
    price_rub: int | None
    original_price: int | None
    currency: str
    legal: bool = True
    missing_reason: str | None = None

    def __post_init__(self) -> None:
        _validate_id(self.offer_id, "offer_id")
        _validate_id(self.trader_id, "trader_id")
        _validate_id(self.currency, "currency")
        if not isinstance(self.legal, bool):
            raise ValueError("legal must be bool")
        if self.price_rub is None:
            if self.missing_reason is None:
                raise ValueError("price_rub=None requires missing_reason")
            _validate_id(self.missing_reason, "missing_reason")
        else:
            _validate_rub(self.price_rub, "price_rub")
            if self.missing_reason is not None:
                raise ValueError("price_rub and missing_reason are mutually exclusive")
        if self.original_price is not None:
            _validate_rub(self.original_price, "original_price")


@dataclass(frozen=True, slots=True)
class TraderProfitResult:
    available: bool
    selected_offer: TraderSellOffer | None
    quantity: int
    gross_rub: int | None
    acquisition_cost_rub: int | None
    profit_rub: int | None
    profit_rate: Decimal | None
    profit_rate_reason: str | None
    missing: tuple[MissingValue, ...] = ()


def flea_fee_discount(intelligence_center_level: int, hideout_management_level: int) -> Decimal:
    """Only Intelligence Center 3 grants a fee reduction. Elite shares level 50's multiplier."""
    for name, value, maximum in (
        ("intelligence_center_level", intelligence_center_level, 3),
        ("hideout_management_level", hideout_management_level, 51),
    ):
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f"{name} must be an integer from 0 to {maximum}")
    if intelligence_center_level != 3:
        return Decimal(0)
    return _INTELLIGENCE_CENTER_THREE_DISCOUNT * (100 + min(hideout_management_level, 50)) / 100


def calculate_flea_fee(
    base_price_rub: int | None,
    sell_price_rub: int | None,
    *,
    count: int = 1,
    require_all: bool = False,
    intelligence_center_level: int = 0,
    hideout_management_level: int = 0,
) -> FleaFeeResult:
    """Calculate flea fee formula v1 with explicit offer-count semantics."""
    quantity = _validate_quantity(count)
    if not isinstance(require_all, bool):
        raise ValueError("require_all must be bool")
    discount = flea_fee_discount(intelligence_center_level, hideout_management_level)
    base = _validate_optional_rub(base_price_rub, "base_price_rub")
    sell = _validate_optional_rub(sell_price_rub, "sell_price_rub")

    missing: list[MissingValue] = []
    if base is None:
        missing.append(MissingValue("base_price_rub", "missing"))
    elif base == 0:
        missing.append(MissingValue("base_price_rub", "nonpositive_for_fee_formula"))
    if sell is None:
        missing.append(MissingValue("sell_price_rub", "missing"))
    elif sell == 0:
        missing.append(MissingValue("sell_price_rub", "nonpositive_for_fee_formula"))

    gross = sell if require_all else (_checked_multiply(sell, quantity, "gross_rub") if sell is not None else None)
    if base is None or sell is None or base == 0 or sell == 0:
        missing.append(MissingValue("fee_rub", "fee_inputs_unavailable"))
        return FleaFeeResult(
            available=False,
            fee_rub=None,
            gross_rub=gross,
            base_price_rub=base,
            sell_price_rub=sell,
            count=quantity,
            require_all=require_all,
            tax_rate=_TAX_RATE,
            discount_rate=discount,
            formula_version=FLEA_FEE_FORMULA_VERSION,
            source_url=FLEA_FEE_SOURCE_URL,
            missing=tuple(sorted(missing)),
        )

    if require_all:
        appraised_value = _checked_multiply(base, quantity, "appraised_stack_value_rub")
        offered_value = sell
        offer_quantity = 1
    else:
        appraised_value = base
        offered_value = sell
        offer_quantity = quantity

    with localcontext() as context:
        context.prec = 50
        appraised = Decimal(appraised_value)
        offered = Decimal(offered_value)
        p_offer = (appraised / offered).log10()
        p_requirement = (offered / appraised).log10()
        if offered < appraised:
            p_offer = _positive_power(p_offer, _POWER_ADJUSTMENT)
        else:
            p_requirement = _positive_power(p_requirement, _POWER_ADJUSTMENT)
        raw = (
            (
                appraised * _TAX_RATE * _decimal_power(_FOUR, p_offer)
                + offered * _TAX_RATE * _decimal_power(_FOUR, p_requirement)
            )
            * Decimal(offer_quantity)
            * (Decimal(1) - discount)
        )
        rounded = int(raw.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if rounded > MAX_RUB:
        raise ValueError("fee_rub exceeds signed 64-bit RUB range")
    return FleaFeeResult(
        available=True,
        fee_rub=rounded,
        gross_rub=gross,
        base_price_rub=base,
        sell_price_rub=sell,
        count=quantity,
        require_all=require_all,
        tax_rate=_TAX_RATE,
        discount_rate=discount,
        formula_version=FLEA_FEE_FORMULA_VERSION,
        source_url=FLEA_FEE_SOURCE_URL,
    )


def calculate_flea_profit(
    base_price_rub: int | None,
    sell_price_rub: int | None,
    acquisition_cost_rub: int | None,
    *,
    count: int = 1,
    require_all: bool = False,
    intelligence_center_level: int = 0,
    hideout_management_level: int = 0,
) -> FleaProfitResult:
    """Return gross, fee, net and repurchase-cost profit as one frozen quote."""
    acquisition = _validate_optional_rub(acquisition_cost_rub, "acquisition_cost_rub")
    fee = calculate_flea_fee(
        base_price_rub,
        sell_price_rub,
        count=count,
        require_all=require_all,
        intelligence_center_level=intelligence_center_level,
        hideout_management_level=hideout_management_level,
    )
    missing = list(fee.missing)
    if acquisition is None:
        missing.append(MissingValue("acquisition_cost_rub", "missing"))
    net = _checked_signed_subtract(fee.gross_rub, fee.fee_rub, "net_rub")
    profit = _checked_signed_subtract(net, acquisition, "profit_rub")
    rate, rate_reason = _profit_rate(profit, acquisition)
    return FleaProfitResult(
        available=profit is not None,
        gross_rub=fee.gross_rub,
        fee_rub=fee.fee_rub,
        net_rub=net,
        acquisition_cost_rub=acquisition,
        profit_rub=profit,
        profit_rate=rate,
        profit_rate_reason=rate_reason,
        fee=fee,
        missing=tuple(sorted(set(missing))),
    )


def best_trader_offer(offers: Iterable[TraderSellOffer]) -> TraderSellOffer | None:
    """Select a legal recovery quote without evaluating a purchase or sale."""
    normalized = tuple(offers)
    if any(not isinstance(offer, TraderSellOffer) for offer in normalized):
        raise ValueError("offers must contain TraderSellOffer values")
    candidates = (offer for offer in normalized if offer.legal and offer.price_rub is not None)
    return min(candidates, key=_priced_offer_sort_key, default=None)


def calculate_trader_profit(
    offers: Iterable[TraderSellOffer],
    *,
    quantity: int,
    acquisition_cost_rub: int | None,
) -> TraderProfitResult:
    """Select the highest legal RUB recovery quote and calculate total profit."""
    count = _validate_quantity(quantity)
    acquisition = _validate_optional_rub(acquisition_cost_rub, "acquisition_cost_rub")
    selected = best_trader_offer(offers)
    missing: list[MissingValue] = []
    if selected is None:
        missing.append(MissingValue("trader_sell_price_rub", "no_legal_price"))
    if acquisition is None:
        missing.append(MissingValue("acquisition_cost_rub", "missing"))
    selected_price = selected.price_rub if selected is not None else None
    gross = _checked_multiply(selected_price, count, "trader_gross_rub") if selected_price is not None else None
    profit = _checked_signed_subtract(gross, acquisition, "trader_profit_rub")
    rate, rate_reason = _profit_rate(profit, acquisition)
    return TraderProfitResult(
        available=profit is not None,
        selected_offer=selected,
        quantity=count,
        gross_rub=gross,
        acquisition_cost_rub=acquisition,
        profit_rub=profit,
        profit_rate=rate,
        profit_rate_reason=rate_reason,
        missing=tuple(sorted(missing)),
    )


def _positive_power(value: Decimal, power: Decimal) -> Decimal:
    if value == 0:
        return Decimal(0)
    return (value.ln() * power).exp()


def _priced_offer_sort_key(offer: TraderSellOffer) -> tuple[int, str, str]:
    if offer.price_rub is None:  # Defensive: callers filter missing quotes.
        raise ValueError("priced offer key requires price_rub")
    return -offer.price_rub, offer.offer_id, offer.trader_id


def _decimal_power(base: Decimal, exponent: Decimal) -> Decimal:
    return (base.ln() * exponent).exp()


def _profit_rate(profit: int | None, acquisition: int | None) -> tuple[Decimal | None, str | None]:
    if profit is None or acquisition is None:
        return None, "profit_unavailable"
    if acquisition == 0:
        return None, "zero_acquisition_cost"
    with localcontext() as context:
        context.prec = 28
        return Decimal(profit) / Decimal(acquisition), None


def _validate_quantity(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_QUANTITY:
        raise ValueError(f"count must be an integer from 1 through {MAX_QUANTITY}")
    return value


def _validate_optional_rub(value: object, field_name: str) -> int | None:
    if value is None:
        return None
    return _validate_rub(value, field_name)


def _validate_rub(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_RUB:
        raise ValueError(f"{field_name} must be an integer from 0 through {MAX_RUB}")
    return value


def _validate_id(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field_name} must be a non-empty, trimmed string")
    return value


def _checked_multiply(left: int, right: int, field_name: str) -> int:
    result = left * right
    if result > MAX_RUB:
        raise ValueError(f"{field_name} exceeds signed 64-bit RUB range")
    return result


def _checked_signed_subtract(left: int | None, right: int | None, field_name: str) -> int | None:
    if left is None or right is None:
        return None
    result = left - right
    if not -MAX_RUB <= result <= MAX_RUB:
        raise ValueError(f"{field_name} exceeds signed 64-bit RUB range")
    return result
