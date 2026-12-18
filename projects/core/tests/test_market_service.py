from __future__ import annotations

# mypy: warn_unused_ignores=False
from dataclasses import replace

import pytest

from tarkov_optimizer_cli.economy import (
    BarterOffer,
    BarterRequirement,
    EconomyGraph,
    FleaQuote,
    PlayerProfile,
    TraderCashOffer,
)
from tarkov_optimizer_cli.economy_evidence import PublishedPriceHistoryPoint
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.economy_sell import TraderSellOffer
from tarkov_optimizer_cli.market_contracts import MarketFilters, MarketItemFact, MarketModeSnapshot
from tarkov_optimizer_cli.market_service import (
    MarketIntelligenceService,
    PriceGapRequest,
    RadarRequest,
    market_request_identity,
)


def _context(mode: str, generation: str) -> ComputationContext:
    return ComputationContext(
        16,
        mode,  # type: ignore[arg-type]
        f"cat-{mode}",
        generation,
        None,
        "market-intelligence-v2",
        (("disabledItemsRevision", 0), ("priceMode", "avg24h")),
    )


def _history(item_id: str, price: int) -> tuple[PublishedPriceHistoryPoint, ...]:
    return tuple(
        PublishedPriceHistoryPoint(
            item_id,
            "flea",
            f"2026-10-04T{hour:02d}:00:00Z",
            price,
            None,
            10,
        )
        for hour in range(0, 24, 2)
    )


def _snapshot(mode: str, item_price: int) -> MarketModeSnapshot:
    flea = (
        FleaQuote(
            mode,  # type: ignore[arg-type]
            "item-a",
            "flea:item-a",
            item_price,
            last_low_price_rub=item_price,
            avg_24h_price_rub=item_price,
            offer_count=20,
        ),
        FleaQuote(mode, "item-b", "flea:item-b", 1000, last_low_price_rub=1000, avg_24h_price_rub=1000, offer_count=12),  # type: ignore[arg-type]
        FleaQuote(mode, "mat-a", "flea:mat-a", 400, last_low_price_rub=400, avg_24h_price_rub=400, offer_count=8),  # type: ignore[arg-type]
        FleaQuote(mode, "mat-b", "flea:mat-b", 300, last_low_price_rub=300, avg_24h_price_rub=300, offer_count=8),  # type: ignore[arg-type]
        FleaQuote(mode, "mat-missing", "flea:mat-missing", None, "price_missing"),  # type: ignore[arg-type]
    )
    cash = (
        TraderCashOffer(mode, "item-a", "cash:item-a", "mechanic", 1000, buy_limit=10),  # type: ignore[arg-type]
    )
    barters = (
        BarterOffer(
            mode,  # type: ignore[arg-type]
            "item-a",
            "barter:item-a",
            "mechanic",
            2,
            (BarterRequirement("mat-a", 2), BarterRequirement("mat-b", 1)),
            buy_limit=3,
        ),
        BarterOffer(
            mode,  # type: ignore[arg-type]
            "item-b",
            "barter:item-b-missing",
            "mechanic",
            1,
            (BarterRequirement("mat-missing", 1),),
            buy_limit=2,
        ),
    )
    graph = EconomyGraph(mode, flea, cash, barters)  # type: ignore[arg-type]
    facts = (
        MarketItemFact(
            "item-a",
            (("en", "Alpha"), ("zh-CN", "阿尔法")),
            ("armor",),
            last_low_price_rub=item_price,
            avg_24h_price_rub=item_price,
            offer_count=20,
            base_price_rub=1000,
            trader_sell_offers=(TraderSellOffer("sell-a", "therapist", 1600, 1600, "RUB"),),
            history=_history("item-a", item_price),
        ),
        MarketItemFact(
            "item-b",
            (("en", "Beta"),),
            ("medical",),
            last_low_price_rub=1000,
            avg_24h_price_rub=1000,
            offer_count=12,
            base_price_rub=1000,
            trader_sell_offers=(TraderSellOffer("sell-b", "therapist", 1200, 1200, "RUB"),),
        ),
        MarketItemFact("mat-a", last_low_price_rub=400, avg_24h_price_rub=400, offer_count=8),
        MarketItemFact("mat-b", last_low_price_rub=300, avg_24h_price_rub=300, offer_count=8),
        MarketItemFact("mat-missing", flea_missing_reason="price_missing"),
    )
    return MarketModeSnapshot(
        mode,  # type: ignore[arg-type]
        _context(mode, f"eco-{mode}"),
        "2026-10-05T00:00:00Z",
        facts,
        graph,
        PlayerProfile(mode),  # type: ignore[arg-type]
    )


