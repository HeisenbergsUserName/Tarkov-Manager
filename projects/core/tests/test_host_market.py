"""Invariants shared by the read-only server and persistent headless host."""

import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.cli import _dispatch_price, _normalize_context_options, build_parser, run
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy import (
    BarterOffer,
    BarterRequirement,
    EconomyGraph,
    FleaQuote,
    GameMode,
    TraderCashOffer,
    resolve_joint_acquisition,
)
from tarkov_optimizer_cli.economy_evidence import EconomyEvidenceRepository, PublishedPriceHistoryPoint
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.market_repository import PublishedMarketRepository
from tarkov_optimizer_cli.market_service import MarketIntelligenceService, RadarRequest


def test_shared_capacity_across_barter_routes_and_fallbacks() -> None:
    market = EconomyGraph(
        "pve",
        trader_cash_offers=(TraderCashOffer("pve", "stock", "sale", "shop", 10, buy_limit=1),),
        barters=tuple(BarterOffer("pve", key, key, "shop", 1, (BarterRequirement("stock", 1),)) for key in ("a", "b")),
    )
    both = (("a", 1), ("b", 1))
    assert resolve_joint_acquisition(market, ()).cost_rub == 0
    with pytest.raises(ValueError, match="unique"):
        resolve_joint_acquisition(market, both + both)
    missing = resolve_joint_acquisition(market, (("unknown", 1),))
    assert missing.cost_rub is None and not missing.complete and missing.missing_items[0][0] == "unknown"
    blocked = resolve_joint_acquisition(market, both, availability_mode="ignore_unlocks")
    assert not blocked.complete and blocked.cost_rub is None
    assert blocked.missing_items == (("b", ("shared_limit_exceeded",)),)
    quotes = (FleaQuote("pve", "a", "high", 50), FleaQuote("pve", "b", "alt", 35))
    open_market = replace(market, flea_quotes=quotes)
    actual = resolve_joint_acquisition(open_market, both, availability_mode="ignore_unlocks")
    assert actual.complete and actual.optimality == "proven"
    assert actual.cost_rub == 45 and actual.capacity_usage == (("sale", 1),)
    assert actual == resolve_joint_acquisition(open_market, both[::-1], availability_mode="ignore_unlocks")


@pytest.fixture
def store(tmp_path: Path) -> DatabaseManager:
    db = DatabaseManager(tmp_path / "prices.db")
    db.initialize()
    CatalogRevisionPublisher(db).publish(
        stage_catalog(
            {
                "revisionId": "public-test",
                "items": [
                    {
                        "itemId": "sample",
                        "width": 1,
                        "height": 1,
                        "stackMaxSize": 1,
                        "basePrice": 2000,
                        "texts": {"en": {"name": "Example"}},
                    }
                ],
            }
        )
    )
    for mode, price in (("pve", 10), ("pvp", 200), ("pvps", 4000)):
        EconomyGenerationPublisher(db).publish(
            {
                "generationId": "feed-" + mode,
                "catalogRevisionId": "public-test",
                "mode": mode,
                "sourceFetchedAt": "2026-10-12T00:00:00Z",
                "quotes": [{"itemId": "sample", "source": "flea", "unitPriceRUB": price, "lastLowPriceRUB": price}],
                "priceHistory": [
                    {
                        "itemId": "sample",
                        "source": "flea",
                        "observedAt": "2026-10-11T23:00:00Z",
                        "unitPriceRUB": price,
                        "offerCount": 0,
                    }
                ],
            }
        )
    return db


def test_public_reader_is_bounded_by_mode_and_never_creates_a_route_cache(store: DatabaseManager) -> None:
    def reader(mode: str, key: str, since: str | None) -> tuple[PublishedPriceHistoryPoint, ...]:
        assert key == "sample" and since is not None
        return tuple(
            PublishedPriceHistoryPoint(
                key, "flea", f"2026-10-11T{hour:02d}:30:00Z", {"pve": 700, "pvp": 800, "pvps": 900}[mode], None, 8
            )
            for hour in range(0, 24, 2)
        )

    store.history_reader = reader
    service = MarketIntelligenceService(PublishedMarketRepository(store))
    modes: dict[GameMode, int] = {"pve": 700, "pvp": 800, "pvps": 900}
    for mode, price in modes.items():
        radar = service.radar(RadarRequest(mode, "robust_history", 1, "2026-10-12T00:00:00Z"))
        doc = json.loads(json.dumps(radar.to_dict()))
        row = doc["result"]["rows"][0]
        assert row["itemId"] == "sample" and row["priceRUB"] == price
        args = build_parser().parse_args(["price", "route", "sample", "--mode", mode, "--quantity", "1"])
        _normalize_context_options(args)
        result = _dispatch_price(store, args, cache_routes=False)
        assert "cache" not in result
        args = build_parser().parse_args(
            ["price", "sell", "sample", "--mode", mode, "--sale-price-basis", "robust_history"]
        )
        _normalize_context_options(args)
        sale = _dispatch_price(store, args, cache_routes=False)
        assert sale["saleHistory"] is not None
    with store.read_session() as db:
        for table in ("economy_routes", "platform_settings", "platform_results", "market_analyses"):
            assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
    store.history_reader = None
    assert EconomyEvidenceRepository(store).load_active("pvp").item_history("sample")[0].unit_price_rub == 200


@pytest.mark.parametrize("values", [("bad",), ("shop=x",), ("shop=-12",), ("shop=43", "shop=54")])
def test_quoted_trader_overrides_fail_without_writing(store: DatabaseManager, values: tuple[str, ...]) -> None:
    stderr = io.StringIO()
    args = ["--db", str(store.path), "--format", "json", "price", "sell", "sample", "--mode", "pve"]
    code = run([*args, *["--trader-sell=" + v for v in values]], stdout=io.StringIO(), stderr=stderr)
    assert code == 2 and json.loads(stderr.getvalue())["error"]["code"].startswith("trader_sell")


def test_broken_evidence_is_not_a_missing_quote(store: DatabaseManager) -> None:
    repo = EconomyEvidenceRepository(store)
    for mode, item in (("other", "sample"), ("pve", " "), ("pve", "missing")):
        with pytest.raises(AppError):
            repo.load_active(mode, item_id=item)
    with store.write_session() as db, db:
        db.execute("UPDATE economy_generations SET source_fetched_at='bad-time' WHERE mode='pve'")
    with pytest.raises(AppError) as caught:
        repo.load_active("pve")
    assert caught.value.code == "economy_time_invalid"
    assert repo.load_active("pvps", item_id="sample").price_history[0].unit_price_rub == 4000
