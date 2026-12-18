from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_publisher import EconomyGeneration, EconomyGenerationPublisher, normalize_generation
from tarkov_optimizer_cli.economy_repository import EconomyRepository
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.importer import LegacyImporter


def _payload() -> dict[str, Any]:
    return {
        "generationId": "eco-pve-001",
        "catalogRevisionId": "cat-fixture-001",
        "mode": "pve",
        "sourceFetchedAt": "2026-09-28T00:00:00Z",
        "quotes": [
            {"itemId": "fixture-part", "source": "flea", "unitPriceRUB": 100},
            {
                "itemId": "fixture-base",
                "source": "trader_cash",
                "traderId": "fixture-trader",
                "unitPriceRUB": None,
                "missingReason": "quote_unavailable",
            },
        ],
    }


def _normalize(payload: object) -> EconomyGeneration:
    return normalize_generation(
        payload,
        expected_catalog_revision_id="cat-fixture-001",
        catalog_item_ids=frozenset({"fixture-base", "fixture-part"}),
    )


def test_normalizes_in_stable_order_and_hash_ignores_generation_identity() -> None:
    first = _payload()
    second = _payload()
    second["generationId"] = "eco-pve-002"
    second["sourceFetchedAt"] = "2026-09-28T01:00:00+00:00"
    second["quotes"] = list(reversed(second["quotes"]))

    normalized = _normalize(first)
    refreshed = _normalize(second)

    assert [quote.item_id for quote in normalized.quotes] == ["fixture-base", "fixture-part"]
    assert normalized.content_hash == refreshed.content_hash
    assert normalized.generation_id != refreshed.generation_id
    assert refreshed.source_fetched_at == "2026-09-28T01:00:00Z"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"mode": "arena"}, "mode_invalid"),
        ({"catalogRevisionId": "other"}, "catalog_revision_mismatch"),
        ({"sourceFetchedAt": "2026-09-28T08:00:00+08:00"}, "source_time_invalid"),
        ({"sourceFetchedAt": "not-a-time"}, "source_time_invalid"),
        ({"quotes": {}}, "economy_quotes_invalid"),
    ],
)
def test_rejects_invalid_generation(change: dict[str, Any], code: str) -> None:
    payload = {**_payload(), **change}
    with pytest.raises(AppError) as caught:
        _normalize(payload)
    assert caught.value.code == code


@pytest.mark.parametrize(
    ("quote", "code"),
    [
        ({"itemId": "missing", "source": "flea", "unitPriceRUB": 1}, "economy_item_unknown"),
        ({"itemId": "fixture-part", "source": "craft", "unitPriceRUB": 1}, "economy_source_invalid"),
        ({"itemId": "fixture-part", "source": "flea", "unitPriceRUB": 1.5}, "integer_required"),
        ({"itemId": "fixture-part", "source": "flea", "unitPriceRUB": True}, "integer_required"),
        ({"itemId": "fixture-part", "source": "flea", "unitPriceRUB": -1}, "integer_out_of_range"),
        (
            {"itemId": "fixture-part", "source": "flea", "unitPriceRUB": 1, "missingReason": "missing"},
            "quote_value_conflict",
        ),
        ({"itemId": "fixture-part", "source": "flea", "unitPriceRUB": None}, "stable_id_invalid"),
        (
            {"itemId": "fixture-part", "source": "flea", "unitPriceRUB": 1, "lastLowPriceRUB": 0},
            "integer_out_of_range",
        ),
        (
            {"itemId": "fixture-part", "source": "flea", "unitPriceRUB": 1, "offerCount": -1},
            "integer_out_of_range",
        ),
    ],
)
def test_rejects_invalid_quotes(quote: object, code: str) -> None:
    payload = _payload()
    payload["quotes"] = [quote]
    with pytest.raises(AppError) as caught:
        _normalize(payload)
    assert caught.value.code == code


def test_rejects_duplicate_item_source() -> None:
    payload = _payload()
    payload["quotes"] = [payload["quotes"][0], payload["quotes"][0]]
    with pytest.raises(AppError) as caught:
        _normalize(payload)
    assert caught.value.code == "economy_quote_duplicate"