class _Snapshots:
    def __init__(self, values: dict[str, MarketModeSnapshot]) -> None:
        self.values = values
        self.calls: list[str] = []

    def load(self, mode: str, **_kwargs: object) -> MarketModeSnapshot:
        self.calls.append(mode)
        return self.values[mode]


def test_market_depth_includes_first_exchange_and_controls_reference_price() -> None:
    snap = _snapshot("pve", 1500)
    # Item A requires 2 materials, each directly sold for 400. One more exchange
    # replaces the pair with mat-b (300), then a third can source mat-b for 100.
    root = replace(snap.graph.barters[0], requirements=(BarterRequirement("mat-a", 2),))
    second = BarterOffer("pve", "mat-a", "barter:mat-a", "mechanic", 2, (BarterRequirement("mat-b", 1),))
    third = BarterOffer("pve", "mat-b", "barter:mat-b", "mechanic", 1, (BarterRequirement("direct", 1),))
    cash = TraderCashOffer("pve", "direct", "cash:direct", "mechanic", 100)
    graph = replace(
        snap.graph, barters=(root, second, third), trader_cash_offers=(*snap.graph.trader_cash_offers, cash)
    )
    facts = tuple(
        replace(i, history=_history(i.item_id, i.last_low_price_rub))
        if i.item_id in {"mat-a", "mat-b"} and i.last_low_price_rub
        else i
        for i in snap.items
    )
    service = MarketIntelligenceService(_Snapshots({"pve": replace(snap, graph=graph, items=facts)}))  # type: ignore[arg-type]
    assert PriceGapRequest("pve").max_depth == 1
    for depth, expected in enumerate((1000, 800, 300, 100)):
        gap = PriceGapRequest("pve", max_depth=depth)
        result = service.radar(RadarRequest("pve", basis="acquisition_cost", gap=gap)).to_dict()
        rows = result["result"]["rows"]  # type: ignore[index]
        target = next(row for row in rows if row["itemId"] == "item-a")
        assert target["priceRUB"] == expected
        quotes = [q for q in target["routes"] if q["routeType"] == "barter"]
        standalone = service.price_gap(gap).to_dict()["result"]["rows"]  # type: ignore[index]
        assert quotes[0]["acquisitionCostRUB"] == 800
        assert quotes[0]["estimateComplete"]
        assert quotes[0]["inputs"] == [{"itemId": "mat-a", "quantity": 2, "expectedUnitPriceRUB": 400}]
        if depth == 0:
            assert all(q["routeType"] != "barter" for q in standalone)
        else:
            assert next(q for q in standalone if q["barterId"] == root.route_id)["acquisitionCostRUB"] == expected


@pytest.mark.parametrize("view", ["quote_resale", "flea_to_trader"])
def test_radar_routes_require_recent_flea_and_all_direct_inputs(view: str) -> None:
    base = _snapshot("pve", 1500)
    cash = replace(base.graph.trader_cash_offers[0], required_trader_level=3, task_unlock_id="quest")
    material = replace(cash, item_id="mat-a", route_id="cash:material", unit_price_rub=250)
    graph = replace(base.graph, trader_cash_offers=(cash, material))
    for observed, expected in (("2026-09-28T00:00:00Z", 800), ("2026-09-27T23:59:59Z", 0)):
        point = replace(_history("mat-b", 300)[0], observed_at=observed)
        facts = tuple(replace(i, history=(point,)) if i.item_id == "mat-b" else i for i in base.items)
        snapshot = replace(base, items=facts, graph=graph)
        service = MarketIntelligenceService(_Snapshots({"pve": snapshot}))  # type: ignore[arg-type]
        gap = PriceGapRequest("pve", view=view)  # type: ignore[arg-type]
        request = RadarRequest("pve", gap=gap, filters=MarketFilters(query="alpha"), history_days=1)
        row = service.radar(request).to_dict()["result"]["rows"][0]  # type: ignore[index]
        barter, buy, flea = row["routes"]
        assert [q["acquisitionCostRUB"] for q in row["routes"]] == [expected, 1000, 1500]
        assert barter["estimateComplete"] is bool(expected)
        assert buy["requiredTraderLevel"] == 3 and buy["taskUnlockId"] == "quest"
        assert flea["routeType"] == "flea"
        assert all(not {"recommendedExit", "traderResale", "fleaSale", "confidence"} & q.keys() for q in row["routes"])


