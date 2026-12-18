from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.settings import SettingsService


def _service_with_catalog(tmp_path: Path) -> tuple[SettingsService, DatabaseManager]:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id, migration_legacy_hash, source_label, created_at, active) "
            "VALUES ('active', 'active-hash', 'fixture', '2026-01-01', 1)"
        )
        for item_id in ("alpha", "中-item"):
            connection.execute(
                "INSERT INTO catalog_items "
                "(revision_id, item_id, content_sha256, source_path, raw_json) VALUES (?, ?, ?, ?, ?)",
                ("active", item_id, f"hash-{item_id}", f"{item_id}.json", "{}"),
            )
        connection.commit()
    return SettingsService(manager), manager


def test_read_empty_disabled_items_has_zero_revision(tmp_path: Path) -> None:
    service, _ = _service_with_catalog(tmp_path)

    assert service.get_disabled_item_ids() == {"disabledItemIds": [], "revision": 0}


def test_webui_build_policies_are_atomic_and_separate_from_disabled_lists(tmp_path: Path) -> None:
    service, manager = _service_with_catalog(tmp_path)
    initial = dict.fromkeys(("sights", "silencer", "magazine"), "auto")
    assert service.get_build_policies() == {"values": initial, "revision": 0}
    saved = dict(initial, sights="exclude", magazine="require")
    assert service.save_build_policies(saved) == {"values": saved, "revision": 1}
    fresh = SettingsService(DatabaseManager(manager.path))
    assert fresh.get_build_policies() == {"values": saved, "revision": 1}
    for invalid in ({"sights": "auto"}, dict(saved, magazine="bad"), dict(saved, item="x")):
        with pytest.raises(AppError, match="配装默认选项"):
            fresh.save_build_policies(invalid)
    assert fresh.get_build_policies() == {"values": saved, "revision": 1}
    assert fresh.save_build_policies(initial) == {"values": initial, "revision": 2}
    assert fresh.get_disabled_item_ids()["revision"] == fresh.get_disabled_item_ids(loadout_only=True)["revision"] == 0


def test_disable_and_enable_are_sorted_revisioned_and_idempotent(tmp_path: Path) -> None:
    service, manager = _service_with_catalog(tmp_path)

    first = service.disable_item("中-item")
    unchanged = service.disable_item("中-item")
    second = service.disable_item("alpha")
    enabled = service.enable_item("alpha")
    enabled_again = service.enable_item("alpha")

    assert first == {"disabledItemIds": ["中-item"], "revision": 1, "changed": True}
    assert unchanged == {"disabledItemIds": ["中-item"], "revision": 1, "changed": False}
    assert second == {"disabledItemIds": ["alpha", "中-item"], "revision": 2, "changed": True}
    assert enabled == {"disabledItemIds": ["中-item"], "revision": 3, "changed": True}
    assert enabled_again == {"disabledItemIds": ["中-item"], "revision": 3, "changed": False}
    assert service.get_disabled_item_ids() == {"disabledItemIds": ["中-item"], "revision": 3}
    with sqlite3.connect(manager.path) as connection:
        rows = connection.execute("SELECT key, value_json, revision FROM platform_settings").fetchall()
    assert rows == [("disabled_item_ids", '["中-item"]', 3)]


@pytest.mark.parametrize("operation", ["disable_item", "enable_item"])
def test_mutation_rejects_item_outside_active_catalog_without_writing(
    tmp_path: Path,
    operation: str,
) -> None:
    service, manager = _service_with_catalog(tmp_path)

    with pytest.raises(AppError) as error:
        getattr(service, operation)("missing")

    assert error.value.code == "item_not_in_active_catalog"
    with sqlite3.connect(manager.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM platform_settings").fetchone() == (0,)


def test_item_only_in_inactive_revision_is_rejected(tmp_path: Path) -> None:
    service, manager = _service_with_catalog(tmp_path)
    with manager.write_session() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("UPDATE catalog_revisions SET active = 0")
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id, migration_legacy_hash, source_label, created_at, active) "
            "VALUES ('next', 'next-hash', 'fixture', '2026-01-02', 1)"
        )
        connection.commit()

    with pytest.raises(AppError) as error:
        service.disable_item("alpha")

    assert error.value.code == "item_not_in_active_catalog"


def test_malformed_authoritative_setting_fails_closed(tmp_path: Path) -> None:
    service, manager = _service_with_catalog(tmp_path)
    with manager.write_session() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO platform_settings VALUES ('disabled_item_ids', ?, 1, '2026-01-01')",
            (json.dumps(["alpha", "alpha"]),),
        )
        connection.commit()

    with pytest.raises(AppError) as read_error:
        service.get_disabled_item_ids()
    with pytest.raises(AppError) as write_error:
        service.disable_item("中-item")

    assert read_error.value.code == "disabled_items_setting_invalid"
    assert write_error.value.code == "disabled_items_setting_invalid"
    with sqlite3.connect(manager.path) as connection:
        assert connection.execute("SELECT revision FROM platform_settings").fetchone() == (1,)


def test_build_exclusions_are_atomic_and_do_not_disable_catalog_items(tmp_path: Path) -> None:
    service, db = _service_with_catalog(tmp_path)
    service.disable_item("alpha")
    with pytest.raises(AppError):
        service.set_loadout_items(("中-item", "unknown"), disabled=True)
    assert service.get_disabled_item_ids(loadout_only=True)["revision"] == 0
    service.set_loadout_items(("中-item", "alpha"), disabled=True)
    assert not service.set_loadout_items(("alpha",), disabled=True)["changed"]
    service.set_loadout_items(("alpha",), disabled=False)
    fresh = SettingsService(db)
    assert fresh.get_disabled_item_ids() == {"disabledItemIds": ["alpha"], "revision": 1}
    assert fresh.get_disabled_item_ids(loadout_only=True) == {"disabledItemIds": ["中-item"], "revision": 2}
