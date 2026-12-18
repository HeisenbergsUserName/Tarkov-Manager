"""Mode, timestamp, missing-value and archive retention invariants."""

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tarkov_server import history as h  # noqa: E402
from tarkov_server import normalize  # noqa: E402


def packages(stamp):
    result = {}
    for i, mode in enumerate(h.MODES):
        result[mode] = {
            "data": {
                "fleaMarket": {"enabled": True},
                "items": {
                    "example": {
                        "lastScan": h.iso(stamp),
                        "lastLowPrice": 10 + i,
                        "avg24hPrice": 50,
                        "lastOfferCount": 0,
                        "low24hPrice": 5,
                        "high24hPrice": 60,
                    },
                    "missing": {"lastScan": h.iso(stamp), "lastLowPrice": None, "avg24hPrice": 50},
                    "invalid": {"lastScan": h.iso(stamp + 1), "lastLowPrice": 11},
                    "blocked": {"lastScan": h.iso(stamp), "lastLowPrice": 10, "types": ["noFlea"]},
                },
            }
        }
    return result


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "prices.db"
        self.stamp = h.millis("2026-10-01T10:00:00.125Z")

    def test_barter_identity_includes_all_terms_except_id_and_input_order(self):
        inputs = [{"item": "a", "count": 2}, {"item": "b", "count": 1}]
        offer = dict(
            id="a",
            trader="t",
            requiredItems=inputs,
            offeredItem={"item": "c", "count": 1},
            restockAmount=3,
            buyLimit=1,
            minTraderLevel=2,
            taskUnlock=None,
        )
        duplicate = dict(offer, id="z", requiredItems=inputs[::-1])
        different = [
            dict(offer, id=str(i), **change)
            for i, change in enumerate(
                [
                    dict(trader="x"),
                    dict(restockAmount=4),
                    dict(buyLimit=2),
                    dict(minTraderLevel=1),
                    dict(taskUnlock="unlock"),
                    dict(offeredItem={"item": "c", "count": 2}),
                    dict(requiredItems=[{"item": "a", "count": 3}, inputs[1]]),
                    dict(requiredItems=[{**inputs[0], "attributes": {"level": 2}}, inputs[1]]),
                ]
            )
        ]
        self.assertEqual(list(normalize.unique_barters([duplicate, *different, offer])), [*different, offer])

    def test_flea_scans_ignore_metadata_updates(self):
        doc = packages(self.stamp)["pve"]["data"]
        doc["items"]["example"]["updated"] = h.iso(self.stamp + h.DAY)
        doc["items"]["undated"] = {"updated": h.iso(self.stamp), "lastLowPrice": 55}
        scans = normalize.flea_scans(doc)
        self.assertEqual(scans[0]["observedAt"], h.iso(self.stamp))
        self.assertEqual({scan["itemId"] for scan in scans}, {"example", "invalid"})

    def test_recover_only_recent_historical_lows_for_missing_scans(self):
        from tarkov_server.refresh import supplement_scans

        t = self.stamp
        h.record(self.file, packages(t), t)
        h.store_histories(
            self.file,
            [
                (
                    "pve",
                    "missing",
                    [{"timestamp": t - h.DAY, "priceMin": 77}, {"timestamp": t - 3600000, "priceMin": 88}],
                ),
                ("pve", "example", [{"timestamp": t - h.DAY, "priceMin": 44}]),
                ("pve", "old", [{"timestamp": t - 8 * h.DAY, "priceMin": 50}]),
                ("pvp", "missing", [{"timestamp": t, "priceMin": 999}]),
            ],
            t,
        )
        payload = {
            "mode": "pve",
            "quotes": [
                {"source": "flea", "itemId": k, "noFlea": False} for k in ("example", "old", "missing")
            ],
            "priceHistory": [{"itemId": "example", "observedAt": h.iso(t)}],
        }
        supplement_scans(payload, self.file, t)
        self.assertEqual(len(payload["priceHistory"]), 2)
        self.assertEqual(payload["priceHistory"][1]["unitPriceRUB"], 88)

    def test_actual_source_times_do_not_become_poll_times(self):
        t = self.stamp
        doc = packages(t)
        self.assertEqual(h.record(self.file, doc, t), dict.fromkeys(h.MODES, 2))
        for value in doc.values():
            del value["data"]["items"]["invalid"]
        self.assertEqual(h.record(self.file, doc, t + 1_800_000), dict.fromkeys(h.MODES, 0))
        with closing(h.Archive(self.file, t + 1_800_000)) as archive:
            for i, mode in enumerate(h.MODES):
                rows = archive.detail(mode, "example", 30)["points"]
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["lowRUB"], 10 + i)
                self.assertEqual(rows[0]["offerCount"], 0)
                self.assertEqual(rows[0]["avg24hRUB"], 50)
                self.assertEqual(rows[0]["observedAt"], "2026-10-01T10:00:00.125Z")
                self.assertEqual(archive.points(mode, "missing"), ())
                self.assertEqual(archive.rows(mode, "blocked"), [])
            with self.assertRaises(sqlite3.OperationalError):
                archive.db.execute("INSERT INTO scans VALUES(1,2,3)")

    def test_backfill_never_coarsens_or_double_counts_a_detailed_bucket(self):
        t = self.stamp
        h.record(self.file, packages(t), t)
        batch = [
            (
                "pvp",
                "example",
                [
                    {"timestamp": t - 2 * h.BUCKET, "price": 5},
                    {"timestamp": t - h.BUCKET, "priceMin": 6, "price": 25, "offerCountMin": 0},
                    {"timestamp": t + 500, "priceMin": 99, "price": 200, "offerCount": 2},
                    {"timestamp": t - h.KEEP - 1, "priceMin": 300},
                    {"timestamp": t + 86400000, "priceMin": 400},
                ],
            )
        ]
        self.assertEqual(h.store_histories(self.file, batch, t + 1000), 3)
        batch[0][2][1]["priceMin"] = 1
        self.assertEqual(h.store_histories(self.file, batch, t + 2000), 0)
        with closing(h.Archive(self.file, t)) as previous:
            self.assertEqual(len(previous.rows("pvp", "example")), 1)
        with closing(h.Archive(self.file, t + 2000)) as archive:
            self.assertEqual(len(archive.detail("pvp", "example", 1)["points"]), 4)
            self.assertEqual([p.unit_price_rub for p in archive.points("pvp", "example")], [6, 11])
            self.assertEqual([p.unit_price_rub for p in archive.points("pvps", "example")], [12])

    def test_rolling_30_days_and_atomic_failure(self):
        t = self.stamp
        h.record(self.file, packages(t), t)
        broken = packages(t + 1_800_000)
        del broken["pvps"]
        with self.assertRaises(KeyError):
            h.record(self.file, broken, t + 1_800_000)
        with closing(h.Archive(self.file, t + h.DAY)) as archive:
            self.assertEqual(len(archive.rows("pve", "example")), 1)
        h.record(self.file, packages(t + h.KEEP), t + h.KEEP)
        with closing(h.Archive(self.file, t + h.KEEP)) as archive:
            self.assertEqual(len(archive.rows("pve", "example")), 2)
        with h.writer(self.file) as db:
            h.prune(db, t + h.KEEP + 1)
            self.assertEqual(db.execute("select min(observed) from samples").fetchone()[0], t + h.KEEP)
            self.assertEqual(db.execute("select count(*) from scans").fetchone()[0], 1)

    def test_rotation_is_bounded_and_retries_failures(self):
        t = self.stamp
        docs = packages(t)
        tasks = h.pending(self.file, docs, t, 3)
        self.assertEqual(len(tasks), 3)
        h.store_histories(self.file, [(m, k, None if i == 0 else []) for i, (m, k) in enumerate(tasks)], t)
        next_tasks = h.pending(self.file, docs, t + 1_800_000, 50)
        self.assertFalse(set(tasks).intersection(next_tasks))
        self.assertIn(tasks[0], h.pending(self.file, docs, t + 3_600_000, 50))
        self.assertNotIn(tasks[1], h.pending(self.file, docs, t + 3_600_000, 50))

    def test_low_space_and_per_file_cap_do_not_modify_existing_records(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        h.record(self.file, packages(self.stamp), self.stamp)
        size = self.file.stat().st_size
        with patch.object(h.shutil, "disk_usage", return_value=SimpleNamespace(free=h.MIN_FREE + size)):
            self.assertFalse(h.capacity(self.file)["canBackfill"])
            with self.assertRaises(OSError):
                h.record(self.file, packages(self.stamp + 1800000), self.stamp + 1800000)
        with patch.object(
            h.shutil, "disk_usage", return_value=SimpleNamespace(free=h.MIN_FREE + size + h.BUILD_RESERVE)
        ):
            self.assertTrue(h.capacity(self.file)["canPublish"])
            self.assertFalse(h.capacity(self.file)["canBackfill"])
        with self.assertRaises(sqlite3.OperationalError):
            with h.writer(self.file, max_bytes=size + 4096) as db:
                h.append(
                    db,
                    (("pve", "many", i, 0, self.stamp, 200, 12, 199, None, None, None) for i in range(5000)),
                )
        with closing(h.Archive(self.file, self.stamp)) as archive:
            self.assertEqual(len(archive.rows("pve", "example")), 1)
            self.assertEqual(archive.db.execute("select count(*) from scans").fetchone()[0], 1)
            self.assertEqual(archive.db.execute("pragma integrity_check").fetchone()[0], "ok")

    def test_prunes_in_small_transactions_without_losing_recent_records(self):
        t = self.stamp
        with h.writer(self.file) as db:
            h.append(
                db, (("pve", "example", t + i, 0, t, 200, 12, 199, None, None, None) for i in range(6200))
            )
            db.commit()
            h.prune(db, t + h.KEEP + 6100)
            self.assertEqual(
                db.execute("select min(observed),count(*) from samples").fetchone(), (t + 6100, 100)
            )
            self.assertEqual(db.execute("select count(*) from series").fetchone()[0], 1)
