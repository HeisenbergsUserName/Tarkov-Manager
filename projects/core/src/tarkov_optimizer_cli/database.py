"""SQLite lifecycle, migration, backup and WAL-safe restore."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tarkov_optimizer_cli.economy_evidence import HistoryReader
from typing import Any

from tarkov_optimizer_cli import __version__
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError, data_error, validation_error
from tarkov_optimizer_cli.locking import DatabaseLocks
from tarkov_optimizer_cli.migrations import MIGRATIONS, MINIMUM_RESTORE_SCHEMA, SCHEMA_VERSION
from tarkov_optimizer_cli.paths import lock_path


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class DatabaseManager:
    # Optional immutable market archive bound to the same published generation.
    history_reader: HistoryReader | None = None

    def __init__(self, path: Path, *, lock_timeout: float = 5.0) -> None:
        self.path = path
        self.locks = DatabaseLocks(lock_path(path), lock_timeout)

    def initialize(self) -> dict[str, Any]:
        existed = self.path.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.locks.session(write=True), closing(self._connect_migration()) as connection:
            before = self._schema_version(connection)
            if before > SCHEMA_VERSION:
                raise data_error(
                    "database_too_new",
                    "数据库 schema 比当前程序更新。",
                    schemaVersion=before,
                    supported=SCHEMA_VERSION,
                )
            if existed and before < SCHEMA_VERSION:
                self._create_backup_unlocked(
                    self._default_migration_backup_path(before), preserve=False, minimum_schema=0
                )
            after = self._migrate_connection(connection)
            connection.execute("PRAGMA journal_mode=WAL")
        return {
            "database": self._display_path(),
            "schemaBefore": before,
            "schemaVersion": after,
            "changed": before != after,
        }

    def status(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "database": self._display_path(),
                "exists": False,
                "schemaVersion": 0,
                "supportedSchemaVersion": SCHEMA_VERSION,
            }
        with self.locks.session(), closing(self._connect_read()) as connection:
            version = self._schema_version(connection)
            active = (
                self._scalar_optional(
                    connection,
                    "SELECT revision_id FROM catalog_revisions WHERE active = 1",
                )
                if version >= 1
                else None
            )
            item_count = (
                self._scalar(
                    connection,
                    "SELECT COUNT(*) FROM catalog_items WHERE revision_id = ?",
                    (active,),
                )
                if active is not None
                else 0
            )
            import_count = self._scalar(connection, "SELECT COUNT(*) FROM platform_import_runs") if version >= 1 else 0
            active_economy = (
                {
                    str(row[0]): str(row[1])
                    for row in connection.execute(
                        "SELECT mode, generation_id FROM economy_generations WHERE active = 1 ORDER BY mode"
                    )
                }
                if version >= 2
                else {}
            )
            active_profile_count = (
                self._scalar(connection, "SELECT COUNT(*) FROM profile_revisions WHERE active = 1")
                if version >= 2
                else 0
            )
            journal_mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0])
        return {
            "database": self._display_path(),
            "exists": True,
            "schemaVersion": version,
            "supportedSchemaVersion": SCHEMA_VERSION,
            "journalMode": journal_mode,
            "activeCatalogRevision": active,
            "activeItemCount": item_count,
            "activeEconomyGenerations": active_economy,
            "activeProfileRevisionCount": active_profile_count,
            "successfulImportCount": import_count,
        }

    @contextmanager
    def write_session(self) -> Iterator[sqlite3.Connection]:
        if not self.path.exists():
            raise data_error("database_missing", "数据库尚未建立；请先运行 db init。")
        with self.locks.session(write=True), closing(self._connect_write()) as connection:
            version = self._schema_version(connection)
            if version != SCHEMA_VERSION:
                raise data_error(
                    "database_migration_required",
                    "数据库 schema 与当前程序不一致；请先运行 db migrate。",
                    schemaVersion=version,
                    supported=SCHEMA_VERSION,
                )
            yield connection

    @contextmanager
    def read_session(self) -> Iterator[sqlite3.Connection]:
        if not self.path.exists():
            raise data_error("database_missing", "数据库尚未建立；请先运行 db init。")
        with self.locks.session(), closing(self._connect_read()) as connection:
            version = self._schema_version(connection)
            if version != SCHEMA_VERSION:
                raise data_error(
                    "database_migration_required",
                    "数据库 schema 与当前程序不一致；请先运行 db migrate。",
                    schemaVersion=version,
                    supported=SCHEMA_VERSION,
                )
            yield connection

    def backup(self, output: Path | None = None) -> dict[str, Any]:
        if not self.path.exists():
            raise data_error("database_missing", "数据库尚未建立。")
        target = output.resolve(strict=False) if output is not None else self._default_backup_path()
        with self.locks.session(write=True):
            manifest = self._create_backup_unlocked(target, preserve=True)
        return {"backup": str(target), "manifest": str(_manifest_path(target)), **manifest}

    def restore(self, backup_path: Path, *, apply: bool) -> dict[str, Any]:
        with self.locks.session(restore=True):
            try:
                backup = backup_path.resolve(strict=True)
            except OSError as error:
                raise validation_error("backup_missing", "恢复备份不存在。", backup=backup_path.name) from error
            inspection = self._inspect_backup(backup)
            if not apply:
                return {"status": "dry_run", "backup": str(backup), **inspection, "wouldWrite": False}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            return self._restore_unlocked(backup, inspection)

    def _restore_unlocked(self, backup: Path, inspection: dict[str, Any]) -> dict[str, Any]:
        nonce = uuid.uuid4().hex
        candidate = self.path.with_name(self.path.name + f".restore-{nonce}.tmp")
        rollback = self.path.with_name(self.path.name + f".pre-restore-{nonce}.sqlite3")
        failed = self.path.with_name(self.path.name + f".failed-restore-{nonce}.sqlite3")
        switched = False
        try:
            if self.path.exists():
                self._create_backup_unlocked(rollback, preserve=True)
            self._sqlite_copy(backup, candidate)
            with closing(self._connect_path(candidate, write=True)) as connection:
                version = self._schema_version(connection)
                if version < SCHEMA_VERSION:
                    self._migrate_connection(connection)
            self._validate_database_file(candidate, expected_max=SCHEMA_VERSION)

            if self.path.exists():
                with closing(self._connect_write()) as current:
                    row = current.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                    if row is None or int(row[0]) != 0:
                        raise AppError(
                            "wal_checkpoint_failed",
                            "当前数据库的 WAL 无法安全收束。",
                            EXIT_CONFLICT,
                            {"checkpoint": list(row) if row is not None else None},
                        )
            self._remove_sidecars(self.path)
            os.replace(candidate, self.path)
            switched = True
            with closing(self._connect_write()) as restored:
                restored.execute("PRAGMA journal_mode=WAL")
            self._validate_database_file(self.path, expected_max=SCHEMA_VERSION)
        except Exception:
            if switched and rollback.exists():
                if self.path.exists():
                    self._remove_sidecars(self.path)
                    os.replace(self.path, failed)
                self._sqlite_copy(rollback, candidate)
                self._validate_database_file(candidate, expected_max=SCHEMA_VERSION)
                os.replace(candidate, self.path)
                with closing(self._connect_write()) as restored_previous:
                    restored_previous.execute("PRAGMA journal_mode=WAL")
                self._validate_database_file(self.path, expected_max=SCHEMA_VERSION)
            raise
        finally:
            candidate.unlink(missing_ok=True)
            self._remove_sidecars(candidate)
        return {
            "status": "restored",
            "database": self._display_path(),
            "backup": str(backup),
            "backupSchemaVersion": inspection["schemaVersion"],
            "schemaVersion": SCHEMA_VERSION,
            "preRestoreBackup": str(rollback) if rollback.exists() else None,
        }

    def _create_backup_unlocked(
        self,
        target: Path,
        *,
        preserve: bool,
        minimum_schema: int = MINIMUM_RESTORE_SCHEMA,
    ) -> dict[str, Any]:
        if target.exists() or _manifest_path(target).exists():
            raise validation_error("target_exists", "备份目标已经存在；不会覆盖。", target=target.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + f".{uuid.uuid4().hex}.tmp")
        published = False
        try:
            with closing(self._connect_read()) as source, closing(sqlite3.connect(temp)) as destination:
                source.backup(destination)
                # A portable backup must validate without creating a WAL or shared-memory sidecar.
                destination.execute("PRAGMA journal_mode=DELETE")
            if minimum_schema == MINIMUM_RESTORE_SCHEMA:
                validation = self._validate_database_file(temp, expected_max=SCHEMA_VERSION)
            else:
                validation = self._validate_database_file(
                    temp,
                    expected_max=SCHEMA_VERSION,
                    minimum_schema=minimum_schema,
                )
            digest = sha256_file(temp)
            os.replace(temp, target)
            manifest = {
                "schemaVersion": validation["schemaVersion"],
                "applicationVersion": __version__,
                "applicationSchemaVersion": SCHEMA_VERSION,
                "createdAt": utc_now(),
                "sha256": digest,
                "sourceDatabaseId": hashlib.sha256(str(self.path.resolve()).encode("utf-8")).hexdigest(),
            }
            _write_json_atomic(_manifest_path(target), manifest)
            published = True
            if not preserve:
                self._prune_migration_backups()
            return manifest
        finally:
            temp.unlink(missing_ok=True)
            self._remove_sidecars(temp)
            if not published:
                target.unlink(missing_ok=True)
                _manifest_path(target).unlink(missing_ok=True)

    def _inspect_backup(self, backup: Path) -> dict[str, Any]:
        manifest_path = _manifest_path(backup)
        if not manifest_path.is_file():
            raise validation_error("backup_manifest_missing", "备份缺少 manifest。", backup=backup.name)
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise validation_error("backup_manifest_invalid", "备份 manifest 无法解析。", backup=backup.name) from error
        if not isinstance(manifest, dict):
            raise validation_error("backup_manifest_invalid", "备份 manifest 字段无效。", backup=backup.name)
        expected_hash = manifest.get("sha256")
        actual_hash = sha256_file(backup)
        if not isinstance(expected_hash, str) or expected_hash != actual_hash:
            raise validation_error("backup_hash_mismatch", "备份文件 SHA-256 与 manifest 不一致。", backup=backup.name)
        validation = self._validate_database_file(backup, expected_max=SCHEMA_VERSION)
        required_manifest = {
            "schemaVersion": int,
            "applicationVersion": str,
            "createdAt": str,
            "sourceDatabaseId": str,
        }
        if (
            any(type(manifest.get(key)) is not expected for key, expected in required_manifest.items())
            or manifest.get("schemaVersion") != validation["schemaVersion"]
        ):
            raise validation_error("backup_manifest_invalid", "备份 manifest 字段无效。", backup=backup.name)
        return {**validation, "sha256": actual_hash, "manifest": manifest_path.name}

    def _validate_database_file(
        self,
        path: Path,
        *,
        expected_max: int,
        minimum_schema: int = MINIMUM_RESTORE_SCHEMA,
    ) -> dict[str, Any]:
        try:
            with path.open("rb") as stream:
                if stream.read(16) != b"SQLite format 3\x00":
                    raise validation_error("database_invalid", "文件不是可用的 SQLite 数据库。", file=path.name)
        except OSError as error:
            raise validation_error("database_invalid", "文件不是可用的 SQLite 数据库。", file=path.name) from error
        try:
            with closing(self._connect_path(path, write=False)) as connection:
                integrity_rows = [str(row[0]) for row in connection.execute("PRAGMA integrity_check")]
                foreign_rows = [list(row) for row in connection.execute("PRAGMA foreign_key_check")]
                version = self._schema_version(connection)
        except sqlite3.DatabaseError as error:
            raise validation_error("database_invalid", "文件不是可用的 SQLite 数据库。", file=path.name) from error
        if integrity_rows != ["ok"]:
            raise validation_error("database_integrity_failed", "数据库完整性检查失败。", results=integrity_rows)
        if foreign_rows:
            raise validation_error("database_foreign_key_failed", "数据库存在外键错误。", count=len(foreign_rows))
        if not minimum_schema <= version <= expected_max:
            raise validation_error(
                "database_schema_unsupported",
                "数据库 schema 版本不受支持。",
                schemaVersion=version,
                minimum=minimum_schema,
                maximum=expected_max,
            )
        return {"schemaVersion": version, "integrityCheck": "ok", "foreignKeyViolations": 0}

    def _migrate_connection(self, connection: sqlite3.Connection) -> int:
        current = self._schema_version(connection)
        if current > SCHEMA_VERSION:
            raise data_error(
                "database_too_new",
                "数据库 schema 比当前程序更新。",
                schemaVersion=current,
                supported=SCHEMA_VERSION,
            )
        while current < SCHEMA_VERSION:
            target = current + 1
            migration = MIGRATIONS.get(target)
            if migration is None:
                raise RuntimeError(f"missing schema migration {target}")
            script = (
                "BEGIN IMMEDIATE;\n"
                + migration
                + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
                + f"VALUES ({target}, '{utc_now()}');\n"
                + f"PRAGMA user_version={target};\nCOMMIT;"
            )
            try:
                connection.executescript(script)
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise
            current = target
        return current

    def _connect_write(self) -> sqlite3.Connection:
        return self._connect_path(self.path, write=True)

    def _connect_read(self) -> sqlite3.Connection:
        return self._connect_path(self.path, write=False)

    def _connect_migration(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    @staticmethod
    def _connect_path(path: Path, *, write: bool) -> sqlite3.Connection:
        if write:
            connection = sqlite3.connect(path, timeout=5.0)
            connection.execute("PRAGMA journal_mode=WAL")
        else:
            uri = path.resolve().as_uri() + "?mode=ro"
            connection = sqlite3.connect(uri, timeout=5.0, uri=True)
            connection.execute("PRAGMA query_only=ON")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    @staticmethod
    def _schema_version(connection: sqlite3.Connection) -> int:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])

    @staticmethod
    def _scalar(connection: sqlite3.Connection, sql: str, parameters: tuple[Any, ...] = ()) -> int:
        row = connection.execute(sql, parameters).fetchone()
        assert row is not None
        return int(row[0])

    @staticmethod
    def _scalar_optional(connection: sqlite3.Connection, sql: str) -> str | None:
        row = connection.execute(sql).fetchone()
        return None if row is None else str(row[0])

    def _default_backup_path(self) -> Path:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return self.path.parent / "backups" / f"tarkov_optimizer-{stamp}-{uuid.uuid4().hex[:8]}.sqlite3"

    def _default_migration_backup_path(self, schema_version: int) -> Path:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return (
            self.path.parent
            / "backups"
            / (f"pre-migration-{self.path.stem}-v{schema_version}-{stamp}-{uuid.uuid4().hex[:8]}.sqlite3")
        )

    def _prune_migration_backups(self) -> None:
        backup_dir = self.path.parent / "backups"
        backups = sorted(
            backup_dir.glob(f"pre-migration-{self.path.stem}-v*-*.sqlite3"),
            key=lambda item: (item.stat().st_mtime_ns, item.name),
            reverse=True,
        )
        for obsolete in backups[3:]:
            obsolete.unlink(missing_ok=True)
            _manifest_path(obsolete).unlink(missing_ok=True)

    @staticmethod
    def _sqlite_copy(source_path: Path, destination_path: Path) -> None:
        destination_path.unlink(missing_ok=True)
        with closing(sqlite3.connect(source_path)) as source, closing(sqlite3.connect(destination_path)) as destination:
            source.backup(destination)

    @staticmethod
    def _remove_sidecars(path: Path) -> None:
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(path) + suffix)
            try:
                sidecar.unlink(missing_ok=True)
            except OSError as error:
                raise AppError(
                    "database_sidecar_busy",
                    "数据库 sidecar 仍被占用，恢复已停止。",
                    EXIT_CONFLICT,
                    {"sidecar": sidecar.name},
                ) from error

    def _display_path(self) -> str:
        try:
            return str(self.path.resolve().relative_to(Path.cwd().resolve()))
        except ValueError:
            return self.path.name


def _manifest_path(database_backup: Path) -> Path:
    return database_backup.with_name(database_backup.name + ".manifest.json")


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    temp = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
