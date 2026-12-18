from __future__ import annotations

import copy
from pathlib import Path
from typing import cast

import pytest

from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_preset import hydrate_default_preset
from tarkov_optimizer_cli.loadout_preset_repository import LoadoutPresetRepository
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _payload() -> dict[str, object]:
    return {
        "revisionId": "catalog-presets",
        "presetsComplete": True,
        "categoryConflictsComplete": True,
        "slotConflictsComplete": True,
        "items": [
            {
                "itemId": "gun",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Gun"}},
                "types": ["weapon"],
                "slots": [
                    {
                        "slotId": "mod",
                        "required": True,
                        "allowedItemIds": ["part"],
                        "excludedItemIds": [],
                    }
                ],
            },
            {
                "itemId": "part",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Part"}},
                "types": ["mod"],
            },
            {
                "itemId": "round",
                "width": 1,
                "height": 1,
                "stackMaxSize": 60,
                "texts": {"en": {"name": "Round"}},
                "types": ["ammo"],
            },
        ],
        "presets": [
            {
                "presetId": "preset-default",
                "baseItemId": "gun",
                "isDefault": True,
                "contents": [
                    {"itemId": "round", "quantity": 30},
                    {"itemId": "part", "quantity": 1},
                    {"itemId": "gun", "quantity": 1},
                ],
            }
        ],
    }


def _context(revision_id: str = "catalog-presets") -> ComputationContext:
    return ComputationContext(
        SCHEMA_VERSION,
        "pve",
        revision_id,
        "economy-not-read-here",
        None,
        "loadout-v1",
        (),
    )


def _database(tmp_path: Path, payload: dict[str, object] | None = None) -> DatabaseManager:
    database = DatabaseManager(tmp_path / "preset.sqlite3")
    database.initialize()
    CatalogRevisionPublisher(database).publish(stage_catalog(payload or _payload()))
    return database


def test_repository_loads_only_relational_facts_and_hydrates_default_preset(tmp_path: Path) -> None:
    database = _database(tmp_path)
    with database.write_session() as connection, connection:
        connection.execute("UPDATE catalog_items SET raw_json='not-json-and-must-not-be-read'")

    loaded = LoadoutPresetRepository(database).load_default(_context(), "gun")
    hydrated = hydrate_default_preset("gun", "preset-default", loaded.preset, loaded.items)

    assert loaded.catalog_revision_id == "catalog-presets"
    assert loaded.computation_context_identity == _context().identity
    assert loaded.preset.contents[0].item_id == "gun"
    assert loaded.preset.contents[-1].count == 30
    assert loaded.items["round"].types == ("ammo",)
    assert [node.item_id for node in hydrated.nodes] == ["gun", "part"]
    with pytest.raises(TypeError):
        loaded.items["new"] = loaded.items["gun"]  # type: ignore[index]


def test_repository_is_order_stable_and_bound_to_requested_revision(tmp_path: Path) -> None:
    first_payload = _payload()
    database = _database(tmp_path, first_payload)
    first = LoadoutPresetRepository(database).load_default(_context(), "gun")

    reordered = copy.deepcopy(first_payload)
    reordered["revisionId"] = "catalog-reordered"
    reordered_items = cast(list[dict[str, object]], reordered["items"])
    reordered_items.reverse()
    reordered_presets = cast(list[dict[str, object]], reordered["presets"])
    reordered_contents = cast(list[dict[str, object]], reordered_presets[0]["contents"])
    reordered_contents.reverse()
    CatalogRevisionPublisher(database).publish(stage_catalog(reordered))
    second = LoadoutPresetRepository(database).load_default(_context("catalog-reordered"), "gun")

    assert second.content_sha256 == first.content_sha256
    assert second.preset == first.preset
    assert tuple(second.items) == tuple(first.items)
    with pytest.raises(AppError) as stale:
        LoadoutPresetRepository(database).load_default(_context(), "gun")
    assert stale.value.code == "loadout_catalog_stale"


def test_old_or_incomplete_revision_fails_closed_before_reading_rows(tmp_path: Path) -> None:
    payload = _payload()
    payload["presetsComplete"] = False
    database = _database(tmp_path, payload)

    with pytest.raises(AppError) as error:
        LoadoutPresetRepository(database).load_default(_context(), "gun")

    assert error.value.code == "default_preset_capability_incomplete"
    assert error.value.details["capabilities"] == ("default_presets",)


def test_complete_revision_without_default_reports_explicit_missing(tmp_path: Path) -> None:
    payload = _payload()
    payload["presets"] = []
    database = _database(tmp_path, payload)

    with pytest.raises(AppError) as error:
        LoadoutPresetRepository(database).load_default(_context(), "gun")

    assert error.value.code == "default_preset_missing"


def test_relational_tampering_is_detected_by_preset_content_identity(tmp_path: Path) -> None:
    database = _database(tmp_path)
    with database.write_session() as connection, connection:
        connection.execute(
            "UPDATE catalog_preset_contents SET quantity=2 "
            "WHERE revision_id='catalog-presets' AND preset_id='preset-default' AND item_id='part'"
        )

    with pytest.raises(AppError) as error:
        LoadoutPresetRepository(database).load_default(_context(), "gun")

    assert error.value.code == "default_preset_identity_mismatch"


def test_repository_rejects_invalid_root_and_missing_revision(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = LoadoutPresetRepository(database)

    with pytest.raises(AppError) as invalid:
        repository.load_default(_context(), " gun")
    assert invalid.value.code == "default_preset_root_invalid"

    with pytest.raises(AppError) as missing:
        repository.load_default(_context("missing"), "gun")
    assert missing.value.code == "loadout_catalog_missing"
