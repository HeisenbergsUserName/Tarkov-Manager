from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tarkov_optimizer_cli.database import DatabaseManager, sha256_file
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _setting(manager: DatabaseManager, value: str) -> None:
    with manager.write_session() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO platform_settings(key, value_json, revision, updated_at) VALUES "
            "('probe', ?, 1, '2026-01-01T00:00:00+00:00') "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
            "revision=platform_settings.revision+1",
            (json.dumps(value),),
        )
        connection.commit()


def _read_setting(manager: DatabaseManager) -> str:
    with manager.read_session() as connection:
        row = connection.execute("SELECT value_json FROM platform_settings WHERE key='probe'").fetchone()
    assert row is not None
    return str(json.loads(row[0]))


def test_initialize_and_status_are_idempotent(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    manager = DatabaseManager(database)
    assert manager.status()["exists"] is False

    first = manager.initialize()
    second = manager.initialize()

    assert first["database"].endswith("db.sqlite3")
    assert first["schemaBefore"] == 0
    assert first["schemaVersion"] == SCHEMA_VERSION
    assert first["changed"] is True
    assert second["changed"] is False
    status = manager.status()
    assert status["journalMode"] == "wal"
    assert status["activeItemCount"] == 0
    assert status["successfulImportCount"] == 0


def test_sessions_require_initialized_database(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "missing.sqlite3")
    with pytest.raises(AppError, match="尚未建立") as write_error, manager.write_session():
        pass
    assert write_error.value.code == "database_missing"
    with pytest.raises(AppError, match="尚未建立"), manager.read_session():
        pass


def test_newer_or_unmigrated_database_fails_closed(tmp_path: Path) -> None:
    database = tmp_path / "future.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    manager = DatabaseManager(database)
    with pytest.raises(AppError) as newer:
        manager.initialize()
    assert newer.value.code == "database_too_new"
    with pytest.raises(AppError) as write_error, manager.write_session():
        pass
    assert write_error.value.code == "database_migration_required"
    with pytest.raises(AppError) as read_error, manager.read_session():
        pass
    assert read_error.value.code == "database_migration_required"


def test_existing_database_is_backed_up_before_migration(tmp_path: Path) -> None:
    database = tmp_path / "existing.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE evidence(value TEXT NOT NULL)")
        connection.execute("INSERT INTO evidence VALUES ('before migration')")

    result = DatabaseManager(database).initialize()

    assert result["schemaBefore"] == 0
    backups = list((tmp_path / "backups").glob("pre-migration-existing-v0-*.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as connection:
        assert connection.execute("SELECT value FROM evidence").fetchone() == ("before migration",)
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
    manifest = json.loads(Path(str(backups[0]) + ".manifest.json").read_text(encoding="utf-8"))
    assert manifest["schemaVersion"] == 0


def test_backup_requires_database_and_default_target(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    with pytest.raises(AppError) as missing:
        manager.backup()
    assert missing.value.code == "database_missing"
    manager.initialize()
    result = manager.backup()
    assert Path(result["backup"]).is_file()
    assert Path(result["manifest"]).is_file()


def test_backup_and_restore_round_trip(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    _setting(manager, "backup")
    backup = tmp_path / "snapshot.sqlite3"
    result = manager.backup(backup)
    assert result["sha256"] == sha256_file(backup)
    assert Path(result["manifest"]).is_file()
    assert list(tmp_path.glob("*.tmp-*")) == []
    _setting(manager, "current")

    dry_run = manager.restore(backup, apply=False)
    assert dry_run["status"] == "dry_run"
    assert dry_run["wouldWrite"] is False
    restored = manager.restore(backup, apply=True)

    assert restored["status"] == "restored"
    assert _read_setting(manager) == "backup"
    assert restored["preRestoreBackup"] is not None
    assert list(tmp_path.glob("*.tmp-*")) == []


def test_backup_does_not_overwrite_and_manifest_tamper_is_rejected(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    backup = tmp_path / "snapshot.sqlite3"
    manager.backup(backup)
    with pytest.raises(AppError) as exists_error:
        manager.backup(backup)
    assert exists_error.value.code == "target_exists"

    with backup.open("ab") as stream:
        stream.write(b"tampered")
    with pytest.raises(AppError) as hash_error:
        manager.restore(backup, apply=False)
    assert hash_error.value.code == "backup_hash_mismatch"


def test_backup_manifest_missing_or_invalid_is_rejected(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    backup = tmp_path / "backup.sqlite3"
    result = manager.backup(backup)
    manifest = Path(result["manifest"])
    manifest.unlink()
    with pytest.raises(AppError) as missing:
        manager.restore(backup, apply=False)
    assert missing.value.code == "backup_manifest_missing"
    manifest.write_text("{", encoding="utf-8")
    with pytest.raises(AppError) as invalid:
        manager.restore(backup, apply=False)
    assert invalid.value.code == "backup_manifest_invalid"

    manifest.write_text("[]", encoding="utf-8")
    with pytest.raises(AppError) as wrong_shape:
        manager.restore(backup, apply=False)
    assert wrong_shape.value.code == "backup_manifest_invalid"


def test_valid_sqlite_with_incomplete_manifest_is_rejected(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    backup = tmp_path / "backup.sqlite3"
    result = manager.backup(backup)
    manifest = Path(result["manifest"])
    manifest.write_text(json.dumps({"sha256": sha256_file(backup)}), encoding="utf-8")

    with pytest.raises(AppError) as invalid:
        manager.restore(backup, apply=False)

    assert invalid.value.code == "backup_manifest_invalid"


def test_invalid_sqlite_and_unsupported_schema_are_rejected(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    backup = tmp_path / "invalid.sqlite3"
    backup.write_bytes(b"not sqlite")
    manifest = Path(str(backup) + ".manifest.json")
    manifest.write_text(json.dumps({"sha256": sha256_file(backup)}), encoding="utf-8")
    with pytest.raises(AppError) as invalid:
        manager.restore(backup, apply=False)
    assert invalid.value.code == "database_invalid"

    future = tmp_path / "future.sqlite3"
    with sqlite3.connect(future) as connection:
        connection.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    Path(str(future) + ".manifest.json").write_text(
        json.dumps({"sha256": sha256_file(future)}),
        encoding="utf-8",
    )
    with pytest.raises(AppError) as unsupported:
        manager.restore(future, apply=False)
    assert unsupported.value.code == "database_schema_unsupported"


def test_restore_can_recreate_missing_main_database(tmp_path: Path) -> None:
    source = DatabaseManager(tmp_path / "source.sqlite3")
    source.initialize()
    _setting(source, "backup")
    backup = tmp_path / "snapshot.sqlite3"
    source.backup(backup)
    target = DatabaseManager(tmp_path / "target.sqlite3")

    result = target.restore(backup, apply=True)

    assert result["preRestoreBackup"] is None
    assert _read_setting(target) == "backup"


def test_restore_missing_backup_is_a_validation_error(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")

    with pytest.raises(AppError) as missing:
        manager.restore(tmp_path / "missing.sqlite3", apply=False)

    assert missing.value.code == "backup_missing"


def test_restore_is_blocked_by_active_reader(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    manager = DatabaseManager(database, lock_timeout=0.1)
    manager.initialize()
    backup = tmp_path / "snapshot.sqlite3"
    manager.backup(backup)
    before = sha256_file(database)

    with manager.read_session(), pytest.raises(AppError) as error:
        manager.restore(backup, apply=True)

    assert error.value.code == "database_busy"
    assert error.value.exit_code == 5
    assert sha256_file(database) == before


def test_restore_rollback_after_post_switch_validation_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    _setting(manager, "backup")
    backup = tmp_path / "snapshot.sqlite3"
    manager.backup(backup)
    _setting(manager, "current")
    original = manager._validate_database_file
    failed_once = False

    def fail_after_switch(path: Path, *, expected_max: int) -> dict[str, object]:
        nonlocal failed_once
        if path == manager.path and not failed_once:
            failed_once = True
            raise AppError("injected", "post-switch", 10)
        return original(path, expected_max=expected_max)

    monkeypatch.setattr(manager, "_validate_database_file", fail_after_switch)
    with pytest.raises(AppError, match="post-switch"):
        manager.restore(backup, apply=True)

    assert _read_setting(manager) == "current"
    with sqlite3.connect(manager.path) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert len(list(tmp_path.glob("db.sqlite3.failed-restore-*.sqlite3"))) == 1


def test_failure_before_replace_keeps_current_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    _setting(manager, "backup")
    backup = tmp_path / "snapshot.sqlite3"
    manager.backup(backup)
    _setting(manager, "current")

    def stop_before_replace(path: Path) -> None:
        raise AppError("injected", "before-replace", 10, {"file": path.name})

    monkeypatch.setattr(manager, "_remove_sidecars", stop_before_replace)
    with pytest.raises(AppError, match="before-replace"):
        manager.restore(backup, apply=True)
    assert _read_setting(manager) == "current"


def test_restore_discards_committed_old_wal_content(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    manager = DatabaseManager(database)
    manager.initialize()
    _setting(manager, "backup")
    backup = tmp_path / "snapshot.sqlite3"
    manager.backup(backup)

    script = (
        "import os, sqlite3, sys; "
        "c=sqlite3.connect(sys.argv[1]); "
        "c.execute('PRAGMA journal_mode=WAL'); "
        "c.execute('PRAGMA wal_autocheckpoint=0'); "
        "c.execute(\"UPDATE platform_settings SET value_json='\\\"wal-current\\\"' WHERE key='probe'\"); "
        "c.commit(); os._exit(0)"
    )
    completed = subprocess.run([sys.executable, "-c", script, str(database)], check=False)
    assert completed.returncode == 0
    assert Path(str(database) + "-wal").exists()
    manager.restore(backup, apply=True)

    assert _read_setting(manager) == "backup"
