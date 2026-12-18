from __future__ import annotations

import copy
from pathlib import Path

import pytest

from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_catalog_repository import LoadoutCatalogRepository
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION
from tarkov_optimizer_cli.settings import SettingsService


def _payload() -> dict[str, object]:
    return {
        "revisionId": "catalog-loadout",
        "categoryConflictsComplete": True,
        "slotConflictsComplete": True,
        "loadoutAttributesComplete": True,
        "attributeScale": 1000,
        "categories": [{"categoryId": "optic"}],
        "items": [
            {
                "itemId": "gun",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Gun"}},
                "scaledAttributes": {"recoil": -15_000, "ergonomics": 52_000},
                "slots": [
                    {
                        "slotId": "scope",
                        "required": True,
                        "allowedItemIds": ["scope"],
                        "excludedItemIds": [],
                    }
                ],
            },
            {
                "itemId": "scope",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Scope"}},
                "scaledAttributes": {"ergonomics": -2_500},
                "categoryIds": ["optic"],
                "conflictingCategoryIds": ["optic"],
                "conflictingSlotIds": ["scope"],
            },
        ],
    }


def _database(tmp_path: Path, *, complete: bool = True) -> DatabaseManager:
    manager = DatabaseManager(tmp_path / "catalog.sqlite3")
    manager.initialize()
    payload = copy.deepcopy(_payload())
    if not complete:
        payload["categoryConflictsComplete"] = False
        payload["slotConflictsComplete"] = False
    CatalogRevisionPublisher(manager).publish(stage_catalog(payload))
    return manager


def _context(*, disabled_revision: int = 0) -> ComputationContext:
    return ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "catalog-loadout",
        "economy-not-read-here",
        None,
        "loadout-v1",
        (("disabledItemsRevision", disabled_revision),),
    )


def test_relational_projection_loads_all_conflict_facts_without_source_json(tmp_path: Path) -> None:
    manager = _database(tmp_path)
    with manager.write_session() as connection, connection:
        connection.execute(
            "UPDATE catalog_items SET raw_json='not-json-and-must-not-be-read' WHERE revision_id='catalog-loadout'"
        )
    loaded = LoadoutCatalogRepository(manager).load(_context())

    by_item = {item.item_id: item for item in loaded.projection.items}
    assert loaded.disabled_items_revision == 0
    assert by_item["gun"].slots[0].allowed_item_ids == ("scope",)
    assert by_item["scope"].category_ids == ("optic",)
    assert by_item["scope"].conflicting_category_ids == ("optic",)
    assert by_item["scope"].conflicting_slot_ids == ("scope",)
    assert by_item["gun"].attributes.scale == 1000
    assert by_item["gun"].attributes.values == (("ergonomics", 52_000), ("recoil", -15_000))
    assert by_item["scope"].attributes.values == (("ergonomics", -2_500),)
    assert all(capability.complete for capability in loaded.projection.capabilities)


def test_old_or_incomplete_revision_stays_explicitly_fail_closed(tmp_path: Path) -> None:
    loaded = LoadoutCatalogRepository(_database(tmp_path, complete=False)).load(_context())

    incomplete = {value.capability for value in loaded.projection.capabilities if not value.complete}
    assert incomplete == {"category_conflicts", "slot_conflicts"}


def test_old_revision_without_signed_attributes_is_explicitly_incomplete(tmp_path: Path) -> None:
    manager = _database(tmp_path)
    with manager.write_session() as connection, connection:
        connection.execute(
            "UPDATE catalog_revisions SET loadout_attributes_complete=0 WHERE revision_id='catalog-loadout'"
        )

    loaded = LoadoutCatalogRepository(manager).load(_context())

    incomplete = {value.capability for value in loaded.projection.capabilities if not value.complete}
    assert incomplete == {"loadout_attributes"}


def test_disabled_revision_is_pinned_and_orphans_fail_closed(tmp_path: Path) -> None:
    manager = _database(tmp_path)
    state = SettingsService(manager).disable_item("scope")
    assert state["revision"] == 1
    repository = LoadoutCatalogRepository(manager)

    loaded = repository.load(_context(disabled_revision=1))
    assert loaded.projection.disabled_item_ids == ("scope",)

    with pytest.raises(AppError) as stale:
        repository.load(_context(disabled_revision=0))
    assert stale.value.code == "disabled_items_revision_mismatch"


def test_missing_disabled_revision_and_stale_catalog_are_rejected(tmp_path: Path) -> None:
    manager = _database(tmp_path)
    missing = ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "catalog-loadout",
        "economy",
        None,
        "loadout-v1",
        (),
    )
    with pytest.raises(AppError) as absent:
        LoadoutCatalogRepository(manager).load(missing)
    assert absent.value.code == "disabled_items_revision_missing"

    newer = copy.deepcopy(_payload())
    newer["revisionId"] = "catalog-newer"
    CatalogRevisionPublisher(manager).publish(stage_catalog(newer))
    with pytest.raises(AppError) as stale:
        LoadoutCatalogRepository(manager).load(_context())
    assert stale.value.code == "loadout_catalog_stale"
    assert LoadoutCatalogRepository(manager).load(_context(), require_active=False).projection.revision_id == (
        "catalog-loadout"
    )
