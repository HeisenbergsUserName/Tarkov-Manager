from __future__ import annotations

# mypy: disable_error_code=arg-type, warn_unused_ignores=False
from decimal import Decimal

import pytest

from tarkov_optimizer_cli.economy import EconomyGraph
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.market_contracts import (
    MarketAnalysis,
    MarketConfidence,
    MarketFilters,
    MarketItemFact,
    MarketModeSnapshot,
)
from tarkov_optimizer_cli.market_service import PriceGapRequest, RadarRequest
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _context(mode: str = "pve") -> ComputationContext:
    return ComputationContext(
        SCHEMA_VERSION,
        mode,  # type: ignore[arg-type]
        f"cat-{mode}",
        f"eco-{mode}",
        None,
        "market-intelligence-v2",
        (("disabledItemsRevision", 0),),
    )


def test_filters_normalize_identity_fields() -> None:
    filters = MarketFilters(
        "  ALPHA   Armor ",
        ("medical", "armor", "armor"),
        0,
        3,
        "high",
    )

    assert filters.query == "alpha armor"
    assert filters.category_ids == ("armor", "medical")
    assert filters.to_dict() == {
        "query": "alpha armor",
        "categoryIds": ["armor", "medical"],
        "minPriceRUB": 0,
        "minOfferCount": 3,
        "minConfidence": "high",
        "fleaState": "any",
    }


@pytest.mark.parametrize(
    "factory",
    [
        lambda: MarketFilters(query=1),
        lambda: MarketFilters(min_price_rub=True),
        lambda: MarketFilters(min_offer_count=-1),
        lambda: MarketFilters(min_confidence="bad"),
        lambda: MarketFilters(category_ids=(" ",)),
        lambda: MarketFilters(flea_state="bad"),
    ],
)
def test_invalid_filters_fail_before_analysis(factory: object) -> None:
    with pytest.raises(ValueError):
        factory()  # type: ignore[operator]


def test_item_fact_is_deterministic_and_uses_explicit_label_fallback() -> None:
    item = MarketItemFact(
        "item-a",
        (("zh-CN", "阿尔法"), ("en", "Alpha")),
        ("medical", "armor", "armor"),
        last_low_price_rub=120,
        avg_24h_price_rub=100,
        offer_count=0,
    )

    assert item.names == (("en", "Alpha"), ("zh-CN", "阿尔法"))
    assert item.category_ids == ("armor", "medical")
    assert item.name("fr") == "Alpha"
    assert item.last_low_price_rub == 120
    assert item.avg_24h_price_rub == 100
    assert "alpha" in item.search_text


@pytest.mark.parametrize(
    "factory",
    [
        lambda: MarketItemFact("item", no_flea=1),
        lambda: MarketItemFact("item", names=(("en", "a"), ("en", "b"))),
        lambda: MarketItemFact("item", last_low_price_rub=0),
        lambda: MarketItemFact("item", offer_count=-1),
        lambda: MarketItemFact("item", flea_missing_reason=" "),
        lambda: MarketItemFact("item", no_flea=True, last_low_price_rub=1),
    ],
)
def test_invalid_item_facts_fail_closed(factory: object) -> None:
    with pytest.raises(ValueError):
        factory()  # type: ignore[operator]


def test_snapshot_and_analysis_freeze_order_and_json_values() -> None:
    pve = _context("pve")
    snapshot = MarketModeSnapshot(
        "pve",
        pve,
        "2026-10-05T00:00:00Z",
        (MarketItemFact("b"), MarketItemFact("a")),
        EconomyGraph("pve"),
        None,
    )
    analysis = MarketAnalysis(
        "market_radar",
        "complete",
        {"mode": "pve"},
        (pve,),
        {"rowCount": 0, "rows": []},
        ("warning-b", "warning-a", "warning-a"),
    )

    assert tuple(row.item_id for row in snapshot.items) == ("a", "b")
    assert tuple(row.mode for row in analysis.contexts) == ("pve",)
    assert analysis.warnings == ("warning-a", "warning-b")
    assert len(analysis.identity) == 64
    assert analysis.to_dict()["calculationContract"]["missingValues"] == "null_with_reason"  # type: ignore[index]
    assert MarketConfidence(Decimal("50"), "medium").to_dict()["score"] == "50"


def test_snapshot_and_analysis_reject_cross_mode_duplicates_and_non_json() -> None:
    pve = _context()
    with pytest.raises(ValueError, match="match"):
        MarketModeSnapshot("pvp", pve, "now", (), EconomyGraph("pvp"), None)
    with pytest.raises(ValueError, match="unique"):
        MarketModeSnapshot(
            "pve",
            pve,
            "now",
            (MarketItemFact("a"), MarketItemFact("a")),
            EconomyGraph("pve"),
            None,
        )
    with pytest.raises(ValueError, match="kind"):
        MarketAnalysis("bad", "complete", {}, (), {})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="status"):
        MarketAnalysis("market_radar", "bad", {}, (), {})  # type: ignore[arg-type]
    for contexts in ((), (pve, pve), (pve, _context("pvp"))):
        with pytest.raises(ValueError, match="exactly one mode"):
            MarketAnalysis("market_radar", "complete", {}, contexts, {})
    with pytest.raises(ValueError, match="JSON"):
        MarketAnalysis("market_radar", "complete", {"bad": object()}, (pve,), {})


@pytest.mark.parametrize(
    "factory",
    [
        lambda: RadarRequest("bad"),
        lambda: RadarRequest("pve", basis="bad"),
        lambda: RadarRequest("pve", basis="avg24h"),
        lambda: RadarRequest("pve", history_days=2),
        lambda: RadarRequest("pve", sort_by="bad"),
        lambda: RadarRequest("pve", profile_revision_id="rev", profile_id="profile"),
        lambda: PriceGapRequest("bad"),
        lambda: PriceGapRequest("pve", view="bad"),
        lambda: PriceGapRequest("pve", quantity=True),
        lambda: PriceGapRequest("pve", flea_price_basis="bad"),
        lambda: PriceGapRequest("pve", availability_basis="bad"),
        lambda: PriceGapRequest("pve", source_policy="bad"),
        lambda: PriceGapRequest("pve", max_depth=4),
        lambda: PriceGapRequest("pve", intelligence_center_level=4),
        lambda: PriceGapRequest("pve", hideout_management_level=52),
        lambda: PriceGapRequest("pve", filters=None),
    ],
)
def test_invalid_public_requests_fail_before_ports(factory: object) -> None:
    with pytest.raises(ValueError):
        factory()  # type: ignore[operator]
