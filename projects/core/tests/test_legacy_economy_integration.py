from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from conftest import write_json

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_publisher import EconomyWriteRepository
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.importer import LegacyImporter


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _source(tmp_path: Path, *, economy_item_id: str = "item-a") -> Path:
    root = tmp_path / "legacy"
    write_json(
        root / "items" / "items.json",
        {
            "id": "item-a",
            "name": "Item A",
            "shortName": "A",
            "width": 1,
            "height": 1,
            "stackMaxSize": 10,
            "basePrice": 50,
            "categories": [{"id": "root", "name": "Root"}],
            "containsItems": [],
            "conflictingItems": [],
            "properties": {"allowedAmmo": [], "slots": []},
        },
    )
    data: dict[str, object] = {
        "items": {
            economy_item_id: {
                "id": economy_item_id,
                "lastLowPrice": 100,
                "avg24hPrice": 110,
                "lastOfferCount": 3,
                "types": [],
                "buyFromTrader": [],
                "sellToTrader": [],
            }
        },
        "traders": {},
        "barters": [],
        "tasks": {},
    }
    payload = {
        "schemaVersion": 2,
        "gameMode": "pve",
        "sourceMode": "pve",
        "contentId": hashlib.sha256(_canonical(data).encode()).hexdigest(),
        "generationId": "legacy-source-generation",
        "fetchedAt": "2026-09-28T00:00:00Z",
        "sources": {},
        "counts": {"items": 1, "traders": 0, "barters": 0, "tasks": 0},
        "data": data,
    }
    write_json(
        root / "config" / "acquisition" / "pve" / "current.json",
        {"schemaVersion": 2, "generationId": "legacy-source-generation"},
    )
    write_json(
        root / "config" / "acquisition" / "pve" / "generations" / "legacy-source-generation" / "numeric.json",
        payload,
    )
    return root


def _count(database: Path, table: str) -> int:
    with sqlite3.connect(database) as connection:
        row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def test_versioned_legacy_catalog_and_economy_publish_atomically_and_idempotently(tmp_path: Path) -> None:
    source = _source(tmp_path)
    database = tmp_path / "app.sqlite3"
    manager = DatabaseManager(database)
    importer = LegacyImporter(manager)

    dry_run = importer.run(source, apply=False)
    assert dry_run["economyGenerationCount"] == 1
    assert dry_run["wouldWrite"] is False
    assert not database.exists()

    manager.initialize()
    applied = importer.run(source, apply=True)
    repeated = importer.run(source, apply=True)

    assert applied["status"] == "applied"
    assert repeated["status"] == "unchanged"
    assert _count(database, "catalog_revisions") == 1
    assert _count(database, "economy_generations") == 1
    assert _count(database, "economy_quotes") == 1
    assert _count(database, "platform_import_runs") == 1
    with sqlite3.connect(database) as connection:
        identity = connection.execute(
            "SELECT e.mode, e.active, e.catalog_revision_id, c.active "
            "FROM economy_generations e JOIN catalog_revisions c ON c.revision_id=e.catalog_revision_id"
        ).fetchone()
    assert identity == ("pve", 1, applied["revisionId"], 1)


def test_legacy_economy_orphan_blocks_catalog_and_economy_before_database_creation(tmp_path: Path) -> None:
    source = _source(tmp_path, economy_item_id="missing")
    database = tmp_path / "app.sqlite3"

    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(database)).run(source, apply=False)

    assert error.value.code == "legacy_economy_blocked"
    assert not database.exists()


def test_economy_writer_failure_rolls_back_catalog_settings_and_import_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source(tmp_path)
    database = tmp_path / "app.sqlite3"
    manager = DatabaseManager(database)
    manager.initialize()

    def fail_insert(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("injected economy failure")

    monkeypatch.setattr(EconomyWriteRepository, "insert_inactive", fail_insert)
    with pytest.raises(RuntimeError, match="injected economy failure"):
        LegacyImporter(manager).run(source, apply=True)

    for table in ("catalog_revisions", "catalog_items", "economy_generations", "platform_import_runs"):
        assert _count(database, table) == 0
