from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import EconomyRepository
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _manager(tmp_path: Path) -> DatabaseManager:
    manager = DatabaseManager(tmp_path / "repository.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions("
            "revision_id, migration_legacy_hash, source_manifest_hash, content_sha256, "
            "numeric_content_sha256, m2_eligible, source_label, created_at, active"
            ") VALUES ('cat-1', 'legacy-1', NULL, 'content-1', 'numeric-1', 1, 'test', 'now', 1)"
        )
        for item_id in ("input-a", "input-b", "target"):
            connection.execute(
                "INSERT INTO catalog_items("
                "revision_id, item_id, content_sha256, source_path, raw_json, width, height, stack_max_size"
                ") VALUES ('cat-1', ?, 'hash', 'fixture', '{}', 1, 1, 1)",
                (item_id,),
            )
        connection.execute(
            "INSERT INTO economy_generations("
            "generation_id, catalog_revision_id, mode, content_sha256, source_fetched_at, "
            "source_label, published_at, active"
            ") VALUES ('eco-pve-1', 'cat-1', 'pve', 'eco-hash', '2026-09-28T00:00:00Z', 'test', 'now', 1)"
        )
        connection.executemany(
            "INSERT INTO economy_quotes("
            "generation_id, mode, catalog_revision_id, item_id, source, evidence_key, "
            "unit_price_rub, missing_reason, buy_limit, evidence_json"
            ") VALUES ('eco-pve-1', 'pve', 'cat-1', ?, 'flea', '', ?, ?, NULL, ?)",
            (
                ("input-a", 40, None, '{"ignoredTraderId":"must-not-be-read"}'),
                ("input-b", 20, None, "{}"),
                ("target", None, "quote_unavailable", "{}"),
            ),
        )
        connection.execute(
            "UPDATE economy_quotes SET min_player_level = 15, no_flea = 1 "
            "WHERE generation_id = 'eco-pve-1' AND item_id = 'input-a'"
        )
        connection.execute(
            "INSERT INTO economy_barters("
            "generation_id, mode, catalog_revision_id, barter_id, output_item_id, output_count, "
            "trader_id, trader_level, task_id, buy_limit, evidence_json"
            ") VALUES ('eco-pve-1', 'pve', 'cat-1', 'barter-1', 'target', 2, "
            "'trader-1', 2, 'task-1', 3, '{\"allowedEditions\":[\"ignored\"]}')"
        )
        connection.executemany(
            "INSERT INTO economy_barter_inputs("
            "generation_id, mode, catalog_revision_id, barter_id, input_item_id, quantity"
            ") VALUES ('eco-pve-1', 'pve', 'cat-1', 'barter-1', ?, ?)",
            (("input-a", 2), ("input-b", 1)),
        )
        connection.execute(
            "INSERT INTO profile_profiles(profile_id, display_name, created_at) VALUES ('profile-1', 'Fixture', 'now')"
        )
        connection.execute(
            "INSERT INTO profile_revisions("
            "revision_id, profile_id, mode, content_sha256, player_level, flea_access, edition, created_at, active"
            ") VALUES ('profile-rev-1', 'profile-1', 'pve', 'profile-hash', 20, 1, 'standard', 'now', 1)"
        )
        connection.execute(
            "INSERT INTO profile_trader_levels(revision_id, profile_id, mode, trader_id, trader_level) "
            "VALUES ('profile-rev-1', 'profile-1', 'pve', 'trader-1', 3)"
        )
        connection.execute(
            "INSERT INTO profile_task_states(revision_id, profile_id, mode, task_id, state) "
            "VALUES ('profile-rev-1', 'profile-1', 'pve', 'task-1', 'completed')"
        )
        connection.commit()
    return manager


def test_loads_frozen_graph_profile_and_context(tmp_path: Path) -> None:
    repository = EconomyRepository(_manager(tmp_path))

    loaded = repository.load_active(
        "pve",
        profile_id="profile-1",
        rules_version="route-rules-1",
        parameters={"quantity": 3, "sourcePolicy": "mixed"},
    )

    assert loaded.context.as_dict() == {
        "schemaVersion": SCHEMA_VERSION,
        "mode": "pve",
        "catalogRevision": "cat-1",
        "economyGeneration": "eco-pve-1",
        "profileRevision": "profile-rev-1",
        "rulesVersion": "route-rules-1",
        "parameters": {"disabledItemsRevision": 0, "quantity": 3, "sourcePolicy": "mixed"},
    }
    assert len(loaded.context.identity) == 64
    assert loaded.source_fetched_at == "2026-09-28T00:00:00Z"
    assert loaded.profile is not None and loaded.profile.trader_level("trader-1") == 3
    assert loaded.profile.edition == "standard"
    assert loaded.profile.incomplete_task_ids == frozenset()
    assert loaded.graph.flea_quotes[0].route_id == "flea:input-a:default"
    assert loaded.graph.flea_quotes[0].min_player_level == 15
    assert loaded.graph.flea_quotes[0].no_flea is True
    assert loaded.graph.barters[0].allowed_editions == ()
    assert [item.item_id for item in loaded.graph.barters[0].requirements] == ["input-a", "input-b"]
    assert loaded.graph.barters[0].output_quantity == 2
    assert loaded.graph.barters[0].buy_limit == 3
    assert loaded.graph.disabled_item_ids == frozenset()


