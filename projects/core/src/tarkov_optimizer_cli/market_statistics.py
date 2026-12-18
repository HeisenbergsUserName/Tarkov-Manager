"""Pure Requirement 9 statistics with independently testable formulas."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise
from statistics import median

from tarkov_optimizer_cli.economy_evidence import PublishedPriceHistoryPoint
from tarkov_optimizer_cli.market_contracts import (
    ConfidenceLevel,
    MarketConfidence,
    MarketHistorySummary,
    MarketItemFact,
)

BUCKET_SECONDS = 7_200
_LEVEL_ORDER: tuple[ConfidenceLevel, ...] = (
    "unavailable",
    "very_low",
    "low",
    "medium",
    "high",
    "very_high",
)


@dataclass(frozen=True, slots=True)
class _Bucket:
    started_at: datetime
    price_rub: int
    offer_count: int | None


def aligned_window(as_of_utc: str, history_days: int) -> tuple[str, str]:
    if isinstance(history_days, bool) or history_days not in {1, 7, 30}:
        raise ValueError("history_days must be 1, 7, or 30")
    instant = _utc(as_of_utc)
    bucket_epoch = int(instant.timestamp()) // BUCKET_SECONDS * BUCKET_SECONDS
    end = datetime.fromtimestamp(bucket_epoch, UTC)
    start = end - timedelta(days=history_days)
    return _text(start), _text(end)


def sale_unit_price(
    basis: str,
    last_low: int | None,
    history: MarketHistorySummary | None,
    *,
    no_flea: bool,
) -> int | None:
    if no_flea:
        return None
    if basis == "last_low":
        return last_low
    if basis == "robust_history":
        return history.robust_center_price_rub if history and history.basis_usable else None
    raise ValueError("unsupported flea sale price basis")


def summarize_history(
    points: tuple[PublishedPriceHistoryPoint, ...],
    *,
    analysis_start_utc: str,
    analysis_end_utc: str,
) -> MarketHistorySummary:
    start = _utc(analysis_start_utc)
    end = _utc(analysis_end_utc)
    if end <= start or start.timestamp() % BUCKET_SECONDS or end.timestamp() % BUCKET_SECONDS:
        raise ValueError("history window must be a positive UTC interval aligned to two-hour buckets")
    expected = int((end - start).total_seconds()) // BUCKET_SECONDS
    grouped: dict[int, list[tuple[int, int | None]]] = defaultdict(list)
    for point in points:
        if point.source != "flea" or point.unit_price_rub is None or point.unit_price_rub <= 0:
            continue
        observed = _utc(point.observed_at)
        if not start <= observed < end:
            continue
        bucket = int(observed.timestamp()) // BUCKET_SECONDS * BUCKET_SECONDS
        grouped[bucket].append((point.unit_price_rub, point.offer_count))
    buckets = tuple(
        _Bucket(
            datetime.fromtimestamp(epoch, UTC),
            _median_int(tuple(price for price, _offer in rows)),
            _median_int(tuple(offer for _price, offer in rows if offer is not None))
            if any(offer is not None for _price, offer in rows)
            else None,
        )
        for epoch, rows in sorted(grouped.items())
    )
    if not buckets:
        return MarketHistorySummary(
            _text(start),
            _text(end),
            expected,
            0,
            0,
            None,
            None,
            None,
            Decimal(0),
            Decimal(0),
            Decimal(0),
            None,
            None,
            None,
            0,
            False,
            "history_price_missing",
        )
    outliers = _outlier_indices(buckets)
    clean = tuple(bucket for index, bucket in enumerate(buckets) if index not in outliers)
    prices = tuple(bucket.price_rub for bucket in clean)
    offers = tuple(bucket.offer_count for bucket in clean if bucket.offer_count is not None)
    occupied = len(buckets)
    occupied_offers = sum(bucket.offer_count is not None for bucket in buckets)
    price_coverage = _ratio(occupied, expected)
    span_seconds = (buckets[-1].started_at - buckets[0].started_at).total_seconds() + BUCKET_SECONDS
    span_coverage = min(Decimal(1), Decimal(str(span_seconds)) / Decimal(expected * BUCKET_SECONDS))
    offer_coverage = _ratio(occupied_offers, occupied)
    depth_available = len(offers) >= 8 and offer_coverage >= Decimal("0.70")
    span_hours = (clean[-1].started_at - clean[0].started_at).total_seconds() / 3600 if len(clean) > 1 else 0
    return MarketHistorySummary(
        _text(start),
        _text(end),
        expected,
        occupied,
        occupied_offers,
        _median_int(prices),
        _percentile(prices, Decimal("0.10")),
        _percentile(prices, Decimal("0.90")),
        price_coverage,
        span_coverage,
        offer_coverage,
        _median_int(offers) if depth_available else None,
        (sum(Decimal(value) for value in offers) / Decimal(len(offers))).quantize(Decimal("0.0001"))
        if depth_available
        else None,
        _volatility(clean),
        len(outliers),
        len(clean) >= 4 and span_hours >= 6,
        None if len(clean) >= 4 and span_hours >= 6 else "history_basis_insufficient",
    )


def snapshot_confidence(
    item: MarketItemFact,
    *,
    source_utc: str,
    analysis_end_utc: str,
    per_mode_offer_p90: int,
    basis: str,
) -> MarketConfidence:
    price = item.avg_24h_price_rub if basis == "avg24h" else item.last_low_price_rub
    if item.no_flea or price is None:
        return MarketConfidence(None, "unavailable", reasons=("price_unavailable",))
    age_hours = Decimal(str((_utc(analysis_end_utc) - _utc(source_utc)).total_seconds())) / Decimal(3600)
    reasons: list[str] = []
    freshness = _freshness(age_hours)
    if age_hours < Decimal("-0.0833333333"):
        freshness = Decimal(0)
        reasons.append("scan_time_in_future")
    elif age_hours < 0:
        freshness = Decimal(1)
        reasons.append("clock_skew_tolerated")
    depth = Decimal(0)
    if item.offer_count is not None:
        scale = max(1, per_mode_offer_p90)
        depth = min(Decimal(1), Decimal(str(math.log1p(item.offer_count) / math.log1p(scale))))
    else:
        reasons.append("offer_count_missing")
    dual = Decimal(1) if item.avg_24h_price_rub is not None and item.last_low_price_rub is not None else Decimal(0)
    if not dual:
        reasons.append("single_price_only")
    components = (
        ("freshness", Decimal(35) * freshness),
        ("depth", Decimal(25) * depth),
        ("dualPrice", Decimal(15) * dual),
        ("rangeCompleteness", Decimal(0)),
        ("changeCompleteness", Decimal(0)),
    )
    score = min(Decimal(100), max(Decimal(0), sum((value for _key, value in components), Decimal(0))))
    cap: ConfidenceLevel | None = None
    if item.offer_count is None:
        cap = "medium"
    if not dual or age_hours > 72:
        cap = _lower_cap(cap, "low")
    if age_hours > 168 or "scan_time_in_future" in reasons:
        cap = "very_low"
    level = _score_level(score)
    if cap is not None and confidence_rank(level) > confidence_rank(cap):
        level = cap
        reasons.append(f"level_capped_{cap}")
    return MarketConfidence(score.quantize(Decimal("0.0001")), level, components, tuple(sorted(reasons)))


def history_confidence(summary: MarketHistorySummary, *, latest_history_utc: str | None = None) -> MarketConfidence:
    if summary.occupied_price_buckets == 0:
        return MarketConfidence(None, "unavailable", reasons=("history_price_missing",))
    end = _utc(summary.analysis_end_utc)
    latest = end if latest_history_utc is None else _utc(latest_history_utc)
    age_hours = Decimal(str((end - latest).total_seconds())) / Decimal(3600)
    freshness = _freshness(age_hours)
    outlier_rate = Decimal(summary.outlier_count) / Decimal(summary.occupied_price_buckets)
    cleanliness = max(Decimal(0), Decimal(1) - outlier_rate / Decimal("0.20"))
    components = (
        ("priceCoverage", Decimal(40) * summary.price_coverage),
        ("freshness", Decimal(20) * freshness),
        ("spanCoverage", Decimal(15) * summary.span_coverage),
        ("offerCountCoverage", Decimal(15) * summary.offer_count_coverage),
        ("cleanliness", Decimal(10) * cleanliness),
    )
    score = min(Decimal(100), max(Decimal(0), sum((value for _key, value in components), Decimal(0))))
    reasons: list[str] = []
    cap: ConfidenceLevel | None = None
    if summary.offer_count_coverage < 1:
        cap = "high"
        reasons.append("offer_count_incomplete")
    if age_hours > 72:
        cap = _lower_cap(cap, "low")
    if age_hours > 168 or outlier_rate > Decimal("0.20"):
        cap = "very_low"
    level = _score_level(score)
    if cap is not None and confidence_rank(level) > confidence_rank(cap):
        level = cap
        reasons.append(f"level_capped_{cap}")
    return MarketConfidence(score.quantize(Decimal("0.0001")), level, components, tuple(sorted(reasons)))


def confidence_rank(level: ConfidenceLevel) -> int:
    return _LEVEL_ORDER.index(level)


def _outlier_indices(buckets: tuple[_Bucket, ...]) -> frozenset[int]:
    if len(buckets) < 8:
        return frozenset()
    offer_values = tuple(bucket.offer_count for bucket in buckets if bucket.offer_count is not None)
    if not offer_values:
        return frozenset()
    offer_median = Decimal(str(median(offer_values)))
    result: set[int] = set()
    for index in range(1, len(buckets) - 1):
        left, current, right = buckets[index - 1 : index + 2]
        left_hours = (current.started_at - left.started_at).total_seconds() / 3600
        right_hours = (right.started_at - current.started_at).total_seconds() / 3600
        if left_hours <= 0 or right_hours <= 0 or left_hours > 6 or right_hours > 6:
            continue
        before = math.log(current.price_rub / left.price_rub)
        after = math.log(right.price_rub / current.price_rub)
        if before == 0 or after == 0 or (before > 0) == (after > 0):
            continue
        total = left_hours + right_hours
        interpolated = math.log(left.price_rub) + (math.log(right.price_rub) - math.log(left.price_rub)) * (
            left_hours / total
        )
        residual = abs(math.log(current.price_rub) - interpolated)
        if (
            residual > math.log(1.50)
            and current.offer_count is not None
            and Decimal(current.offer_count) < offer_median * Decimal("0.70")
        ):
            result.add(index)
    return frozenset(result)


def _volatility(buckets: tuple[_Bucket, ...]) -> Decimal | None:
    returns: list[float] = []
    for left, right in pairwise(buckets):
        hours = (right.started_at - left.started_at).total_seconds() / 3600
        if 0 < hours <= 12:
            returns.append(math.log(right.price_rub / left.price_rub) / math.sqrt(hours / 24))
    if len(returns) < 7:
        return None
    center = median(returns)
    mad = median(abs(value - center) for value in returns)
    return Decimal(str(1.4826 * mad * 100)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _percentile(values: tuple[int, ...], quantile: Decimal) -> int | None:
    if not values:
        return None
    ordered = tuple(sorted(values))
    if len(ordered) == 1:
        return ordered[0]
    position = Decimal(len(ordered) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    value = Decimal(ordered[lower]) + (Decimal(ordered[upper]) - Decimal(ordered[lower])) * fraction
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _median_int(values: tuple[int, ...]) -> int:
    if not values:
        raise ValueError("median requires values")
    return int(Decimal(str(median(values))).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _freshness(age_hours: Decimal) -> Decimal:
    if age_hours <= 4:
        return Decimal("1.00")
    if age_hours <= 8:
        return Decimal("0.90")
    if age_hours <= 24:
        return Decimal("0.70")
    if age_hours <= 72:
        return Decimal("0.40")
    if age_hours <= 168:
        return Decimal("0.15")
    return Decimal(0)


def _score_level(score: Decimal) -> ConfidenceLevel:
    if score >= 85:
        return "very_high"
    if score >= 70:
        return "high"
    if score >= 50:
        return "medium"
    if score >= 30:
        return "low"
    return "very_low"


def _lower_cap(current: ConfidenceLevel | None, candidate: ConfidenceLevel) -> ConfidenceLevel:
    if current is None or confidence_rank(candidate) < confidence_rank(current):
        return candidate
    return current


def _ratio(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        raise ValueError("ratio denominator must be positive")
    return min(Decimal(1), max(Decimal(0), Decimal(numerator) / Decimal(denominator)))


def _utc(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("UTC timestamp must be text")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("invalid UTC timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("timestamp must be UTC")
    return parsed.astimezone(UTC)


def _text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


__all__ = [
    "BUCKET_SECONDS",
    "aligned_window",
    "confidence_rank",
    "history_confidence",
    "snapshot_confidence",
    "summarize_history",
]
