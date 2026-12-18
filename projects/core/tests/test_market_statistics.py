from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from tarkov_optimizer_cli.economy_evidence import PublishedPriceHistoryPoint
from tarkov_optimizer_cli.market_contracts import MarketItemFact
from tarkov_optimizer_cli.market_statistics import (
    _median_int,
    _ratio,
    _utc,
    aligned_window,
    history_confidence,
    snapshot_confidence,
    summarize_history,
)


def _point(hour: int, price: int | None, offer_count: int | None = 10) -> PublishedPriceHistoryPoint:
    observed = (datetime(2026, 10, 4, tzinfo=UTC) + timedelta(hours=hour)).isoformat().replace("+00:00", "Z")
    return PublishedPriceHistoryPoint(
        "item-a",
        "flea",
        observed,
        price,
        "missing" if price is None else None,
        offer_count,
    )


def test_aligned_window_is_hand_derived() -> None:
    assert aligned_window("2026-10-05T05:59:59Z", 1) == (
        "2026-10-04T04:00:00Z",
        "2026-10-05T04:00:00Z",
    )


@pytest.mark.parametrize("days", [0, 2, 31, True])
def test_aligned_window_rejects_unapproved_windows(days: object) -> None:
    with pytest.raises(ValueError, match="history_days"):
        aligned_window("2026-10-05T04:00:00Z", days)  # type: ignore[arg-type]