def test_material_quotes_keep_quantities_direct_prices_and_unpriced_ingredients() -> None:
    snap = _snapshot("pve", 1500)
    offers = (
        TraderCashOffer("pve", "mat-a", "cash:1", "mechanic", 350),
        TraderCashOffer("pve", "mat-a", "cash:2", "other", 310),
        TraderCashOffer("pve", "mat-b", "cash:3", "other", 450),
    )
    graph = replace(
        snap.graph,
        trader_cash_offers=offers,
        flea_quotes=tuple(
            replace(q, unit_price_rub=10, avg_24h_price_rub=10)
            for q in snap.graph.flea_quotes
            if q.unit_price_rub is not None
        ),
    )
    service = MarketIntelligenceService(_Snapshots({"pve": replace(snap, graph=graph)}))  # type: ignore[arg-type]
    rows = service.price_gap(PriceGapRequest("pve", quantity=3, flea_price_basis="avg24h")).to_dict()["result"]["rows"]  # type: ignore[index]
    barter = next(q for q in rows if q["barterId"] == "barter:item-a")
    assert [(v["itemId"], v["quantity"], v["expectedUnitPriceRUB"]) for v in barter["inputs"]] == [
        ("mat-a", 4, 310),
        ("mat-b", 2, 300),
    ]
    missing = next(q for q in rows if q["barterId"] == "barter:item-b-missing")
    assert missing["inputs"][0]["expectedUnitPriceRUB"] is None


def test_combined_market_preserves_items_and_uses_independent_sell_basis() -> None:
    snap = _snapshot("pve", 1500)
    first = replace(snap.item_map["item-a"], history=_history("item-a", 1000), avg_24h_price_rub=2300)
    quotes = tuple(replace(q, avg_24h_price_rub=2300) if q.item_id == "item-a" else q for q in snap.graph.flea_quotes)
    graph = replace(snap.graph, flea_quotes=quotes)
    snapshots = _Snapshots({"pve": replace(snap, items=(first, *snap.items[1:]), graph=graph)})
    service = MarketIntelligenceService(snapshots)  # type: ignore[arg-type]
    end = "2026-10-05T00:00:00Z"
    gap = PriceGapRequest("pve", flea_price_basis="avg24h", analysis_end_utc=end)
    radar = RadarRequest("pve", analysis_end_utc=end, gap=gap)
    latest = service.radar(radar).to_dict()["result"]["rows"]  # type: ignore[index]
    assert snapshots.calls == ["pve"]
    assert len(latest) == len(snap.items)
    assert next(r for r in latest if r["itemId"] == "mat-a")["routes"] == []
    row = latest[0]
    assert row["priceRUB"] == row["salePriceRUB"] == 1500
    assert "unitFeeRUB" not in row
    assert [q["routeType"] for q in row["routes"]] == ["barter", "trader_cash", "flea"]
    assert row["routes"][2]["acquisitionCostRUB"] == 2300
    historical = replace(gap, sale_price_basis="robust_history")
    other = service.radar(replace(radar, gap=historical)).to_dict()["result"]["rows"][0]  # type: ignore[index]
    assert other["priceRUB"] == 1500 and other["salePriceRUB"] == 1000
    assert other["routes"] == row["routes"]
    assert other["recommendedExit"] == "trader"
    with pytest.raises(ValueError, match="same mode"):
        replace(radar, gap=replace(gap, mode="pvp"))