def test_repository_selects_flea_price_mode_from_typed_market_fields(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    with manager.write_session() as connection:
        connection.execute(
            "UPDATE economy_quotes SET last_low_price_rub=150000, avg_24h_price_rub=100000, offer_count=10 "
            "WHERE generation_id='eco-pve-1' AND item_id='input-b'"
        )
        connection.commit()

    smart = EconomyRepository(manager).load_active("pve", parameters={"priceMode": "smart"})
    average = EconomyRepository(manager).load_active("pve", parameters={"priceMode": "avg24h"})

    smart_quote = next(quote for quote in smart.graph.flea_quotes if quote.item_id == "input-b")
    average_quote = next(quote for quote in average.graph.flea_quotes if quote.item_id == "input-b")
    assert smart_quote.unit_price_rub == 150_000
    assert average_quote.unit_price_rub == 100_000
    assert smart.context.identity != average.context.identity


def test_disabled_items_share_snapshot_and_context_identity(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    repository = EconomyRepository(manager)
    before = repository.load_active("pve")
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO platform_settings(key, value_json, revision, updated_at) "
            "VALUES ('disabled_item_ids', '[\"input-a\"]', 1, 'now')"
        )
        connection.commit()
    after = repository.load_active("pve")

    assert before.context.as_dict()["parameters"] == {"disabledItemsRevision": 0}
    assert after.context.as_dict()["parameters"] == {"disabledItemsRevision": 1}
    assert before.context.identity != after.context.identity
    assert after.graph.disabled_item_ids == frozenset({"input-a"})


def test_disabled_items_context_key_is_reserved_and_orphans_fail_closed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    repository = EconomyRepository(manager)
    with pytest.raises(AppError) as reserved:
        repository.load_active("pve", parameters={"disabledItemsRevision": 999})
    assert reserved.value.code == "context_parameter_reserved"

    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO platform_settings(key, value_json, revision, updated_at) "
            "VALUES ('disabled_item_ids', '[\"missing\"]', 1, 'now')"
        )
        connection.commit()
    with pytest.raises(AppError) as orphan:
        repository.load_active("pve")
    assert orphan.value.code == "disabled_item_orphan"


def test_explicit_profile_revision_and_no_profile_are_distinct_identities(tmp_path: Path) -> None:
    repository = EconomyRepository(_manager(tmp_path))
    anonymous = repository.load_active("pve")
    explicit = repository.load_active("pve", profile_revision_id="profile-rev-1")

    assert anonymous.profile is None
    assert anonymous.context.profile_revision is None
    assert explicit.profile is not None
    assert explicit.context.profile_revision == "profile-rev-1"
    assert anonymous.context.identity != explicit.context.identity


def test_presentation_values_cannot_enter_numeric_identity(tmp_path: Path) -> None:
    repository = EconomyRepository(_manager(tmp_path))
    with pytest.raises(AppError) as caught:
        repository.load_active("pve", parameters={"locale": "zh-CN"})
    assert caught.value.code == "presentation_parameter_forbidden"


def test_missing_active_generation_fails_closed(tmp_path: Path) -> None:
    repository = EconomyRepository(_manager(tmp_path))
    with pytest.raises(AppError) as caught:
        repository.load_active("pvp")
    assert caught.value.code == "economy_generation_missing"


def test_active_generation_bound_to_ineligible_catalog_fails_closed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    with manager.write_session() as connection:
        connection.execute("UPDATE catalog_revisions SET m2_eligible = 0 WHERE revision_id = 'cat-1'")
        connection.commit()

    with pytest.raises(AppError) as caught:
        EconomyRepository(manager).load_active("pve")

    assert caught.value.code == "economy_catalog_ineligible"
    assert caught.value.details["catalogRevision"] == "cat-1"