def test_minimal_golden_mode_prices_are_isolated() -> None:
    fixture_path = Path(__file__).parents[3] / "docs" / "development" / "golden" / "m2-catalog-economy-minimal.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    prices: dict[str, int | None] = {}
    hashes: dict[str, str] = {}
    for source in fixture["economy"]:
        payload = {**source, "sourceFetchedAt": "2026-09-28T00:00:00Z"}
        generation = _normalize(payload)
        prices[generation.mode] = generation.quotes[0].unit_price_rub
        hashes[generation.mode] = generation.content_hash
    assert prices == fixture["expected"]["modePricesRUB"]
    assert len(set(hashes.values())) == 3


def test_payload_and_quote_must_be_objects() -> None:
    with pytest.raises(AppError, match="JSON object"):
        _normalize([])
    payload = _payload()
    payload["quotes"] = [[]]
    with pytest.raises(AppError) as caught:
        _normalize(payload)
    assert caught.value.code == "economy_quote_invalid"


def test_stable_identity_is_trimmed_and_empty_expected_revision_is_rejected() -> None:
    payload = _payload()
    payload["generationId"] = " eco-pve-trimmed "
    payload["quotes"][0]["itemId"] = " fixture-part "
    normalized = _normalize(payload)
    assert normalized.generation_id == "eco-pve-trimmed"
    assert normalized.quotes[-1].item_id == "fixture-part"
    with pytest.raises(AppError) as caught:
        normalize_generation(payload, expected_catalog_revision_id=" ", catalog_item_ids=frozenset())
    assert caught.value.code == "stable_id_invalid"


def _published_manager(tmp_path: Path, legacy_source_factory: Any) -> tuple[DatabaseManager, str]:
    manager = DatabaseManager(tmp_path / "economy.sqlite3")
    manager.initialize()
    source = legacy_source_factory()
    item_b_path = source / "items" / "category-root" / "fixture-b.json"
    item_b = json.loads(item_b_path.read_text(encoding="utf-8"))
    item_b["stackMaxSize"] = 1
    item_b_path.write_text(json.dumps(item_b, ensure_ascii=False, indent=2), encoding="utf-8")
    imported = LegacyImporter(manager).run(source, apply=True)
    assert imported["m2Eligible"] is True
    return manager, str(imported["revisionId"])


def _publish_payload(generation_id: str, revision_id: str, mode: str, price: int = 100) -> dict[str, Any]:
    return {
        "generationId": generation_id,
        "catalogRevisionId": revision_id,
        "mode": mode,
        "sourceFetchedAt": "2026-09-28T00:00:00Z",
        "quotes": [{"itemId": "fixture-a", "source": "flea", "unitPriceRUB": price}],
    }


def test_publisher_switches_only_requested_mode(
    tmp_path: Path,
    legacy_source_factory: Any,
) -> None:
    manager, revision_id = _published_manager(tmp_path, legacy_source_factory)
    publisher = EconomyGenerationPublisher(manager)
    first = publisher.publish(_publish_payload("pve-1", revision_id, "pve", 100))
    publisher.publish(_publish_payload("pvp-1", revision_id, "pvp", 200))
    refreshed = publisher.publish(_publish_payload("pve-2", revision_id, "pve", 100))

    with manager.read_session() as connection:
        active = connection.execute(
            "SELECT mode, generation_id FROM economy_generations WHERE active = 1 ORDER BY mode"
        ).fetchall()
        old_active = connection.execute(
            "SELECT active FROM economy_generations WHERE generation_id = 'pve-1'"
        ).fetchone()
    assert [(str(row[0]), str(row[1])) for row in active] == [("pve", "pve-2"), ("pvp", "pvp-1")]
    assert old_active is not None and int(old_active[0]) == 0
    assert first["contentHash"] == refreshed["contentHash"]
    assert refreshed["quoteCount"] == 1
    assert manager.status()["activeEconomyGenerations"] == {"pve": "pve-2", "pvp": "pvp-1"}