def test_management_discount_matches_quote_and_radar_fee_and_changes_identity() -> None:
    port = _Snapshots({"pve": _snapshot("pve", 1000)})
    service = MarketIntelligenceService(port)  # type: ignore[arg-type]
    request = PriceGapRequest("pve", intelligence_center_level=3, hideout_management_level=51)
    radar = service.radar(RadarRequest("pve", gap=request))
    row = next(r for r in radar.to_dict()["result"]["rows"] if r["itemId"] == "item-a")  # type: ignore[index]
    assert "unitFeeRUB" not in row
    assert row["recommendedExit"] == "trader"
    assert service.price_gap(request).to_dict()["result"]["rows"][0]["fleaSale"]["unitFeeRUB"] == 33  # type: ignore[index]
    assert radar.to_dict()["request"]["gap"]["feeDiscountRate"] == "0.4500"  # type: ignore[index]
    assert market_request_identity(request) != market_request_identity(replace(request, hideout_management_level=50))
    assert market_request_identity(request) != market_request_identity(replace(request, intelligence_center_level=2))


def test_unavailable_history_never_uses_low_or_average_as_sale_price() -> None:
    snap = _snapshot("pve", 1500)
    service = MarketIntelligenceService(_Snapshots({"pve": snap}))  # type: ignore[arg-type]
    gap = PriceGapRequest("pve", sale_price_basis="robust_history", analysis_end_utc="2026-12-01T00:00:00Z")
    rows = service.price_gap(gap).to_dict()["result"]["rows"]  # type: ignore[index]
    assert all(row["fleaPriceRUB"] is None and row["fleaSale"] is None for row in rows)
    assert rows[0]["recommendedExit"] == "trader"


def test_radar_uses_published_snapshot_history_filters_and_no_network_flag() -> None:
    snapshots = _Snapshots({"pve": _snapshot("pve", 1500)})
    service = MarketIntelligenceService(snapshots)  # type: ignore[arg-type]
    result = service.radar(
        RadarRequest(
            "pve",
            "robust_history",
            1,
            "2026-10-05T00:00:00Z",
            MarketFilters(query="alpha", category_ids=("armor",), min_offer_count=1),
        )
    ).to_dict()
    assert snapshots.calls == ["pve"]
    assert result["networkRequested"] is False
    assert result["status"] == "complete"
    rows = result["result"]["rows"]  # type: ignore[index]
    assert len(rows) == 1
    assert rows[0]["itemId"] == "item-a"
    assert rows[0]["priceRUB"] == 1500
    assert rows[0]["history"]["basisUsable"] is True
    assert rows[0]["low24hPriceRUB"] == 1500
    assert rows[0]["high24hPriceRUB"] == 1500
    assert rows[0]["changeLast48hPercent"] == "0.0000"
    assert rows[0]["sourceUTC"] == "2026-10-05T00:00:00Z"


def test_radar_projects_flea_level_and_profile_eligibility_without_equating_quote_to_access() -> None:
    base = _snapshot("pve", 1500)
    facts = tuple(replace(item, min_player_level=50) if item.item_id == "item-a" else item for item in base.items)

    def access(profile: PlayerProfile | None) -> dict[str, object]:
        snapshot = replace(base, items=facts, profile=profile)
        result = MarketIntelligenceService(_Snapshots({"pve": snapshot})).radar(  # type: ignore[arg-type]
            RadarRequest("pve", analysis_end_utc="2026-10-05T00:00:00Z", filters=MarketFilters(query="alpha"))
        )
        return result.to_dict()["result"]["rows"][0]  # type: ignore[index,no-any-return]

    locked = access(PlayerProfile("pve", level=1, allow_flea=True))
    assert locked["minPlayerLevel"] == 50
    assert locked["fleaAccess"] == "locked"
    assert access(PlayerProfile("pve", level=50, allow_flea=True))["fleaAccess"] == "accessible"
    assert access(PlayerProfile("pve", level=50, allow_flea=False))["fleaAccess"] == "locked"
    assert access(None)["fleaAccess"] == "unknown"


