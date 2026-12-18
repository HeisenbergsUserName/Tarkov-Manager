from __future__ import annotations

from pathlib import Path

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy import EconomyGraph, FleaQuote
from tarkov_optimizer_cli.economy_evidence import PublishedEconomyEvidence, PublishedFeeEvidence
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.economy_repository import ComputationContext, LoadedEconomy
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.market_repository import (
    PublishedMarketRepository,
    _base_prices,
    _flea_projection,
    _item_fact,
    _same_generation,
)
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _published_manager(tmp_path: Path) -> DatabaseManager:
    manager = DatabaseManager(tmp_path / "market-repository.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions("
            "revision_id,migration_legacy_hash,source_manifest_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active"
            ") VALUES ('cat-market','legacy',NULL,'content','numeric',1,'fixture','now',1)"
        )
        connection.executemany(
            "INSERT INTO catalog_items("
            "revision_id,item_id,content_sha256,source_path,raw_json,width,height,stack_max_size"
            ") VALUES ('cat-market',?,'hash','fixture',?,1,1,1)",
            (
                ("item-a", '{"lastLowPrice":999999,"name":"must-not-be-read"}'),
                ("material-a", '{"basePrice":275}'),
                ("missing-flea", "{}"),
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_texts(revision_id,item_id,locale,name,short_name,description) "
            "VALUES ('cat-market',?,?,?,NULL,NULL)",
            (("item-a", "en", "Alpha"), ("item-a", "zh-CN", "阿尔法")),
        )
        connection.execute(
            "INSERT INTO catalog_relationships("
            "revision_id,source_item_id,relation_type,target_kind,target_id,slot_id"
            ") VALUES ('cat-market','item-a','category','category','armor','')"
        )
        connection.commit()
    EconomyGenerationPublisher(manager).publish(
        {
            "generationId": "eco-market-pve",
            "catalogRevisionId": "cat-market",
            "mode": "pve",
            "sourceFetchedAt": "2026-10-05T00:00:00Z",
            "quotes": [
                {
                    "itemId": "item-a",
                    "source": "flea",
                    "evidenceKey": "current",
                    "unitPriceRUB": 1200,
                    "lastLowPriceRUB": 1500,
                    "avg24hPriceRUB": 1200,
                    "offerCount": 11,
                    "minPlayerLevel": 15,
                    "noFlea": False,
                },
                {
                    "itemId": "item-a",
                    "source": "trader_cash",
                    "evidenceKey": "mechanic-cash",
                    "unitPriceRUB": 1000,
                    "traderId": "mechanic",
                    "requiredTraderLevel": 2,
                    "taskUnlockId": None,
                    "allowedEditions": [],
                    "buyLimit": 5,
                },
                {
                    "itemId": "material-a",
                    "source": "flea",
                    "evidenceKey": "current",
                    "unitPriceRUB": 400,
                    "lastLowPriceRUB": 400,
                    "avg24hPriceRUB": 420,
                    "offerCount": 8,
                    "minPlayerLevel": None,
                    "noFlea": False,
                },
            ],
            "barters": [
                {
                    "barterId": "mechanic-barter",
                    "outputItemId": "item-a",
                    "outputCount": 2,
                    "traderId": "mechanic",
                    "requiredTraderLevel": 2,
                    "taskUnlockId": None,
                    "allowedEditions": [],
                    "buyLimit": 3,
                    "requirements": [{"itemId": "material-a", "quantity": 2}],
                }
            ],
            "fees": [
                {
                    "feeId": "fee-item-a",
                    "itemId": "item-a",
                    "count": 1,
                    "requireAll": False,
                    "basePriceRUB": 1000,
                    "sellPriceRUB": 1500,
                    "feeRUB": 79,
                    "missingReason": None,
                    "formulaVersion": 1,
                }
            ],
            "priceHistory": [
                {
                    "itemId": "item-a",
                    "source": "flea",
                    "observedAt": "2026-10-04T22:00:00Z",
                    "unitPriceRUB": 1400,
                    "missingReason": None,
                    "offerCount": 10,
                }
            ],
            "traderSellOffers": [
                {
                    "offerId": "sell-item-a",
                    "itemId": "item-a",
                    "traderId": "therapist",
                    "priceRUB": 1600,
                    "originalPrice": 1600,
                    "currency": "RUB",
                    "legal": True,
                    "missingReason": None,
                    "unavailableReason": None,
                }
            ],
        }
    )
    return manager


def test_repository_projects_only_typed_published_facts_and_preserves_missing(tmp_path: Path) -> None:
    snapshot = PublishedMarketRepository(_published_manager(tmp_path)).load("pve", price_mode="avg24h")

    assert snapshot.mode == "pve"
    assert snapshot.context.economy_generation == "eco-market-pve"
    assert snapshot.source_utc == "2026-10-05T00:00:00Z"
    alpha = snapshot.item_map["item-a"]
    assert alpha.names == (("en", "Alpha"), ("zh-CN", "阿尔法"))
    assert alpha.category_ids == ("armor",)
    assert alpha.min_player_level == 15
    assert (alpha.last_low_price_rub, alpha.avg_24h_price_rub, alpha.offer_count) == (1500, 1200, 11)
    assert alpha.base_price_rub == 1000
    assert snapshot.item_map["material-a"].base_price_rub == 275
    assert snapshot.item_map["missing-flea"].base_price_rub is None
    assert alpha.history[0].unit_price_rub == 1400
    assert alpha.trader_sell_offers[0].price_rub == 1600
    assert snapshot.item_map["missing-flea"].last_low_price_rub is None
    assert snapshot.item_map["missing-flea"].flea_missing_reason == "flea_record_missing"
    assert snapshot.item_map["item-a"].name("fr") == "Alpha"


def test_repository_mode_isolation_fails_closed_when_requested_mode_is_absent(tmp_path: Path) -> None:
    repository = PublishedMarketRepository(_published_manager(tmp_path))

    with pytest.raises(AppError) as caught:
        repository.load("pvp")

    assert caught.value.code == "economy_generation_missing"


def test_repository_rejects_ineligible_catalog_without_reading_raw_json(tmp_path: Path) -> None:
    manager = _published_manager(tmp_path)
    with manager.write_session() as connection:
        connection.execute("UPDATE catalog_revisions SET m2_eligible=0 WHERE revision_id='cat-market'")
        connection.commit()

    with pytest.raises(AppError) as caught:
        PublishedMarketRepository(manager).load("pve")

    assert caught.value.code == "economy_catalog_ineligible"


def test_repository_projection_helpers_fail_closed_on_generation_and_fact_conflicts() -> None:
    context = ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "cat",
        "eco",
        None,
        "market-intelligence-v2",
        (("disabledItemsRevision", 0),),
    )
    loaded = LoadedEconomy(EconomyGraph("pve"), context, None, "2026-10-05T00:00:00Z")
    drifted = PublishedEconomyEvidence("other", "cat", "pve", "2026-10-05T00:00:00Z", (), (), ())
    with pytest.raises(AppError) as drift:
        _same_generation(loaded, drifted)
    assert drift.value.code == "market_snapshot_changed"

    conflicting = LoadedEconomy(
        EconomyGraph(
            "pve",
            (
                FleaQuote("pve", "item", "flea:a", 100, last_low_price_rub=100),
                FleaQuote("pve", "item", "flea:b", 200, last_low_price_rub=200),
            ),
        ),
        context,
        None,
        "2026-10-05T00:00:00Z",
    )
    with pytest.raises(AppError) as flea:
        _flea_projection(conflicting)
    assert flea.value.code == "market_flea_quote_ambiguous"

    conflicting_level = LoadedEconomy(
        EconomyGraph(
            "pve",
            (
                FleaQuote("pve", "item", "flea:a", 100, min_player_level=15, last_low_price_rub=100),
                FleaQuote("pve", "item", "flea:b", 100, min_player_level=50, last_low_price_rub=100),
            ),
        ),
        context,
        None,
        "2026-10-05T00:00:00Z",
    )
    with pytest.raises(AppError) as flea_level:
        _flea_projection(conflicting_level)
    assert flea_level.value.code == "market_flea_quote_ambiguous"

    evidence = PublishedEconomyEvidence(
        "eco",
        "cat",
        "pve",
        "2026-10-05T00:00:00Z",
        (
            PublishedFeeEvidence("a", "item", 1, False, 100, 100, 1, None, 1),
            PublishedFeeEvidence("b", "item", 1, False, 200, 100, 1, None, 1),
        ),
        (),
        (),
    )
    with pytest.raises(AppError) as fee:
        _base_prices(evidence)
    assert fee.value.code == "market_fee_basis_ambiguous"
    with pytest.raises(TypeError, match="PublishedPriceHistoryPoint"):
        _item_fact("item", (), (), None, None, (), (object(),))