@pytest.mark.parametrize("failure_point", ["after_staging", "before_active_switch"])
def test_publish_failure_rolls_back_candidate_and_active_pointer(
    tmp_path: Path,
    legacy_source_factory: Any,
    failure_point: Any,
) -> None:
    manager, revision_id = _published_manager(tmp_path, legacy_source_factory)
    publisher = EconomyGenerationPublisher(manager)
    publisher.publish(_publish_payload("pve-old", revision_id, "pve"))

    with pytest.raises(RuntimeError, match="injected failure"):
        publisher.publish(
            _publish_payload("pve-new", revision_id, "pve", 101),
            failure_point=failure_point,
        )

    with manager.read_session() as connection:
        rows = connection.execute(
            "SELECT generation_id, active FROM economy_generations ORDER BY generation_id"
        ).fetchall()
    assert [(str(row[0]), int(row[1])) for row in rows] == [("pve-old", 1)]


def test_publish_rejects_unknown_catalog_and_duplicate_generation(
    tmp_path: Path,
    legacy_source_factory: Any,
) -> None:
    manager, revision_id = _published_manager(tmp_path, legacy_source_factory)
    publisher = EconomyGenerationPublisher(manager)
    publisher.publish(_publish_payload("pve-1", revision_id, "pve"))
    with pytest.raises(AppError) as duplicate:
        publisher.publish(_publish_payload("pve-1", revision_id, "pve"))
    assert duplicate.value.code == "economy_generation_conflict"

    unknown = _publish_payload("pve-2", "missing-revision", "pve")
    with pytest.raises(AppError) as missing:
        publisher.publish(unknown)
    assert missing.value.code == "catalog_revision_unknown"


def _typed_manager(tmp_path: Path) -> DatabaseManager:
    manager = DatabaseManager(tmp_path / "typed-economy.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions("
            "revision_id, migration_legacy_hash, source_manifest_hash, content_sha256, "
            "numeric_content_sha256, m2_eligible, source_label, created_at, active"
            ") VALUES ('cat-fixture-001', 'legacy', NULL, 'content', 'numeric', 1, 'test', 'now', 1)"
        )
        connection.executemany(
            "INSERT INTO catalog_items("
            "revision_id, item_id, content_sha256, source_path, raw_json, width, height, stack_max_size"
            ") VALUES ('cat-fixture-001', ?, 'hash', 'fixture', '{}', 1, 1, 1)",
            (("fixture-base",), ("fixture-part",)),
        )
        connection.commit()
    return manager


def _typed_golden() -> dict[str, Any]:
    fixture_path = Path(__file__).parents[3] / "docs" / "development" / "golden" / "m2-economy-typed-routes.json"
    return cast(dict[str, Any], json.loads(fixture_path.read_text(encoding="utf-8")))


def test_typed_golden_publishes_and_repository_loads_complete_graph(tmp_path: Path) -> None:
    fixture = _typed_golden()
    manager = _typed_manager(tmp_path)

    published = EconomyGenerationPublisher(manager).publish(fixture["generation"])
    loaded = EconomyRepository(manager).load_active("pve")

    assert published["quoteCount"] == fixture["expected"]["quoteCount"]
    assert published["barterCount"] == fixture["expected"]["barterCount"]
    assert published["barterInputCount"] == fixture["expected"]["barterInputCount"]
    route_ids = sorted(
        [quote.route_id for quote in loaded.graph.flea_quotes]
        + [offer.route_id for offer in loaded.graph.trader_cash_offers]
        + [barter.route_id for barter in loaded.graph.barters]
    )
    assert route_ids == sorted(fixture["expected"]["routeIds"])
    flea = loaded.graph.flea_quotes[0]
    assert (flea.min_player_level, flea.no_flea) == (15, False)
    trader = loaded.graph.trader_cash_offers[0]
    assert (trader.trader_id, trader.required_trader_level, trader.buy_limit) == ("prapor", 2, 1)
    barter = loaded.graph.barters[0]
    assert (barter.output_item_id, barter.output_quantity, barter.trader_id) == ("fixture-part", 2, "prapor")
    assert [(item.item_id, item.quantity) for item in barter.requirements] == [("fixture-base", 1)]
    with manager.read_session() as connection:
        evidence = {
            str(row[0])
            for row in connection.execute(
                "SELECT evidence_json FROM economy_quotes UNION ALL SELECT evidence_json FROM economy_barters"
            )
        }
    assert evidence == {"{}"}