def test_price_gap_cash_and_barter_keep_both_exits_batch_rounding_and_stable_order() -> None:
    snapshots = _Snapshots({"pve": _snapshot("pve", 1500)})
    service = MarketIntelligenceService(snapshots)  # type: ignore[arg-type]
    analysis = service.price_gap(PriceGapRequest("pve", "quote_resale", quantity=5))
    rows = analysis.to_dict()["result"]["rows"]  # type: ignore[index]
    cash = next(row for row in rows if row["acquisitionRouteIdentity"] == "cash:item-a")
    assert cash["batchCount"] == 5
    assert cash["acquisitionCostRUB"] == 5000
    assert cash["fleaSale"] == {
        "available": True,
        "unitFeeRUB": 79,
        "feeRUB": 395,
        "formulaVersion": 1,
        "priceBasis": "last_low",
    }
    assert cash["traderResale"]["destination"]["unitRevenueRUB"] == 1600
    assert cash["recommendedExit"] == "trader"

    barter = next(row for row in rows if row["acquisitionRouteIdentity"] == "barter:item-a")
    assert barter["batchCount"] == 3
    assert barter["acquisitionCostRUB"] == 3300
    assert [row["quantity"] for row in barter["inputs"]] == [6, 3]
    assert barter["fleaSale"]["feeRUB"] == 474
    assert barter["recommendedExit"] == "trader"

    missing = next(row for row in rows if row["acquisitionRouteIdentity"] == "barter:item-b-missing")
    assert missing["acquisitionCostRUB"] is None
    assert missing["fleaSale"] is None
    assert missing["traderResale"] is None
    assert missing["recommendedExit"] is None
    assert "price_missing" in missing["missingReasons"]
    assert rows[-1] == missing


def test_flea_to_trader_uses_selected_flea_price_not_recursive_minimum() -> None:
    snapshots = _Snapshots({"pve": _snapshot("pve", 1500)})
    service = MarketIntelligenceService(snapshots)  # type: ignore[arg-type]
    analysis = service.price_gap(PriceGapRequest("pve", "flea_to_trader", filters=MarketFilters(query="Beta")))
    rows = analysis.to_dict()["result"]["rows"]  # type: ignore[index]
    assert [row["itemId"] for row in rows] == ["item-b"]
    assert rows[0]["acquisitionCostRUB"] == 1000
    assert rows[0]["traderResale"]["destination"]["unitRevenueRUB"] == 1200
    assert rows[0]["recommendedExit"] == "trader"


@pytest.mark.parametrize("view", ["quote_resale", "flea_to_trader"])
def test_market_queries_omit_yield_and_returns_including_nested_routes(view: str) -> None:
    service = MarketIntelligenceService(_Snapshots({"pve": _snapshot("pve", 1500)}))  # type: ignore[arg-type]
    gap = PriceGapRequest("pve", view, quantity=5)  # type: ignore[arg-type]

    def check(value: object) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                assert "profit" not in key.lower()
                assert key not in {"grossRUB", "netRevenueRUB", "producedCount", "outputCount", "surplusCount"}
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)

    for result in (service.radar(RadarRequest("pve", gap=gap)), service.price_gap(gap)):
        assert result.schema_version == 2
        check(result.to_dict())


@pytest.mark.parametrize(("recovery", "expected"), [(1420, "flea"), (1421, "flea"), (1422, "trader")])
def test_exit_compares_unit_quotes_and_prefers_flea_on_ties(recovery: int, expected: str) -> None:
    snap = _snapshot("pve", 1500)
    item = snap.item_map["item-a"]
    offer = replace(item.trader_sell_offers[0], price_rub=recovery)
    changed = replace(snap, items=(replace(item, trader_sell_offers=(offer,)), *snap.items[1:]))
    service = MarketIntelligenceService(_Snapshots({"pve": changed}))  # type: ignore[arg-type]
    result = service.price_gap(PriceGapRequest("pve", filters=MarketFilters(query="Alpha")))
    rows = result.to_dict()["result"]["rows"]  # type: ignore[index]
    assert [r["acquisitionCostRUB"] for r in rows] == [1000, 1100]
    assert all(r["recommendedExit"] == expected for r in rows)


