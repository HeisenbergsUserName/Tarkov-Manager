"""Single-mode Market Radar and two-view price-gap services."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, cast

from tarkov_optimizer_cli.economy import (
    BARTER_DEPTHS,
    DEFAULT_BARTER_DEPTH,
    AvailabilityMode,
    BarterOffer,
    GameMode,
    PlayerProfile,
    RouteCandidate,
    SourcePolicy,
    TraderCashOffer,
    ceil_batches,
    direct_unit_prices,
    resolve_acquisition,
    validate_rub,
)
from tarkov_optimizer_cli.economy_evidence import PublishedPriceHistoryPoint
from tarkov_optimizer_cli.economy_sell import TraderSellOffer, best_trader_offer, calculate_flea_fee, flea_fee_discount
from tarkov_optimizer_cli.market_contracts import (
    FIXED_MODES,
    ConfidenceLevel,
    MarketAnalysis,
    MarketConfidence,
    MarketFilters,
    MarketItemFact,
    MarketModeSnapshot,
    MarketPriceBasis,
    MarketWindow,
)
from tarkov_optimizer_cli.market_repository import MarketSnapshotPort
from tarkov_optimizer_cli.market_statistics import (
    aligned_window,
    confidence_rank,
    history_confidence,
    sale_unit_price,
    snapshot_confidence,
    summarize_history,
)

type AvailabilityBasis = Literal["player", "theoretical"]
type PriceGapView = Literal["quote_resale", "flea_to_trader"]


@dataclass(frozen=True, slots=True)
class RadarRequest:
    mode: GameMode
    basis: MarketPriceBasis = "last_low"
    history_days: int = 7
    analysis_end_utc: str | None = None
    filters: MarketFilters = field(default_factory=MarketFilters)
    sort_by: Literal["price", "offer_count", "confidence", "item_id"] = "price"
    profile_revision_id: str | None = None
    profile_id: str | None = None
    gap: PriceGapRequest | None = None

    def __post_init__(self) -> None:
        _request_common(self.mode, self.basis, self.history_days, self.analysis_end_utc, self.filters)
        if self.gap is not None and (self.gap.mode, self.gap.profile_id, self.gap.profile_revision_id) != (
            self.mode,
            self.profile_id,
            self.profile_revision_id,
        ):
            raise ValueError("radar and gap must use the same mode and profile")
        if self.sort_by not in {"price", "offer_count", "confidence", "item_id"}:
            raise ValueError("unsupported radar sort")
        _profile_selectors(self.profile_revision_id, self.profile_id)


@dataclass(frozen=True, slots=True)
class PriceGapRequest:
    mode: GameMode
    view: PriceGapView = "quote_resale"
    quantity: int = 1
    flea_price_basis: Literal["last_low", "avg24h"] = "last_low"
    availability_basis: AvailabilityBasis = "player"
    source_policy: SourcePolicy = "mixed"
    max_depth: int = DEFAULT_BARTER_DEPTH
    intelligence_center_level: int = 0
    hideout_management_level: int = 0
    filters: MarketFilters = field(default_factory=MarketFilters)
    profile_revision_id: str | None = None
    profile_id: str | None = None
    sale_price_basis: Literal["last_low", "robust_history"] = "last_low"
    history_days: int = 7
    analysis_end_utc: str | None = None

    def __post_init__(self) -> None:
        _request_common(self.mode, self.sale_price_basis, self.history_days, self.analysis_end_utc, self.filters)
        if self.sale_price_basis not in {"last_low", "robust_history"}:
            raise ValueError("unsupported sale price basis")
        if self.view not in {"quote_resale", "flea_to_trader"}:
            raise ValueError("unsupported price-gap view")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or not 1 <= self.quantity <= 10_000:
            raise ValueError("quantity must be from 1 through 10000")
        if self.flea_price_basis not in {"last_low", "avg24h"}:
            raise ValueError("unsupported flea price basis")
        if self.availability_basis not in {"player", "theoretical"}:
            raise ValueError("unsupported availability basis")
        if self.source_policy not in {"mixed", "flea", "trader"}:
            raise ValueError("unsupported source policy")
        if type(self.max_depth) is not int or self.max_depth not in BARTER_DEPTHS:
            raise ValueError("max_depth must be from 0 through 3")
        flea_fee_discount(self.intelligence_center_level, self.hideout_management_level)
        _profile_selectors(self.profile_revision_id, self.profile_id)


class MarketIntelligenceService:
    def __init__(self, snapshots: MarketSnapshotPort) -> None:
        self._snapshots = snapshots

    def radar(self, request: RadarRequest) -> MarketAnalysis:
        depth = request.gap.max_depth if request.gap else DEFAULT_BARTER_DEPTH
        snapshot = self._snapshots.load(
            request.mode,
            profile_revision_id=request.profile_revision_id,
            profile_id=request.profile_id,
            price_mode=request.gap.flea_price_basis if request.gap else _repository_price_mode(request.basis),
            # The reference price depth does not limit the list of published offers.
            max_depth=max(1, depth) if request.gap else depth,
        )
        if request.gap:
            snapshot = _recent_market(snapshot, request.gap.flea_price_basis)
        start, end = _window(request.analysis_end_utc, request.history_days)
        rows = _radar_rows(snapshot, request, start, end, depth)
        if request.gap is not None:
            rows = _attach_quotes(snapshot, rows, request.gap)
        rows = tuple(sorted(rows, key=lambda row: _radar_sort_key(row, request.sort_by)))
        if request.gap:
            for row in rows:
                del row["confidence"]
        payload = {
            "mode": request.mode,
            "sourceUTC": snapshot.source_utc,
            "window": {"startUTC": start, "endUTC": end, "historyDays": request.history_days},
            "rows": list(rows),
            "rowCount": len(rows),
        }
        return MarketAnalysis(
            "market_radar",
            "complete",
            _radar_request_dict(request, end),
            (snapshot.context,),
            payload,
        )

    def price_gap(self, request: PriceGapRequest) -> MarketAnalysis:
        snapshot = self._snapshots.load(
            request.mode,
            profile_revision_id=request.profile_revision_id,
            profile_id=request.profile_id,
            price_mode=request.flea_price_basis,
            max_depth=request.max_depth,
        )
        start, end = _window(request.analysis_end_utc, request.history_days)
        if request.view == "quote_resale":
            rows = _quote_resale_rows(snapshot, request, _sale_prices(snapshot, request, start, end))
        else:
            rows = _flea_to_trader_rows(snapshot, request)
        rows = tuple(row for row in rows if _price_gap_filter(row, request.filters))
        rows = tuple(sorted(rows, key=_price_gap_sort_key))
        payload = {
            "mode": request.mode,
            "view": request.view,
            "sourceUTC": snapshot.source_utc,
            "rows": list(rows),
            "rowCount": len(rows),
            "deduplicationKey": [
                "itemId",
                "view",
                "acquisitionRouteIdentity",
                "batchCount",
                "sellDestinationIdentity",
                "economyGeneration",
                "profileRevision",
            ],
        }
        return MarketAnalysis(
            "market_price_gap",
            "complete",
            _price_gap_request_dict(request, end),
            (snapshot.context,),
            payload,
        )


def history_window(
    points: tuple[PublishedPriceHistoryPoint, ...], source_utc: str, start: str, end: str
) -> MarketWindow:
    """One numerical contract for real-time and precomputed public summaries."""
    summary = summarize_history(points, analysis_start_utc=start, analysis_end_utc=end)
    latest = max((p.observed_at for p in points if p.unit_price_rub is not None), default=None)
    recent_end = datetime.fromisoformat(source_utc.replace("Z", "+00:00"))
    start_48 = recent_end - timedelta(hours=48)
    start_24 = recent_end - timedelta(hours=24)
    recent = []
    prices_24h = []
    for point in points:
        if point.source != "flea" or point.unit_price_rub is None:
            continue
        observed = datetime.fromisoformat(point.observed_at.replace("Z", "+00:00"))
        if start_48 <= observed <= recent_end:
            recent.append((point.observed_at, point.unit_price_rub))
            if observed >= start_24:
                prices_24h.append(point.unit_price_rub)
    change: str | None = None
    if len(recent) >= 2:
        recent.sort(key=lambda pair: pair[0])
        first, last = recent[0][1], recent[-1][1]
        if first > 0:
            change = _decimal((Decimal(last - first) / Decimal(first)) * Decimal(100))
    return MarketWindow(summary, latest, min(prices_24h, default=None), max(prices_24h, default=None), change)


def _read_window(snapshot: MarketModeSnapshot, item: MarketItemFact, start: str, end: str) -> MarketWindow:
    if snapshot.window_reader is not None:
        return snapshot.window_reader(snapshot.mode, item.item_id, start, end)
    points = item.history
    if snapshot.history_reader is not None:
        recent = datetime.fromisoformat(snapshot.source_utc) - timedelta(hours=48)
        since = min(recent, datetime.fromisoformat(start)).isoformat()
        points = snapshot.history_reader(snapshot.mode, item.item_id, since)
    return history_window(points, snapshot.source_utc, start, end)


def _radar_rows(
    snapshot: MarketModeSnapshot,
    request: RadarRequest,
    start: str,
    end: str,
    depth: int,
) -> tuple[dict[str, object], ...]:
    basis, filters, gap = request.basis, request.filters, request.gap
    flea_ids = {q.item_id for q in snapshot.graph.flea_quotes} if gap else None
    p90 = _offer_p90(snapshot.items)
    cash_prices: dict[str, int] = {}
    for offer in snapshot.graph.trader_cash_offers:
        if offer.unit_price_rub is not None:
            price_rub = offer.unit_price_rub
            cash_prices[offer.item_id] = min(cash_prices.get(offer.item_id, price_rub), price_rub)
    rows: list[dict[str, object]] = []
    for item in snapshot.items:
        if filters.query and filters.query not in item.search_text:
            continue
        if filters.category_ids and not set(filters.category_ids).intersection(item.category_ids):
            continue
        window = _read_window(snapshot, item, start, end)
        history = window.summary
        if basis == "robust_history":
            price = history.robust_center_price_rub if history.basis_usable else None
            confidence = history_confidence(history, latest_history_utc=window.latest)
            missing_reason = history.missing_reason
        elif basis == "acquisition_cost":
            selected = resolve_acquisition(
                snapshot.graph, item.item_id, 1, player_profile=snapshot.profile, max_depth=depth
            )
            price = selected.best.cost_rub if selected.best.eligible_for_minimum else None
            confidence = snapshot_confidence(
                item,
                source_utc=snapshot.source_utc,
                analysis_end_utc=end,
                per_mode_offer_p90=p90,
                basis="avg24h",
            )
            missing_reason = None if price is not None else "acquisition_route_unavailable"
        else:
            price = item.last_low_price_rub
            confidence = snapshot_confidence(
                item,
                source_utc=snapshot.source_utc,
                analysis_end_utc=end,
                per_mode_offer_p90=p90,
                basis=basis,
            )
            missing_reason = (item.flea_missing_reason or "last_low_missing") if price is None else None
        if not _item_filter(item, price, confidence.level, filters, flea_ids):
            continue
        row = _market_row(
            item,
            snapshot.mode,
            price,
            missing_reason,
            confidence.to_dict() if gap is None else {"level": confidence.level},
            window,
            cash_prices.get(item.item_id),
            snapshot.profile,
            snapshot.source_utc,
        )
        if gap and gap.view == "quote_resale":
            sale = sale_unit_price(gap.sale_price_basis, item.last_low_price_rub, history, no_flea=item.no_flea)
            row["salePriceRUB"] = sale
            trader = row["bestTraderSalePriceRUB"]
            row["recommendedExit"] = "trader" if trader else None
            if sale is not None:
                fee = calculate_flea_fee(
                    item.base_price_rub,
                    sale,
                    intelligence_center_level=gap.intelligence_center_level,
                    hideout_management_level=gap.hideout_management_level,
                ).fee_rub
                if fee is not None and (not isinstance(trader, int) or sale - fee >= trader):
                    row["recommendedExit"] = "flea"
        rows.append(row)
    return tuple(rows)


def _sale_prices(snapshot: MarketModeSnapshot, request: PriceGapRequest, start: str, end: str) -> dict[str, int | None]:
    prices = {}
    for item in snapshot.items:
        history = (
            _read_window(snapshot, item, start, end).summary if request.sale_price_basis == "robust_history" else None
        )
        prices[item.item_id] = sale_unit_price(
            request.sale_price_basis, item.last_low_price_rub, history, no_flea=item.no_flea
        )
    return prices


def _recent_market(snapshot: MarketModeSnapshot, price_basis: str) -> MarketModeSnapshot:
    """Gate purchases, including recursive reference costs, on actual flea observations."""
    end = datetime.fromisoformat(snapshot.source_utc)
    start = end - timedelta(days=7)
    recent: dict[str, int] = {}
    for item in snapshot.items:
        if item.no_flea:
            continue
        for point in reversed(item.history):
            if (
                point.source == "flea"
                and point.unit_price_rub
                and start <= datetime.fromisoformat(point.observed_at) <= end
            ):
                recent[item.item_id] = point.unit_price_rub
                break
    quotes = tuple(
        replace(
            q,
            last_low_price_rub=recent[q.item_id],
            unit_price_rub=(q.avg_24h_price_rub if price_basis == "avg24h" else None) or recent[q.item_id],
            missing_reason=None,
        )
        for q in snapshot.graph.flea_quotes
        if q.item_id in recent and not q.no_flea
    )
    return replace(snapshot, graph=replace(snapshot.graph, flea_quotes=quotes))


def _merchant_terms(offer: TraderCashOffer | BarterOffer) -> dict[str, object]:
    return {
        "quoteId": offer.route_id,
        "traderId": offer.trader_id,
        "requiredTraderLevel": offer.required_trader_level,
        "taskUnlockId": offer.task_unlock_id,
        "buyLimit": offer.buy_limit,
    }


def _attach_quotes(
    snapshot: MarketModeSnapshot, rows: tuple[dict[str, object], ...], request: PriceGapRequest
) -> tuple[dict[str, object], ...]:
    """Quotes are independent of the sale view. Compare exits just once per product."""
    by_item: dict[str, list[dict[str, object]]] = {str(row["itemId"]): [] for row in rows}
    direct: dict[str, int] = {}
    flea: dict[str, int] = {}
    for quote in snapshot.graph.flea_quotes:
        unit = quote.avg_24h_price_rub if request.flea_price_basis == "avg24h" else quote.last_low_price_rub
        unit = unit or quote.last_low_price_rub
        if unit is None:
            continue
        flea[quote.item_id] = unit
        if request.source_policy != "trader":
            direct[quote.item_id] = unit
        if quote.item_id in by_item:
            by_item[quote.item_id].append(
                {
                    "routeType": "flea",
                    "quoteId": quote.route_id,
                    "acquisitionCostRUB": validate_rub(unit * request.quantity),
                }
            )
    for cash in snapshot.graph.trader_cash_offers:
        price = cash.unit_price_rub
        if price is None or cash.buy_limit == 0:
            continue
        if request.source_policy != "flea" and not _offer_unavailability_reasons(
            cash, quantity=1, availability_basis=request.availability_basis, profile=snapshot.profile
        ):
            direct[cash.item_id] = min(price, direct.get(cash.item_id, price))
        if cash.item_id in by_item:
            by_item[cash.item_id].append(
                {
                    **_merchant_terms(cash),
                    "routeType": "trader_cash",
                    "acquisitionCostRUB": validate_rub(price * request.quantity),
                }
            )
    for offer in snapshot.graph.barters:
        if offer.output_item_id not in by_item or offer.buy_limit == 0:
            continue
        batches = ceil_batches(request.quantity, offer.output_quantity)
        inputs = []
        total = 0
        complete = True
        for part in offer.requirements:
            quantity = part.quantity * batches
            unit = direct.get(part.item_id)
            inputs.append({"itemId": part.item_id, "quantity": quantity, "expectedUnitPriceRUB": unit})
            if unit is None:
                complete = False
            else:
                total += unit * quantity
        by_item[offer.output_item_id].append(
            {
                **_merchant_terms(offer),
                "routeType": "barter",
                "batchCount": batches,
                "inputs": inputs,
                "acquisitionCostRUB": validate_rub(total) if complete else 0,
                "estimateComplete": complete,
            }
        )
    for row in rows:
        key = str(row["itemId"])
        routes = by_item[key]
        routes.sort(key=lambda q: (cast(int, q["acquisitionCostRUB"]), str(q["quoteId"])))
        row["routes"] = routes
        if request.view == "flea_to_trader":
            row["recommendedExit"] = "trader" if row["bestTraderSalePriceRUB"] and key in flea else None
    return rows


def _quote_resale_rows(
    snapshot: MarketModeSnapshot, request: PriceGapRequest, prices: dict[str, int | None]
) -> tuple[dict[str, object], ...]:
    items = snapshot.item_map
    rows: list[dict[str, object]] = []
    for cash_offer in snapshot.graph.trader_cash_offers:
        fact = items.get(cash_offer.item_id)
        if fact is None or fact.item_id not in prices:
            continue
        reasons = _offer_unavailability_reasons(
            cash_offer,
            quantity=request.quantity,
            availability_basis=request.availability_basis,
            profile=snapshot.profile,
        )
        if cash_offer.unit_price_rub is None:
            reasons += (cash_offer.missing_reason or "quote_unavailable",)
        cost = (
            None
            if reasons or cash_offer.unit_price_rub is None
            else validate_rub(cash_offer.unit_price_rub * request.quantity)
        )
        rows.append(
            _price_gap_row(
                snapshot,
                request,
                fact,
                cash_offer.route_id,
                "trader_cash",
                request.quantity,
                cost,
                (),
                flea_price=prices[fact.item_id],
                acquisition_reasons=tuple(sorted(set(reasons))),
                trader_id=cash_offer.trader_id,
            )
        )
    direct_prices = direct_unit_prices(snapshot.graph) if request.max_depth else {}
    for barter_offer in snapshot.graph.barters if request.max_depth else ():
        fact = items.get(barter_offer.output_item_id)
        if fact is None or fact.item_id not in prices:
            continue
        batch_count = ceil_batches(request.quantity, barter_offer.output_quantity)
        cost, inputs, reasons = _barter_cost(snapshot, request, barter_offer, batch_count, direct_prices)
        reasons += _offer_unavailability_reasons(
            barter_offer,
            quantity=batch_count,
            availability_basis=request.availability_basis,
            profile=snapshot.profile,
        )
        reasons = tuple(sorted(set(reasons)))
        if reasons:
            cost = None
        rows.append(
            _price_gap_row(
                snapshot,
                request,
                fact,
                barter_offer.route_id,
                "barter",
                batch_count,
                cost,
                inputs,
                flea_price=prices[fact.item_id],
                acquisition_reasons=reasons,
                trader_id=barter_offer.trader_id,
                barter_id=barter_offer.route_id,
                units_per_batch=barter_offer.output_quantity,
            )
        )
    return tuple(rows)


def _flea_to_trader_rows(snapshot: MarketModeSnapshot, request: PriceGapRequest) -> tuple[dict[str, object], ...]:
    rows: list[dict[str, object]] = []
    p90 = _offer_p90(snapshot.items)
    for fact in snapshot.items:
        flea_price = fact.last_low_price_rub if request.flea_price_basis == "last_low" else fact.avg_24h_price_rub
        acquisition = None if flea_price is None or fact.no_flea else validate_rub(flea_price * request.quantity)
        if acquisition is None and not fact.trader_sell_offers:
            continue
        trader = best_trader_offer(fact.trader_sell_offers) if acquisition is not None else None
        missing = []
        if acquisition is None:
            missing.append("acquisition_cost_missing")
        elif trader is None:
            missing.append("no_legal_price")
        confidence = snapshot_confidence(
            fact,
            source_utc=snapshot.source_utc,
            analysis_end_utc=snapshot.source_utc,
            per_mode_offer_p90=p90,
            basis=request.flea_price_basis,
        )
        rows.append(
            {
                "itemId": fact.item_id,
                "view": "flea_to_trader",
                "routeType": "flea",
                "acquisitionRouteIdentity": f"flea:{fact.item_id}:{request.flea_price_basis}",
                "quoteId": f"flea:{fact.item_id}:{request.flea_price_basis}",
                "traderId": None,
                "barterId": None,
                "batchCount": request.quantity,
                "acquisitionCostRUB": acquisition,
                "inputs": [],
                "fleaSale": None,
                "traderResale": _trader_exit_dict(trader),
                "recommendedExit": "trader" if trader else None,
                "sellDestinationIdentity": trader.trader_id if trader else "trader_unavailable",
                "evidenceRouteIds": [f"flea:{fact.item_id}:{request.flea_price_basis}"],
                "sourceUTC": snapshot.source_utc,
                "availabilityBasis": request.availability_basis,
                "missingReasons": missing,
                "names": dict(fact.names),
                "categoryIds": list(fact.category_ids),
                "offerCount": fact.offer_count,
                "confidence": confidence.to_dict(),
                "noFlea": fact.no_flea,
                "fleaPriceRUB": flea_price,
            }
        )
    return tuple(rows)


def _barter_cost(
    snapshot: MarketModeSnapshot,
    request: PriceGapRequest,
    offer: BarterOffer,
    batch_count: int,
    direct_prices: dict[str, int],
) -> tuple[int | None, tuple[dict[str, object], ...], tuple[str, ...]]:
    total = 0
    inputs: list[dict[str, object]] = []
    reasons: set[str] = set()
    availability_mode: AvailabilityMode = "player" if request.availability_basis == "player" else "ignore_unlocks"
    for requirement in offer.requirements:
        quantity = requirement.quantity * batch_count
        selection = resolve_acquisition(
            snapshot.graph,
            requirement.item_id,
            quantity,
            source_policy=request.source_policy,
            availability_mode=availability_mode,
            player_profile=snapshot.profile,
            # The displayed offer already consumes one exchange on each ingredient path.
            max_depth=request.max_depth - 1,
        )
        route = selection.best
        if not route.eligible_for_minimum or route.cost_rub is None:
            reasons.update(route.missing_reasons or ("barter_input_unavailable",))
        else:
            total = validate_rub(total + route.cost_rub)
        inputs.append(
            {
                "itemId": requirement.item_id,
                "quantity": quantity,
                "expectedUnitPriceRUB": direct_prices.get(requirement.item_id),
                "route": _route_dict(route),
            }
        )
    return (None if reasons else total), tuple(inputs), tuple(sorted(reasons))


def _price_gap_row(
    snapshot: MarketModeSnapshot,
    request: PriceGapRequest,
    fact: MarketItemFact,
    route_id: str,
    route_type: str,
    batch_count: int,
    acquisition_cost: int | None,
    inputs: tuple[dict[str, object], ...],
    *,
    flea_price: int | None,
    acquisition_reasons: tuple[str, ...] = (),
    trader_id: str | None = None,
    barter_id: str | None = None,
    units_per_batch: int = 1,
) -> dict[str, object]:
    trader = best_trader_offer(fact.trader_sell_offers) if acquisition_cost is not None else None
    flea_exit = None
    recommended = "trader" if trader else None
    destination = trader.trader_id if trader else "unavailable"
    if flea_price is not None and acquisition_cost is not None:
        fee = calculate_flea_fee(
            fact.base_price_rub,
            flea_price,
            intelligence_center_level=request.intelligence_center_level,
            hideout_management_level=request.hideout_management_level,
        )
        if fee.available and fee.fee_rub is not None:
            batch_fee = validate_rub(fee.fee_rub * units_per_batch)
            flea_exit = {
                "available": True,
                "unitFeeRUB": fee.fee_rub,
                "feeRUB": validate_rub(batch_fee * batch_count),
                "formulaVersion": fee.formula_version,
                "priceBasis": request.sale_price_basis,
            }
            # Compare unit quotes directly. Ties favor the flea market.
            if trader is None or flea_price >= cast(int, trader.price_rub) + fee.fee_rub:
                recommended = destination = "flea"
    confidence = _acquisition_confidence(acquisition_cost, acquisition_reasons)
    missing = set(acquisition_reasons)
    if flea_exit is None:
        missing.add("flea_exit_unavailable")
    if trader is None:
        missing.add("trader_exit_unavailable")
    return {
        "itemId": fact.item_id,
        "view": "quote_resale",
        "routeType": route_type,
        "acquisitionRouteIdentity": route_id,
        "quoteId": route_id,
        "traderId": trader_id,
        "barterId": barter_id,
        "batchCount": batch_count,
        "acquisitionCostRUB": acquisition_cost,
        "inputs": list(inputs),
        "fleaSale": flea_exit,
        "traderResale": _trader_exit_dict(trader),
        "recommendedExit": recommended,
        "sellDestinationIdentity": destination,
        "evidenceRouteIds": [route_id],
        "sourceUTC": snapshot.source_utc,
        "availabilityBasis": request.availability_basis,
        "missingReasons": sorted(missing),
        "names": dict(fact.names),
        "categoryIds": list(fact.category_ids),
        "offerCount": fact.offer_count,
        "confidence": confidence.to_dict(),
        "noFlea": fact.no_flea,
        "fleaPriceRUB": flea_price,
    }


def _offer_unavailability_reasons(
    offer: TraderCashOffer | BarterOffer,
    *,
    quantity: int,
    availability_basis: AvailabilityBasis,
    profile: PlayerProfile | None,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if offer.buy_limit is not None and quantity > offer.buy_limit:
        reasons.append("capacity_insufficient")
    if availability_basis == "theoretical" or profile is None:
        return tuple(reasons)
    actual_level = profile.trader_level(offer.trader_id)
    if (
        actual_level is not None
        and offer.required_trader_level is not None
        and actual_level < offer.required_trader_level
    ):
        reasons.append("trader_level_locked")
    if offer.task_unlock_id is not None and offer.task_unlock_id in profile.incomplete_task_ids:
        reasons.append("task_locked")
    if offer.allowed_editions and profile.edition is not None and profile.edition not in offer.allowed_editions:
        reasons.append("edition_locked")
    return tuple(reasons)


def _acquisition_confidence(cost_rub: int | None, reasons: tuple[str, ...]) -> MarketConfidence:
    if cost_rub is None:
        return MarketConfidence(None, "unavailable", reasons=tuple(sorted(set(reasons))) or ("route_unavailable",))
    return MarketConfidence(
        Decimal(100),
        "very_high",
        (("snapshotFreshness", Decimal(70)), ("routeCompleteness", Decimal(30))),
    )


def _trader_exit_dict(offer: TraderSellOffer | None) -> dict[str, object] | None:
    if offer is None:
        return None
    return {
        "available": True,
        "destination": {
            "traderId": offer.trader_id,
            "offerId": offer.offer_id,
            "unitRevenueRUB": offer.price_rub,
        },
    }


def _market_row(
    item: MarketItemFact,
    mode: GameMode,
    price: int | None,
    missing_reason: str | None,
    confidence: dict[str, object],
    history: MarketWindow,
    cash_price: int | None,
    profile: PlayerProfile | None,
    source_utc: str,
) -> dict[str, object]:
    return {
        "itemId": item.item_id,
        "mode": mode,
        "names": dict(item.names),
        "categoryIds": list(item.category_ids),
        "priceRUB": price,
        "offerCount": item.offer_count,
        "noFlea": item.no_flea,
        "missingReason": missing_reason,
        "confidence": confidence,
        "history": history.summary.to_dict(),
        **_snapshot_metrics(item, cash_price, profile, source_utc, history),
    }


def _snapshot_metrics(
    item: MarketItemFact,
    cash_price: int | None,
    profile: PlayerProfile | None,
    source_utc: str,
    history: MarketWindow,
) -> dict[str, object]:
    trader_sale = tuple(
        offer.price_rub for offer in item.trader_sell_offers if offer.legal and offer.price_rub is not None
    )
    return {
        "lastLowPriceRUB": item.last_low_price_rub,
        "avg24hPriceRUB": item.avg_24h_price_rub,
        "low24hPriceRUB": history.low_24h,
        "high24hPriceRUB": history.high_24h,
        "changeLast48hPercent": history.change_48h,
        "lastOfferCount": item.offer_count,
        "bestTraderAcquisitionPriceRUB": cash_price,
        "bestTraderSalePriceRUB": max(trader_sale) if trader_sale else None,
        "noFlea": item.no_flea,
        "minPlayerLevel": item.min_player_level,
        "fleaAccess": _flea_access(item, profile),
        "sourceUTC": source_utc,
    }


def _flea_access(item: MarketItemFact, profile: PlayerProfile | None) -> str:
    if item.no_flea:
        return "prohibited"
    if item.flea_missing_reason == "flea_record_missing":
        return "missing"
    if profile is None:
        return "unknown"
    if profile.allow_flea is False:
        return "locked"
    if item.min_player_level is not None:
        if profile.level is None:
            return "unknown"
        if profile.level < item.min_player_level:
            return "locked"
    return "accessible" if profile.allow_flea is True else "unknown"


def _item_filter(
    item: MarketItemFact,
    price: int | None,
    confidence: ConfidenceLevel,
    filters: MarketFilters,
    flea_ids: set[str] | None,
) -> bool:
    if filters.min_price_rub is not None and (price is None or price < filters.min_price_rub):
        return False
    if filters.min_offer_count > 0 and (item.offer_count is None or item.offer_count < filters.min_offer_count):
        return False
    has_quote = (
        item.item_id in flea_ids
        if flea_ids is not None
        else item.last_low_price_rub is not None or item.avg_24h_price_rub is not None
    )
    if filters.flea_state == "available" and (item.no_flea or not has_quote):
        return False
    if filters.flea_state == "no_flea" and not item.no_flea:
        return False
    if filters.flea_state == "missing" and (item.no_flea or has_quote):
        return False
    if confidence == "unavailable":
        if filters.min_confidence not in {"unavailable", "very_low"}:
            return False
    elif confidence_rank(confidence) < confidence_rank(filters.min_confidence):
        return False
    return True


def _price_gap_filter(row: dict[str, object], filters: MarketFilters) -> bool:
    names = row.get("names")
    search_text = (
        " ".join((str(row["itemId"]), *(str(value) for value in names.values())))
        if isinstance(names, dict)
        else str(row["itemId"])
    )
    if filters.query and filters.query not in search_text.casefold():
        return False
    categories = row.get("categoryIds")
    if filters.category_ids and (
        not isinstance(categories, list) or not set(filters.category_ids).intersection(categories)
    ):
        return False
    no_flea = row.get("noFlea") is True
    flea_price = row.get("fleaPriceRUB")
    if filters.flea_state == "available" and (no_flea or not isinstance(flea_price, int)):
        return False
    if filters.flea_state == "no_flea" and not no_flea:
        return False
    if filters.flea_state == "missing" and (no_flea or isinstance(flea_price, int)):
        return False
    if filters.min_price_rub is not None and (not isinstance(flea_price, int) or flea_price < filters.min_price_rub):
        return False
    offer_count = row.get("offerCount")
    if filters.min_offer_count > 0 and (not isinstance(offer_count, int) or offer_count < filters.min_offer_count):
        return False
    confidence = row.get("confidence")
    level = confidence.get("level") if isinstance(confidence, dict) else None
    if not isinstance(level, str) or level not in {
        "unavailable",
        "very_low",
        "low",
        "medium",
        "high",
        "very_high",
    }:
        return False
    if level == "unavailable":
        if filters.min_confidence not in {"unavailable", "very_low"}:
            return False
    elif confidence_rank(cast(ConfidenceLevel, level)) < confidence_rank(filters.min_confidence):
        return False
    return True


def _radar_sort_key(row: dict[str, object], sort_by: str) -> tuple[object, ...]:
    item_id = cast(str, row["itemId"])
    if sort_by == "item_id":
        return (item_id,)
    if sort_by == "offer_count":
        value = row["offerCount"]
        return (value is None, -value if isinstance(value, int) else 0, item_id)
    if sort_by == "confidence":
        confidence = cast(dict[str, object], row["confidence"])
        return (-confidence_rank(cast(ConfidenceLevel, confidence["level"])), item_id)
    value = row["priceRUB"]
    return (value is None, -value if isinstance(value, int) else 0, item_id)


def _price_gap_sort_key(row: dict[str, object]) -> tuple[object, ...]:
    cost = row["acquisitionCostRUB"]
    return (
        cost is None,
        cost if isinstance(cost, int) else 0,
        cast(str, row["itemId"]),
        cast(str, row["acquisitionRouteIdentity"]),
        cast(str, row["sellDestinationIdentity"]),
    )


def _route_dict(route: RouteCandidate) -> dict[str, object]:
    return {
        "routeId": route.route_id,
        "routeType": route.route_type,
        "requestedCount": route.requested_count,
        "transactionCount": route.transaction_count,
        "costRUB": route.cost_rub,
        "complete": route.complete,
        "available": route.available,
        "missingReasons": list(route.missing_reasons),
    }


def _offer_p90(items: tuple[MarketItemFact, ...]) -> int:
    values = sorted(item.offer_count for item in items if item.offer_count is not None and item.offer_count > 0)
    if not values:
        return 1
    position = Decimal(len(values) - 1) * Decimal("0.90")
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    value = Decimal(values[lower]) + (Decimal(values[upper]) - Decimal(values[lower])) * (position - lower)
    return max(1, int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP)))


def _request_common(
    mode: str,
    basis: str,
    history_days: int,
    analysis_end_utc: str | None,
    filters: MarketFilters,
) -> None:
    if mode not in FIXED_MODES:
        raise ValueError("mode must be pve, pvp, or pvps")
    if basis not in {"last_low", "robust_history", "acquisition_cost"}:
        raise ValueError("unsupported market price basis")
    if isinstance(history_days, bool) or history_days not in {1, 7, 30}:
        raise ValueError("history_days must be 1, 7, or 30")
    if analysis_end_utc is not None:
        aligned_window(analysis_end_utc, history_days)
    if not isinstance(filters, MarketFilters):
        raise ValueError("filters must be MarketFilters")


def _profile_selectors(profile_revision_id: str | None, profile_id: str | None) -> None:
    if profile_revision_id is not None and profile_id is not None:
        raise ValueError("profile selectors are mutually exclusive")
    if profile_revision_id is not None:
        _stable(profile_revision_id, "profile_revision_id")
    if profile_id is not None:
        _stable(profile_id, "profile_id")


def _window(requested_end: str | None, days: int) -> tuple[str, str]:
    value = requested_end or datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    return aligned_window(value, days)


def _repository_price_mode(basis: MarketPriceBasis) -> str:
    return "last_low" if basis == "last_low" else "avg24h"


def _radar_request_dict(request: RadarRequest, end: str) -> dict[str, object]:
    return {
        "mode": request.mode,
        "basis": request.basis,
        "historyDays": request.history_days,
        "analysisEndUTC": end,
        "filters": request.filters.to_dict(),
        "sortBy": request.sort_by,
        "gap": _price_gap_request_dict(request.gap, end) if request.gap else None,
        "profileRevisionId": request.profile_revision_id,
        "profileId": request.profile_id,
    }


def _price_gap_request_dict(request: PriceGapRequest, end: str | None = None) -> dict[str, object]:
    return {
        "mode": request.mode,
        "view": request.view,
        "quantity": request.quantity,
        "fleaPriceBasis": request.flea_price_basis,
        "salePriceBasis": request.sale_price_basis,
        "historyDays": request.history_days,
        "analysisEndUTC": end or request.analysis_end_utc,
        "availabilityBasis": request.availability_basis,
        "sourcePolicy": request.source_policy,
        "maxDepth": request.max_depth,
        "intelligenceCenterLevel": request.intelligence_center_level,
        "hideoutManagementLevel": request.hideout_management_level,
        "feeDiscountRate": _decimal(
            flea_fee_discount(request.intelligence_center_level, request.hideout_management_level)
        ),
        "filters": request.filters.to_dict(),
        "profileRevisionId": request.profile_revision_id,
        "profileId": request.profile_id,
    }


def _decimal(value: Decimal | None) -> str | None:
    return None if value is None else format(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), "f")


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be nonempty trimmed text")
    return value


def market_request_identity(request: RadarRequest | PriceGapRequest) -> str:
    if isinstance(request, RadarRequest):
        payload = _radar_request_dict(request, request.analysis_end_utc or "captured_at_execution")
    else:
        payload = _price_gap_request_dict(request)
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = [
    "MarketIntelligenceService",
    "PriceGapRequest",
    "RadarRequest",
    "market_request_identity",
]
