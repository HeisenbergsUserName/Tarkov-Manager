"""Offline checks of the public port. No real catalog, visitor or network access."""

import sqlite3
import stat
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tarkov_server import public_model as model  # noqa: E402


class PublicModelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve() / "public.db"
        self.ctx = SimpleNamespace(
            schema_version=17,
            catalog_revision="current",
            economy_generation="A",
            mode="pve",
            profile_revision=None,
        )
        self.snapshot = SimpleNamespace(
            context=self.ctx, selector=SimpleNamespace(mode="pve", profile_id=None)
        )
        with closing(sqlite3.connect(self.path)) as db:
            for name in model.PRIVATE_TABLES:
                db.execute("CREATE TABLE " + name + " (id INTEGER)")
            db.executescript("""
                PRAGMA user_version=17;
                CREATE TABLE catalog_revisions(revision_id, active);
                INSERT INTO catalog_revisions VALUES('current',1),('archived',0);
                CREATE TABLE economy_generations(generation_id, catalog_revision_id, active, mode);
                INSERT INTO economy_generations VALUES ('A','current',1,'pve'), ('B','current',1,'pvp');
            """)
        self.path.chmod(stat.S_IRUSR)
        self.addCleanup(self.path.chmod, stat.S_IWRITE | stat.S_IREAD)
        self.stamp = model.generation(self.path)
        self.port = model.PublicSnapshot(self.path, self.stamp, SimpleNamespace(snapshot=self.snapshot))

    def change(self, sql):
        self.path.chmod(stat.S_IWRITE | stat.S_IREAD)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(sql)
            db.commit()
        self.path.chmod(stat.S_IRUSR)
        return model.generation(self.path)

    def test_only_own_public_snapshot_and_no_delivery(self):
        self.assertIs(self.snapshot, self.port.freeze(self.snapshot.selector))
        self.port.assert_current(self.snapshot)
        with self.assertRaises(model.CatalogChanged):
            self.port.freeze(SimpleNamespace(mode="pve", profile_id="private"))
        with self.assertRaises(model.CatalogChanged):
            self.port.assert_current(SimpleNamespace(**vars(self.snapshot)))
        with self.assertRaises(PermissionError):
            self.port.deliver(object(), object())

    def test_invalid_context(self):
        for key, value in (
            ("mode", "pvp"),
            ("profile_revision", "private"),
            ("catalog_revision", "archived"),
            ("schema_version", 18),
            ("economy_generation", "B"),
        ):
            with self.subTest(field=key):
                ctx = SimpleNamespace(**{**vars(self.ctx), key: value})
                with self.assertRaises(model.CatalogChanged):
                    model.check_database(self.path, self.stamp, SimpleNamespace(context=ctx))

    def test_ambiguous_active_economy(self):
        new = self.change("INSERT INTO economy_generations VALUES('A','current',1,'pve')")
        with self.assertRaises(model.CatalogChanged):
            model.check_database(self.path, new, self.snapshot)
        with self.assertRaises(model.CatalogChanged):
            self.port.assert_current(self.snapshot)

    def test_private_table_cannot_enter_preheat(self):
        for table in model.PRIVATE_TABLES:
            with self.subTest(table=table):
                new = self.change("INSERT INTO " + table + " VALUES(1)")
                with self.assertRaises(model.CatalogChanged):
                    model.check_database(self.path, new)
                self.change("DELETE FROM " + table)

    def test_transaction_sidecar_blocks_reuse(self):
        for suffix in ("-wal", "-shm", "-journal"):
            marker = Path(str(self.path) + suffix)
            marker.touch()
            with self.assertRaises(model.CatalogChanged):
                self.port.freeze(self.snapshot.selector)
            marker.unlink()
        self.port.assert_current(self.snapshot)