def test_result_identity_changes_with_filters_generation_and_rules_but_not_input_order() -> None:
    pve = _snapshot("pve", 100)
    first = MarketIntelligenceService(_Snapshots({"pve": pve})).radar(  # type: ignore[arg-type]
        RadarRequest("pve", analysis_end_utc="2026-10-05T00:00:00Z", filters=MarketFilters(category_ids=("b", "a")))
    )
    reordered = MarketIntelligenceService(_Snapshots({"pve": pve})).radar(  # type: ignore[arg-type]
        RadarRequest("pve", analysis_end_utc="2026-10-05T00:00:00Z", filters=MarketFilters(category_ids=("a", "b")))
    )
    changed_filter = MarketIntelligenceService(_Snapshots({"pve": pve})).radar(  # type: ignore[arg-type]
        RadarRequest("pve", analysis_end_utc="2026-10-05T00:00:00Z", filters=MarketFilters(query="x"))
    )
    changed_generation = MarketIntelligenceService(  # type: ignore[arg-type]
        _Snapshots({"pve": replace(pve, context=_context("pve", "eco-pve-2"))})
    ).radar(RadarRequest("pve", analysis_end_utc="2026-10-05T00:00:00Z"))
    assert first.identity == reordered.identity
    assert changed_filter.identity != first.identity
    assert changed_generation.identity != first.identity


def test_price_gap_enforces_player_unlocks_and_capacity_but_theoretical_ignores_only_unlocks() -> None:
    snapshot = _snapshot("pve", 1500)
    locked_offer = TraderCashOffer(
        "pve",
        "item-a",
        "cash:locked",
        "mechanic",
        1000,
        required_trader_level=2,
        task_unlock_id="task-a",
        allowed_editions=("edge",),
        buy_limit=2,
    )
    graph = EconomyGraph("pve", snapshot.graph.flea_quotes, (locked_offer,), ())
    profile = PlayerProfile(
        "pve",
        trader_levels=(("mechanic", 1),),
        incomplete_task_ids=frozenset({"task-a"}),
        edition="standard",
    )
    locked = replace(snapshot, graph=graph, profile=profile)

    player = MarketIntelligenceService(_Snapshots({"pve": locked})).price_gap(  # type: ignore[arg-type]
        PriceGapRequest("pve", quantity=1)
    )
    player_row = player.to_dict()["result"]["rows"][0]  # type: ignore[index]
    assert player_row["acquisitionCostRUB"] is None
    assert player_row["missingReasons"] == [
        "edition_locked",
        "flea_exit_unavailable",
        "task_locked",
        "trader_exit_unavailable",
        "trader_level_locked",
    ]

    theoretical = MarketIntelligenceService(_Snapshots({"pve": locked})).price_gap(  # type: ignore[arg-type]
        PriceGapRequest("pve", quantity=1, availability_basis="theoretical")
    )
    assert theoretical.to_dict()["result"]["rows"][0]["acquisitionCostRUB"] == 1000  # type: ignore[index]
    over_limit = MarketIntelligenceService(_Snapshots({"pve": locked})).price_gap(  # type: ignore[arg-type]
        PriceGapRequest("pve", quantity=3, availability_basis="theoretical")
    )
    row = over_limit.to_dict()["result"]["rows"][0]  # type: ignore[index]
    assert row["acquisitionCostRUB"] is None
    assert "capacity_insufficient" in row["missingReasons"]


def test_quote_resale_keeps_trader_exit_when_output_has_no_flea_price() -> None:
    snapshot = _snapshot("pve", 1500)
    no_flea = MarketItemFact(
        "item-a",
        (("en", "Alpha"),),
        ("armor",),
        no_flea=True,
        base_price_rub=1000,
        flea_missing_reason="no_flea",
        trader_sell_offers=(TraderSellOffer("sell-a", "therapist", 1600, 1600, "RUB"),),
    )
    changed = replace(snapshot, items=(no_flea, *tuple(row for row in snapshot.items if row.item_id != "item-a")))

    analysis = MarketIntelligenceService(_Snapshots({"pve": changed})).price_gap(  # type: ignore[arg-type]
        PriceGapRequest("pve", quantity=1)
    )
    row = next(
        row
        for row in analysis.to_dict()["result"]["rows"]  # type: ignore[index]
        if row["acquisitionRouteIdentity"] == "cash:item-a"
    )
    assert row["fleaSale"] is None
    assert row["traderResale"]["destination"]["unitRevenueRUB"] == 1600
    assert row["recommendedExit"] == "trader"