def test_history_summary_uses_completed_two_hour_buckets_and_null_depth() -> None:
    full = tuple(_point(hour, 100, 10) for hour in range(0, 24, 2))
    summary = summarize_history(
        (*full, _point(24, 999, 1)),
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    assert summary.expected_buckets == 12
    assert summary.occupied_price_buckets == 12
    assert summary.robust_center_price_rub == 100
    assert summary.p10_price_rub == 100
    assert summary.p90_price_rub == 100
    assert summary.price_coverage == Decimal(1)
    assert summary.span_coverage == Decimal(1)
    assert summary.median_offer_count == 10
    assert summary.mean_offer_count == Decimal("10.0000")
    assert summary.volatility_percent == Decimal("0.0000")
    assert summary.basis_usable is True

    no_depth = summarize_history(
        tuple(_point(hour, 100, None) for hour in range(0, 24, 2)),
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    assert no_depth.robust_center_price_rub == 100
    assert no_depth.offer_count_coverage == 0
    assert no_depth.median_offer_count is None
    assert no_depth.mean_offer_count is None


def test_isolated_low_depth_spike_is_excluded_but_missing_history_stays_null() -> None:
    prices = (100, 100, 100, 200, 100, 100, 100, 100)
    points = tuple(_point(index * 2, price, 1 if index == 3 else 10) for index, price in enumerate(prices))
    summary = summarize_history(
        points,
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    assert summary.outlier_count == 1
    assert summary.robust_center_price_rub == 100
    assert summary.basis_usable is True

    missing = summarize_history(
        (_point(0, None, None),),
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    assert missing.robust_center_price_rub is None
    assert missing.missing_reason == "history_price_missing"
    assert missing.to_dict()["priceCoverage"] == "0"


def test_snapshot_and_history_confidence_keep_data_quality_separate_from_price() -> None:
    item = MarketItemFact(
        "item-a",
        last_low_price_rub=120,
        avg_24h_price_rub=100,
        offer_count=20,
    )
    confidence = snapshot_confidence(
        item,
        source_utc="2026-10-05T00:00:00Z",
        analysis_end_utc="2026-10-05T02:00:00Z",
        per_mode_offer_p90=20,
        basis="avg24h",
    )
    assert confidence.score == Decimal("75.0000")
    assert confidence.level == "high"
    assert dict(confidence.components) == {
        "freshness": Decimal(35),
        "depth": Decimal(25),
        "dualPrice": Decimal(15),
        "rangeCompleteness": Decimal(0),
        "changeCompleteness": Decimal(0),
    }

    missing_depth = snapshot_confidence(
        MarketItemFact("item-b", last_low_price_rub=120, avg_24h_price_rub=100),
        source_utc="2026-10-05T00:00:00Z",
        analysis_end_utc="2026-10-05T02:00:00Z",
        per_mode_offer_p90=20,
        basis="avg24h",
    )
    assert missing_depth.score == Decimal("50.0000")
    assert missing_depth.level == "medium"
    assert "offer_count_missing" in missing_depth.reasons

    empty = summarize_history(
        (),
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    assert history_confidence(empty).level == "unavailable"


def test_statistics_reject_invalid_windows_timestamps_and_internal_zero_denominators() -> None:
    with pytest.raises(ValueError, match="aligned"):
        summarize_history(
            (),
            analysis_start_utc="2026-10-04T01:00:00Z",
            analysis_end_utc="2026-10-05T00:00:00Z",
        )
    for value in (1, "not-a-time", "2026-10-05T00:00:00", "2026-10-05T08:00:00+08:00"):
        with pytest.raises(ValueError):
            _utc(value)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="denominator"):
        _ratio(1, 0)
    with pytest.raises(ValueError, match="median"):
        _median_int(())


def test_snapshot_confidence_future_single_price_and_staleness_caps_are_explicit() -> None:
    unavailable = snapshot_confidence(
        MarketItemFact("none", no_flea=True, flea_missing_reason="no_flea"),
        source_utc="2026-10-05T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
        per_mode_offer_p90=1,
        basis="avg24h",
    )
    assert unavailable.level == "unavailable" and unavailable.score is None

    item = MarketItemFact("single", avg_24h_price_rub=100, offer_count=1)
    future = snapshot_confidence(
        item,
        source_utc="2026-10-05T01:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
        per_mode_offer_p90=1,
        basis="avg24h",
    )
    assert future.level == "very_low"
    assert "scan_time_in_future" in future.reasons
    tolerated = snapshot_confidence(
        item,
        source_utc="2026-10-05T00:01:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
        per_mode_offer_p90=1,
        basis="avg24h",
    )
    assert "clock_skew_tolerated" in tolerated.reasons
    stale = snapshot_confidence(
        MarketItemFact("dual", last_low_price_rub=100, avg_24h_price_rub=100, offer_count=1),
        source_utc="2026-09-20T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
        per_mode_offer_p90=1,
        basis="avg24h",
    )
    assert stale.level == "very_low"
    assert "level_capped_very_low" in stale.reasons


def test_history_confidence_caps_incomplete_and_stale_evidence_without_dropping_price() -> None:
    points = tuple(_point(hour, 100 + hour, None if hour == 2 else 10) for hour in range(0, 24, 2))
    summary = summarize_history(
        points,
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    incomplete = history_confidence(summary, latest_history_utc="2026-10-04T22:00:00Z")
    very_stale = history_confidence(summary, latest_history_utc="2026-09-20T00:00:00Z")

    assert incomplete.level == "high"
    assert "offer_count_incomplete" in incomplete.reasons
    assert very_stale.level == "very_low"
    assert "level_capped_very_low" in very_stale.reasons


def test_sparse_sustained_and_long_gap_history_is_not_removed_as_isolated_outlier() -> None:
    one = summarize_history(
        (_point(0, 125, 5),),
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    assert one.p10_price_rub == 125 and one.p90_price_rub == 125
    assert one.volatility_percent is None
    assert one.basis_usable is False

    sustained = tuple(_point(hour, 100 if hour < 8 else 200, 10) for hour in range(0, 24, 2))
    stage = summarize_history(
        sustained,
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    assert stage.outlier_count == 0
    assert stage.p90_price_rub == 200

    long_gap = (_point(0, 100, 10), _point(2, 300, 1), _point(12, 100, 10))
    gap = summarize_history(
        long_gap,
        analysis_start_utc="2026-10-04T00:00:00Z",
        analysis_end_utc="2026-10-05T00:00:00Z",
    )
    assert gap.outlier_count == 0
