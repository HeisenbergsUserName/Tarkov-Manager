from __future__ import annotations

# mypy: warn_unused_ignores=False
from time import perf_counter

from tarkov_optimizer_cli.economy import EconomyGraph, FleaQuote
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.market_contracts import MarketItemFact, MarketModeSnapshot
from tarkov_optimizer_cli.market_service import MarketIntelligenceService, RadarRequest
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


class _Snapshot:
    def __init__(self, snapshot: MarketModeSnapshot) -> None:
        self.snapshot = snapshot

    def load(self, *_args: object, **_kwargs: object) -> MarketModeSnapshot:
        return self.snapshot


def test_radar_scales_to_more_than_five_thousand_items_with_local_budget() -> None:
    count = 5_001
    quotes = tuple(
        FleaQuote(
            "pve",
            f"item-{index:05d}",
            f"flea:item-{index:05d}",
            100 + index,
            last_low_price_rub=100 + index,
            avg_24h_price_rub=100 + index,
            offer_count=10,
        )
        for index in range(count)
    )
    facts = tuple(
        MarketItemFact(
            quote.item_id,
            (("en", f"Item {index:05d}"),),
            ("fixture",),
            last_low_price_rub=quote.last_low_price_rub,
            avg_24h_price_rub=quote.avg_24h_price_rub,
            offer_count=quote.offer_count,
        )
        for index, quote in enumerate(quotes)
    )
    context = ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "cat-performance",
        "eco-performance",
        None,
        "market-intelligence-v2",
        (("disabledItemsRevision", 0),),
    )
    snapshot = MarketModeSnapshot(
        "pve",
        context,
        "2026-10-05T00:00:00Z",
        facts,
        EconomyGraph("pve", flea_quotes=quotes),
        None,
    )

    started = perf_counter()
    analysis = MarketIntelligenceService(_Snapshot(snapshot)).radar(  # type: ignore[arg-type]
        RadarRequest("pve", analysis_end_utc="2026-10-05T00:00:00Z")
    )
    payload = analysis.to_dict()
    elapsed = perf_counter() - started

    assert payload["result"]["rowCount"] == count  # type: ignore[index]
    assert elapsed < 5.0, f"5,001-item radar exceeded local 5s budget: {elapsed:.3f}s"