def test_price_gap_confidence_filter_is_applied_to_flea_acquisition_view() -> None:
    snapshot = _snapshot("pve", 1500)
    analysis = MarketIntelligenceService(_Snapshots({"pve": snapshot})).price_gap(  # type: ignore[arg-type]
        PriceGapRequest("pve", "flea_to_trader", filters=MarketFilters(min_confidence="very_high"))
    )
    assert analysis.to_dict()["result"]["rowCount"] == 0  # type: ignore[index]


def test_radar_defaults_to_last_low_without_falling_back_to_average() -> None:
    snapshot = _snapshot("pve", 1500)
    first = replace(snapshot.item_map["item-a"], last_low_price_rub=1200)
    second = replace(snapshot.item_map["item-b"], last_low_price_rub=None)
    snapshots = _Snapshots({"pve": replace(snapshot, items=(first, second))})
    service = MarketIntelligenceService(snapshots)  # type: ignore[arg-type]
    result = service.radar(RadarRequest("pve")).to_dict()
    assert result["request"]["basis"] == "last_low"  # type: ignore[index]
    rows = result["result"]["rows"]  # type: ignore[index]
    assert [row["priceRUB"] for row in rows] == [1200, None]
    assert rows[1]["missingReason"] == "last_low_missing"


@pytest.mark.parametrize(
    ("basis", "expected"),
    [("last_low", 1200), ("robust_history", 1300), ("acquisition_cost", 1000)],
)
def test_radar_basis_selects_reference_and_filter_without_changing_latest_low(basis: str, expected: int) -> None:
    snapshot = _snapshot("pve", 1500)
    item = replace(snapshot.item_map["item-a"], last_low_price_rub=1200, history=_history("item-a", 1300))
    # The 1000 RUB cash quote beats both the 1100 RUB barter batch and the flea quote.
    snapshot = replace(snapshot, items=(item,))
    snapshots = _Snapshots({"pve": snapshot})
    service = MarketIntelligenceService(snapshots)  # type: ignore[arg-type]
    request = RadarRequest("pve", basis, 1, "2026-10-05T00:00:00Z")  # type: ignore[arg-type]
    row = service.radar(request).to_dict()["result"]["rows"][0]  # type: ignore[index]
    assert row["priceRUB"] == expected
    assert row["lastLowPriceRUB"] == 1200
    filtered = replace(request, filters=MarketFilters(min_price_rub=expected + 1))
    assert service.radar(filtered).payload["rowCount"] == 0
    assert snapshots.calls == ["pve", "pve"]


def test_radar_sort_filter_edges_and_request_identity_cover_all_public_choices() -> None:
    snapshot = _snapshot("pve", 100)
    service = MarketIntelligenceService(_Snapshots({"pve": snapshot}))  # type: ignore[arg-type]
    for sort_by in ("price", "offer_count", "confidence", "item_id"):
        analysis = service.radar(
            RadarRequest("pve", analysis_end_utc="2026-10-05T00:00:00Z", sort_by=sort_by)  # type: ignore[arg-type]
        )
        assert analysis.to_dict()["result"]["rowCount"] == 5  # type: ignore[index]

    for filters in (
        MarketFilters(query="absent"),
        MarketFilters(category_ids=("absent",)),
        MarketFilters(min_price_rub=10_000),
        MarketFilters(min_offer_count=1_000),
        MarketFilters(flea_state="no_flea"),
        MarketFilters(flea_state="missing", min_confidence="high"),
    ):
        assert (
            service.radar(RadarRequest("pve", analysis_end_utc="2026-10-05T00:00:00Z", filters=filters)).to_dict()[
                "result"
            ]["rowCount"]  # type: ignore[index]
            == 0
        )
    assert market_request_identity(RadarRequest("pve")) != market_request_identity(PriceGapRequest("pve"))