def test_typed_content_hash_is_canonical_but_generation_identity_is_new() -> None:
    first = _typed_golden()["generation"]
    second = json.loads(json.dumps(first))
    second["generationId"] = "eco-pve-typed-002"
    second["sourceFetchedAt"] = "2026-09-28T01:00:00Z"
    second["quotes"].reverse()

    original = _normalize(first)
    refreshed = _normalize(second)

    assert original.generation_id != refreshed.generation_id
    assert original.content_hash == refreshed.content_hash


@pytest.mark.parametrize(
    ("path", "value", "code"),
    [
        (("quotes", 0, "noFlea"), 0, "boolean_required"),
        (("quotes", 0, "minPlayerLevel"), True, "integer_required"),
        (("quotes", 1, "traderId"), " ", "stable_id_invalid"),
        (("quotes", 1, "buyLimit"), 0, "integer_out_of_range"),
        (("quotes", 1, "allowedEditions"), ["edge", "edge"], "allowed_editions_duplicate"),
        (("barters", 0, "outputItemId"), "missing", "economy_item_unknown"),
        (("barters", 0, "outputCount"), 0, "integer_out_of_range"),
        (("barters", 0, "requirements"), [], "barter_requirements_invalid"),
    ],
)
def test_typed_payload_rejects_invalid_route_metadata(
    path: tuple[str, int, str],
    value: object,
    code: str,
) -> None:
    payload = json.loads(json.dumps(_typed_golden()["generation"]))
    collection, index, field = path
    payload[collection][index][field] = value
    with pytest.raises(AppError) as caught:
        _normalize(payload)
    assert caught.value.code == code


def test_barter_input_closure_duplicates_and_unknown_fields_fail_closed() -> None:
    payload = json.loads(json.dumps(_typed_golden()["generation"]))
    payload["barters"][0]["requirements"].append({"itemId": "fixture-base", "quantity": 2})
    with pytest.raises(AppError) as duplicate:
        _normalize(payload)
    assert duplicate.value.code == "barter_requirement_duplicate"

    payload = json.loads(json.dumps(_typed_golden()["generation"]))
    payload["quotes"][0]["evidenceJson"] = {"traderId": "must-not-be-inferred"}
    with pytest.raises(AppError) as unknown:
        _normalize(payload)
    assert unknown.value.code == "economy_field_unknown"


def test_typed_failure_rolls_back_quotes_barters_and_active_pointer(tmp_path: Path) -> None:
    fixture = _typed_golden()
    manager = _typed_manager(tmp_path)
    publisher = EconomyGenerationPublisher(manager)
    publisher.publish(fixture["generation"])
    replacement = json.loads(json.dumps(fixture["generation"]))
    replacement["generationId"] = "eco-pve-typed-failed"

    with pytest.raises(RuntimeError, match="injected failure"):
        publisher.publish(replacement, failure_point="before_active_switch")

    with manager.read_session() as connection:
        generations = connection.execute(
            "SELECT generation_id, active FROM economy_generations ORDER BY generation_id"
        ).fetchall()
        counts = (
            int(connection.execute("SELECT COUNT(*) FROM economy_quotes").fetchone()[0]),
            int(connection.execute("SELECT COUNT(*) FROM economy_barters").fetchone()[0]),
            int(connection.execute("SELECT COUNT(*) FROM economy_barter_inputs").fetchone()[0]),
        )
    assert [(str(row[0]), int(row[1])) for row in generations] == [("eco-pve-typed-001", 1)]
    assert counts == (2, 1, 1)
