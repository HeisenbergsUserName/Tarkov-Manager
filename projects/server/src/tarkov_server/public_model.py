"""Read-only snapshot port and public-only optimization composition."""

import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import NoReturn

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.loadout_application import LoadoutApplicationService
from tarkov_optimizer_cli.loadout_optimize_service import (
    PublicProcurementIndex,
    build_optimize_operation_binding,
)
from tarkov_optimizer_cli.loadout_requests import LoadoutCommand
from tarkov_optimizer_cli.loadout_runtime import unrouted_binding
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshot,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION

PRIVATE_TABLES = (
    "platform_import_runs",
    "platform_import_files",
    "economy_routes",
    "loadout_procurement_batches",
    "loadout_result_nodes",
    "loadout_sensitivity_points",
    "loadout_result_seals",
    "loadout_sensitivity_seals",
    "loadout_result_idempotency_keys",
    "market_analysis_contexts",
    "platform_settings",
    "platform_results",
    "platform_artifacts",
    "profile_profiles",
    "profile_revisions",
    "profile_trader_levels",
    "profile_task_states",
    "loadout_plans",
    "loadout_results",
    "loadout_delivery_receipts",
    "loadout_delivery_exports",
    "loadout_sensitivity_runs",
    "market_analyses",
    "market_filter_presets",
)
Stamp = tuple[int, int, int, int, int]


class CatalogChanged(RuntimeError):
    """No result may leave this release if any snapshot check fails."""


class PublicDatabase(DatabaseManager):
    """A published catalog is a closed, immutable file. No desktop locks or write adapters."""

    @contextmanager
    def read_session(self):
        uri = self.path.as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA temp_store=MEMORY")
            if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise CatalogChanged("schema mismatch")
            yield conn

    def write_session(self, *args, **kwargs):
        raise PermissionError("Public data is read-only")


def generation(path: Path) -> Stamp:
    try:
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o222
            or any(os.path.lexists(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal"))
        ):
            raise CatalogChanged("expected immutable standalone SQLite file")
        return (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    except OSError as exc:
        raise CatalogChanged("catalog inaccessible") from exc


def check_database(path: Path, stamp: Stamp, snapshot: FrozenLoadoutSnapshot | None = None) -> None:
    if generation(path) != stamp:
        raise CatalogChanged("release changed")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            if con.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise CatalogChanged("unexpected journal mode")
            for table in PRIVATE_TABLES:
                if con.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone():
                    raise CatalogChanged("non-public state")
            if snapshot is not None:
                ctx = snapshot.context
                if (
                    ctx.profile_revision is not None
                    or con.execute("PRAGMA user_version").fetchone() != (ctx.schema_version,)
                    or con.execute("SELECT revision_id FROM catalog_revisions WHERE active=1").fetchall()
                    != [(ctx.catalog_revision,)]
                    or con.execute(
                        "SELECT generation_id, catalog_revision_id FROM economy_generations WHERE active=1 AND mode=?",
                        (ctx.mode,),
                    ).fetchall()
                    != [(ctx.economy_generation, ctx.catalog_revision)]
                ):
                    raise CatalogChanged("active data version mismatch")
    except sqlite3.Error as exc:
        raise CatalogChanged("catalog validation failed") from exc
    if generation(path) != stamp:
        raise CatalogChanged("release changed during validation")


@dataclass(frozen=True, slots=True)
class PublicSnapshot:
    path: Path
    stamp: Stamp
    index: PublicProcurementIndex

    def freeze(self, selector: SnapshotSelector) -> FrozenLoadoutSnapshot:
        snap = self.index.snapshot
        if (
            selector != snap.selector
            or selector.mode != snap.context.mode
            or generation(self.path) != self.stamp
        ):
            raise CatalogChanged("public selector mismatch")
        return snap

    def assert_current(self, snapshot: FrozenLoadoutSnapshot) -> None:
        if snapshot is not self.index.snapshot:
            raise CatalogChanged("stale public snapshot")
        check_database(self.path, self.stamp, snapshot)

    def deliver(self, candidate: object, output: object) -> NoReturn:
        raise PermissionError("public service cannot save or export")

    def application(self) -> LoadoutApplicationService:
        disabled = unrouted_binding()
        bindings = {command: disabled for command in LoadoutCommand}
        bindings[LoadoutCommand.SENSITIVITY] = replace(disabled, supports_partial=True)
        bindings[LoadoutCommand.OPTIMIZE] = build_optimize_operation_binding(
            ProductionSolverAdapter(), public=self.index
        )
        return LoadoutApplicationService(self, bindings, self)