def test_price_gap_filters_duplicate_evidence_missing_quotes_and_absent_items() -> None:
    snapshot = _snapshot("pve", 1500)
    cash = snapshot.graph.trader_cash_offers[0]
    missing_cash = TraderCashOffer("pve", "item-b", "cash:missing", "mechanic", None, "quote_missing")
    ghost_cash = TraderCashOffer("pve", "ghost", "cash:ghost", "mechanic", 1)
    ghost_barter = BarterOffer(
        "pve",
        "ghost",
        "barter:ghost",
        "mechanic",
        1,
        (BarterRequirement("mat-a", 1),),
    )
    graph = EconomyGraph(
        "pve",
        snapshot.graph.flea_quotes,
        (cash, missing_cash, ghost_cash),
        (*snapshot.graph.barters, ghost_barter),
    )
    changed = replace(snapshot, graph=graph)
    service = MarketIntelligenceService(_Snapshots({"pve": changed}))  # type: ignore[arg-type]
    rows = service.price_gap(PriceGapRequest("pve")).to_dict()["result"]["rows"]  # type: ignore[index]
    assert sum(row["acquisitionRouteIdentity"] == "cash:item-a" for row in rows) == 1
    missing = next(row for row in rows if row["acquisitionRouteIdentity"] == "cash:missing")
    assert missing["acquisitionCostRUB"] is None
    assert "quote_missing" in missing["missingReasons"]

    cases = (
        MarketFilters(query="absent"),
        MarketFilters(category_ids=("absent",)),
        MarketFilters(flea_state="no_flea"),
        MarketFilters(flea_state="missing"),
        MarketFilters(min_price_rub=99_999),
        MarketFilters(min_offer_count=999),
    )
    for filters in cases:
        assert service.price_gap(PriceGapRequest("pve", filters=filters)).to_dict()["result"]["rowCount"] == 0  # type: ignore[index]


def test_market_uses_lazy_public_history_without_changing_desktop_snapshots() -> None:
    calls: list[tuple[str, str, str | None]] = []

    def read(mode: str, key: str, since: str | None) -> tuple[PublishedPriceHistoryPoint, ...]:
        calls.append((mode, key, since))
        return _history(key, 777)

    desktop = _snapshot("pve", 1500)
    public = replace(desktop, history_reader=read)
    service = MarketIntelligenceService(_Snapshots({"pve": public}))  # type: ignore[arg-type]
    request = RadarRequest(
        "pve",
        "robust_history",
        1,
        "2026-10-05T00:00:00Z",
        MarketFilters(query="alpha", category_ids=("armor",)),
    )
    result = service.radar(request).to_dict()
    rows = result["result"]["rows"]  # type: ignore[index]
    assert [r["priceRUB"] for r in rows] == [777]
    assert calls == [("pve", "item-a", "2026-10-03T00:00:00+00:00")]
    assert desktop.history_reader is None
    assert all(row.unit_price_rub == 1500 for row in next(i for i in desktop.items if i.item_id == "item-a").history)


def test_prepared_market_windows_match_live_radar_and_sale_in_both_modes() -> None:
    from tarkov_optimizer_cli.market_contracts import MarketWindow
    from tarkov_optimizer_cli.market_service import history_window

    for mode in ("pve", "pvp"):
        base = _snapshot(mode, 1500)

        def lookup(
            requested: str, key: str, start: str, end: str, *, snapshot: MarketModeSnapshot = base
        ) -> MarketWindow:
            assert requested == snapshot.mode
            return history_window(snapshot.item_map[key].history, snapshot.source_utc, start, end)

        accelerated = replace(base, window_reader=lookup)
        gap = PriceGapRequest(
            base.mode, sale_price_basis="robust_history", history_days=1, analysis_end_utc="2026-10-05T00:00:00Z"
        )
        req = RadarRequest(base.mode, "robust_history", 1, "2026-10-05T00:00:00Z", gap=gap)
        reference = MarketIntelligenceService(_Snapshots({base.mode: base}))  # type: ignore[arg-type]
        precomputed = MarketIntelligenceService(_Snapshots({base.mode: accelerated}))  # type: ignore[arg-type]
        assert precomputed.radar(req).to_dict() == reference.radar(req).to_dict()
        assert precomputed.price_gap(gap).to_dict() == reference.price_gap(gap).to_dict()
