from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_evidence import EconomyEvidenceRepository
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher, normalize_generation
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.migrations import MIGRATIONS, SCHEMA_VERSION


def _manager(tmp_path: Path) -> DatabaseManager:
    manager = DatabaseManager(tmp_path / "evidence.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions("
            "revision_id, migration_legacy_hash, content_sha256, numeric_content_sha256, "
            "m2_eligible, source_label, created_at, active"
            ") VALUES ('cat-evidence', 'legacy', 'content', 'numeric', 1, 'test', 'now', 1)"
        )
        connection.executemany(
            "INSERT INTO catalog_items("
            "revision_id, item_id, content_sha256, source_path, raw_json, width, height, stack_max_size"
            ") VALUES ('cat-evidence', ?, 'hash', 'fixture', '{}', 1, 1, 1)",
            (("item-a",), ("item-b",)),
        )
        connection.commit()
    return manager


def _payload(generation_id: str = "eco-evidence-1", mode: str = "pve") -> dict[str, Any]:
    return {
        "generationId": generation_id,
        "catalogRevisionId": "cat-evidence",
        "mode": mode,
        "sourceFetchedAt": "2026-09-28T02:00:00Z",
        "quotes": [],
        "barters": [],
        "fees": [
            {
                "feeId": "fee-known",
                "itemId": "item-a",
                "count": 1,
                "requireAll": False,
                "basePriceRUB": 25,
                "sellPriceRUB": 25,
                "feeRUB": 2,
                "missingReason": None,
                "formulaVersion": 1,
            },
            {
                "feeId": "fee-missing",
                "itemId": "item-b",
                "count": 5,
                "requireAll": True,
                "basePriceRUB": None,
                "sellPriceRUB": 500,
                "feeRUB": None,
                "missingReason": "upstream_fee_missing",
                "formulaVersion": 1,
            },
        ],
        "priceHistory": [
            {
                "itemId": "item-a",
                "source": "flea",
                "observedAt": "2026-09-28T00:00:00Z",
                "unitPriceRUB": 100,
                "missingReason": None,
                "offerCount": 5,
            },
            {
                "itemId": "item-b",
                "source": "trader_cash",
                "observedAt": "2026-09-28T00:00:00Z",
                "unitPriceRUB": None,
                "missingReason": "history_not_found",
                "offerCount": None,
            },
        ],
        "traderSellOffers": [
            {
                "offerId": "sell-known",
                "itemId": "item-a",
                "traderId": "therapist",
                "priceRUB": 70,
                "originalPrice": 1,
                "currency": "USD",
                "legal": True,
                "missingReason": None,
                "unavailableReason": None,
            },
            {
                "offerId": "sell-missing",
                "itemId": "item-b",
                "traderId": "mechanic",
                "priceRUB": None,
                "originalPrice": None,
                "currency": "RUB",
                "legal": False,
                "missingReason": "trader_price_missing",
                "unavailableReason": "trader_locked",
            },
        ],
    }


def _normalize(payload: object) -> object:
    return normalize_generation(
        payload,
        expected_catalog_revision_id="cat-evidence",
        catalog_item_ids=frozenset({"item-a", "item-b"}),
    )