def test_trader_quote_without_typed_metadata_fails_closed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO economy_quotes("
            "generation_id, mode, catalog_revision_id, item_id, source, evidence_key, "
            "unit_price_rub, missing_reason, buy_limit, evidence_json"
            ") VALUES ('eco-pve-1', 'pve', 'cat-1', 'target', 'trader_cash', '', "
            '10, NULL, NULL, \'{"traderId":"must-not-be-read"}\')'
        )
        connection.commit()
    with pytest.raises(AppError) as caught:
        EconomyRepository(manager).load_active("pve")
    assert caught.value.code == "economy_route_metadata_missing"
    assert caught.value.details["requiredColumn"] == "trader_id"


def test_trader_quote_uses_only_typed_columns(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO economy_quotes("
            "generation_id, mode, catalog_revision_id, item_id, source, evidence_key, "
            "unit_price_rub, missing_reason, buy_limit, evidence_json, trader_id, "
            "required_trader_level, task_unlock_id, allowed_editions_json"
            ") VALUES ('eco-pve-1', 'pve', 'cat-1', 'target', 'trader_cash', 'offer-1', "
            "10, NULL, 4, '{\"traderId\":\"wrong\"}', 'trader-1', 2, 'task-1', '[\"edge\"]')"
        )
        connection.commit()
    loaded = EconomyRepository(manager).load_active("pve")
    offer = loaded.graph.trader_cash_offers[0]
    assert offer.route_id == "trader_cash:target:offer-1"
    assert offer.trader_id == "trader-1"
    assert offer.required_trader_level == 2
    assert offer.task_unlock_id == "task-1"
    assert offer.allowed_editions == ("edge",)
    assert offer.buy_limit == 4


def test_cross_mode_child_record_fails_closed_even_if_database_was_corrupted(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    connection = sqlite3.connect(manager.path)
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "UPDATE economy_quotes SET mode = 'pvp' WHERE generation_id = 'eco-pve-1' AND item_id = 'input-a'"
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(AppError) as caught:
        EconomyRepository(manager).load_active("pve")
    assert caught.value.code == "economy_scope_mismatch"


def test_profile_mode_mismatch_and_selector_conflict_fail_closed(tmp_path: Path) -> None:
    repository = EconomyRepository(_manager(tmp_path))
    with pytest.raises(AppError) as conflict:
        repository.load_active("pve", profile_id="profile-1", profile_revision_id="profile-rev-1")
    assert conflict.value.code == "profile_selector_conflict"

    connection = sqlite3.connect(repository.database.path)
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("UPDATE profile_revisions SET mode = 'pvp' WHERE revision_id = 'profile-rev-1'")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(AppError) as mismatch:
        repository.load_active("pve", profile_revision_id="profile-rev-1")
    assert mismatch.value.code == "profile_mode_mismatch"


def test_incomplete_task_is_projected_and_unknown_state_fails_closed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    with manager.write_session() as connection:
        connection.execute("UPDATE profile_task_states SET state = 'incomplete' WHERE revision_id = 'profile-rev-1'")
        connection.commit()
    loaded = EconomyRepository(manager).load_active("pve", profile_id="profile-1")
    assert loaded.profile is not None
    assert loaded.profile.incomplete_task_ids == frozenset({"task-1"})

    with manager.write_session() as connection:
        connection.execute("UPDATE profile_task_states SET state = 'claimed' WHERE revision_id = 'profile-rev-1'")
        connection.commit()
    with pytest.raises(AppError) as caught:
        EconomyRepository(manager).load_active("pve", profile_id="profile-1")
    assert caught.value.code == "profile_task_state_unsupported"


def test_missing_required_table_fails_closed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    connection = sqlite3.connect(manager.path)
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("DROP TABLE economy_barter_inputs")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(AppError) as caught:
        EconomyRepository(manager).load_active("pve")
    assert caught.value.code == "economy_schema_incomplete"
    assert caught.value.details["missingTables"] == ["economy_barter_inputs"]


@pytest.mark.parametrize(
    ("mode", "parameters", "code"),
    [
        ("arena", None, "mode_invalid"),
        ("pve", {"weight": 1.5}, "context_parameter_invalid"),
    ],
)
def test_rejects_invalid_caller_context(
    tmp_path: Path,
    mode: str,
    parameters: dict[str, object] | None,
    code: str,
) -> None:
    repository = EconomyRepository(_manager(tmp_path))
    with pytest.raises(AppError) as caught:
        repository.load_active(mode, parameters=parameters)  # type: ignore[arg-type]
    assert caught.value.code == code