def test_publisher_persists_typed_fee_and_history_and_repository_reads_active(tmp_path: Path) -> None:
    manager = _manager(tmp_path)

    result = EconomyGenerationPublisher(manager).publish(_payload())
    evidence = EconomyEvidenceRepository(manager).load_active("pve")

    assert result["feeCount"] == 2
    assert result["priceHistoryCount"] == 2
    assert result["traderSellOfferCount"] == 2
    assert (evidence.mode, evidence.generation_id, evidence.catalog_revision_id) == (
        "pve",
        "eco-evidence-1",
        "cat-evidence",
    )
    assert [fee.fee_id for fee in evidence.fees] == ["fee-known", "fee-missing"]
    assert evidence.fees[0].fee_rub == 2
    assert evidence.fees[1].fee_rub is None
    assert evidence.fees[1].missing_reason == "upstream_fee_missing"
    assert evidence.price_history[0].unit_price_rub == 100
    assert evidence.price_history[1].unit_price_rub is None
    assert evidence.price_history[1].missing_reason == "history_not_found"
    assert evidence.trader_sell_offers[0].price_rub == 70
    assert evidence.trader_sell_offers[0].original_price == 1
    assert evidence.trader_sell_offers[1].price_rub is None
    assert evidence.trader_sell_offers[1].missing_reason == "trader_price_missing"
    assert evidence.trader_sell_offers[1].unavailable_reason == "trader_locked"
    item_evidence = EconomyEvidenceRepository(manager).load_active("pve", item_id="item-a")
    assert item_evidence.fees == (evidence.fees[0],)
    assert item_evidence.trader_sell_offers == (evidence.trader_sell_offers[0],)


def test_fee_and_history_are_part_of_canonical_numeric_content_identity() -> None:
    first = _payload()
    reordered = json.loads(json.dumps(first))
    reordered["fees"].reverse()
    reordered["priceHistory"].reverse()
    reordered["traderSellOffers"].reverse()
    changed = json.loads(json.dumps(first))
    changed["fees"][0]["feeRUB"] = 3

    assert _normalize(first).content_hash == _normalize(reordered).content_hash  # type: ignore[attr-defined]
    assert _normalize(first).content_hash != _normalize(changed).content_hash  # type: ignore[attr-defined]


def test_failure_before_active_switch_rolls_back_all_evidence(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    publisher = EconomyGenerationPublisher(manager)
    publisher.publish(_payload("old"))

    with pytest.raises(RuntimeError, match="injected failure"):
        publisher.publish(_payload("failed"), failure_point="before_active_switch")

    with manager.read_session() as connection:
        generations = connection.execute(
            "SELECT generation_id, active FROM economy_generations ORDER BY generation_id"
        ).fetchall()
        counts = (
            int(connection.execute("SELECT COUNT(*) FROM economy_fees").fetchone()[0]),
            int(connection.execute("SELECT COUNT(*) FROM economy_price_history").fetchone()[0]),
            int(connection.execute("SELECT COUNT(*) FROM economy_trader_sell_offers").fetchone()[0]),
        )
    assert [(str(row[0]), int(row[1])) for row in generations] == [("old", 1)]
    assert counts == (2, 2, 2)


def test_modes_publish_and_read_independently(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    publisher = EconomyGenerationPublisher(manager)
    publisher.publish(_payload("pve-gen", "pve"))
    pvp = _payload("pvp-gen", "pvp")
    pvp["fees"][0]["feeRUB"] = 9
    pvp["traderSellOffers"][0]["priceRUB"] = 90
    publisher.publish(pvp)

    assert EconomyEvidenceRepository(manager).load_active("pve").fees[0].fee_rub == 2
    assert EconomyEvidenceRepository(manager).load_active("pvp").fees[0].fee_rub == 9
    assert EconomyEvidenceRepository(manager).load_active("pve").trader_sell_offers[0].price_rub == 70
    assert EconomyEvidenceRepository(manager).load_active("pvp").trader_sell_offers[0].price_rub == 90


@pytest.mark.parametrize(
    ("path", "value", "code"),
    (
        (("fees", 0, "feeRUB"), None, "stable_id_invalid"),
        (("fees", 0, "count"), True, "integer_required"),
        (("fees", 0, "requireAll"), 0, "boolean_required"),
        (("fees", 0, "itemId"), "missing", "economy_item_unknown"),
        (("fees", 0, "formulaVersion"), 0, "integer_out_of_range"),
        (("priceHistory", 0, "observedAt"), "2026-09-28T00:00:00+08:00", "source_time_invalid"),
        (("priceHistory", 0, "offerCount"), True, "integer_required"),
        (("priceHistory", 0, "source"), "craft", "economy_source_invalid"),
        (("traderSellOffers", 0, "itemId"), "missing", "economy_item_unknown"),
        (("traderSellOffers", 0, "traderId"), " ", "stable_id_invalid"),
        (("traderSellOffers", 0, "priceRUB"), True, "integer_required"),
        (("traderSellOffers", 0, "originalPrice"), -1, "integer_out_of_range"),
        (("traderSellOffers", 0, "legal"), 1, "boolean_required"),
        (("traderSellOffers", 0, "unavailableReason"), "locked", "trader_sell_availability_conflict"),
    ),
)
def test_typed_evidence_validation_fails_closed(
    path: tuple[str, int, str],
    value: object,
    code: str,
) -> None:
    payload = json.loads(json.dumps(_payload()))
    collection, index, field = path
    payload[collection][index][field] = value
    if collection == "fees" and field == "feeRUB":
        payload[collection][index]["missingReason"] = None
    with pytest.raises(AppError) as caught:
        _normalize(payload)
    assert caught.value.code == code


def test_duplicate_and_value_missing_conflicts_fail_closed() -> None:
    duplicate_fee = json.loads(json.dumps(_payload()))
    duplicate_fee["fees"].append(duplicate_fee["fees"][0])
    with pytest.raises(AppError) as fee_error:
        _normalize(duplicate_fee)
    assert fee_error.value.code == "economy_fee_duplicate"

    duplicate_history = json.loads(json.dumps(_payload()))
    duplicate_history["priceHistory"].append(duplicate_history["priceHistory"][0])
    with pytest.raises(AppError) as history_error:
        _normalize(duplicate_history)
    assert history_error.value.code == "economy_price_history_duplicate"

    conflict = json.loads(json.dumps(_payload()))
    conflict["priceHistory"][0]["missingReason"] = "must-not-coexist"
    with pytest.raises(AppError) as conflict_error:
        _normalize(conflict)
    assert conflict_error.value.code == "quote_value_conflict"

    duplicate_sell = json.loads(json.dumps(_payload()))
    duplicate_sell["traderSellOffers"].append(duplicate_sell["traderSellOffers"][0])
    with pytest.raises(AppError) as sell_error:
        _normalize(duplicate_sell)
    assert sell_error.value.code == "economy_trader_sell_duplicate"

    missing_sell_reason = json.loads(json.dumps(_payload()))
    missing_sell_reason["traderSellOffers"][0]["priceRUB"] = None
    missing_sell_reason["traderSellOffers"][0]["missingReason"] = None
    with pytest.raises(AppError) as missing_reason_error:
        _normalize(missing_sell_reason)
    assert missing_reason_error.value.code == "stable_id_invalid"

    conflicting_sell = json.loads(json.dumps(_payload()))
    conflicting_sell["traderSellOffers"][0]["missingReason"] = "must-not-coexist"
    with pytest.raises(AppError) as sell_conflict_error:
        _normalize(conflicting_sell)
    assert sell_conflict_error.value.code == "quote_value_conflict"

    unavailable_missing = json.loads(json.dumps(_payload()))
    unavailable_missing["traderSellOffers"][1]["unavailableReason"] = None
    with pytest.raises(AppError) as unavailable_error:
        _normalize(unavailable_missing)
    assert unavailable_error.value.code == "stable_id_invalid"


def test_v5_migration_preserves_v4_fee_and_history_rows(tmp_path: Path) -> None:
    database = tmp_path / "v4.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        for version in range(1, 5):
            connection.executescript(MIGRATIONS[version])
            connection.execute(
                "INSERT INTO platform_schema_migrations(version, applied_at) VALUES (?, 'now')",
                (version,),
            )
            connection.execute(f"PRAGMA user_version={version}")
        connection.execute(
            "INSERT INTO catalog_revisions("
            "revision_id, migration_legacy_hash, content_sha256, numeric_content_sha256, "
            "m2_eligible, source_label, created_at, active"
            ") VALUES ('cat', 'legacy', 'content', 'numeric', 1, 'test', 'now', 1)"
        )
        connection.execute(
            "INSERT INTO catalog_items("
            "revision_id, item_id, content_sha256, source_path, raw_json, width, height, stack_max_size"
            ") VALUES ('cat', 'item', 'hash', 'fixture', '{}', 1, 1, 1)"
        )
        connection.execute(
            "INSERT INTO economy_generations("
            "generation_id, catalog_revision_id, mode, content_sha256, source_fetched_at, "
            "source_label, published_at, active"
            ") VALUES ('gen', 'cat', 'pve', 'hash', '2026-09-28T00:00:00Z', 'test', 'now', 1)"
        )
        connection.execute(
            "INSERT INTO economy_fees("
            "generation_id, mode, catalog_revision_id, fee_id, item_id, quantity, fee_rub, evidence_json"
            ") VALUES ('gen', 'pve', 'cat', 'fee', 'item', 1, 6, '{}')"
        )
        connection.execute(
            "INSERT INTO economy_price_history("
            "generation_id, mode, catalog_revision_id, item_id, source, observed_at, unit_price_rub"
            ") VALUES ('gen', 'pve', 'cat', 'item', 'flea', '2026-09-28T00:00:00Z', 100)"
        )

    result = DatabaseManager(database).initialize()

    assert result["schemaBefore"] == 4
    assert result["schemaVersion"] == SCHEMA_VERSION
    with sqlite3.connect(database) as connection:
        fee_row = connection.execute("SELECT count, fee_rub, require_all, formula_version FROM economy_fees").fetchone()
        assert fee_row == (
            1,
            6,
            0,
            1,
        )
        assert connection.execute(
            "SELECT unit_price_rub, missing_reason, offer_count FROM economy_price_history"
        ).fetchone() == (100, None, None)
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'economy_trader_sell_offers'"
        ).fetchone() == ("economy_trader_sell_offers",)


def test_repository_rejects_unknown_item_and_cross_mode_corruption(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    EconomyGenerationPublisher(manager).publish(_payload())
    with pytest.raises(AppError) as missing:
        EconomyEvidenceRepository(manager).load_active("pve", item_id="not-in-catalog")
    assert missing.value.code == "economy_item_missing"

    connection = sqlite3.connect(manager.path)
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("UPDATE economy_fees SET mode = 'pvp' WHERE fee_id = 'fee-known'")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(AppError) as scope:
        EconomyEvidenceRepository(manager).load_active("pve")
    assert scope.value.code == "economy_scope_mismatch"


@pytest.mark.parametrize(
    ("offer_id", "price_rub", "legal", "missing_reason", "unavailable_reason"),
    (
        ("missing-price-reason", None, 1, None, None),
        ("illegal-without-reason", 10, 0, None, None),
        ("legal-with-block-reason", 10, 1, None, "buy_prohibited"),
    ),
)
def test_v6_schema_enforces_price_and_availability_pairs(
    tmp_path: Path,
    offer_id: str,
    price_rub: int | None,
    legal: int,
    missing_reason: str | None,
    unavailable_reason: str | None,
) -> None:
    manager = _manager(tmp_path)
    EconomyGenerationPublisher(manager).publish(_payload())
    with manager.write_session() as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO economy_trader_sell_offers("
            "generation_id, mode, catalog_revision_id, offer_id, item_id, trader_id, price_rub, "
            "original_price, currency, legal, missing_reason, unavailable_reason"
            ") VALUES ('eco-evidence-1', 'pve', 'cat-evidence', ?, 'item-a', 'trader', ?, NULL, "
            "'RUB', ?, ?, ?)",
            (offer_id, price_rub, legal, missing_reason, unavailable_reason),
        )
