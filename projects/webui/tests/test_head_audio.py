"""Validate the offline audio boundary and the two frequency models."""

import json
import shutil
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from build_head_audio import DIGEST, REVISION, bands
from tarkov_optimizer_webui.head_audio import API_FIELDS, AUDIO_DB, EXTERNAL_FIELDS, audio_options

DX5 = "69413241b1ce1e5fbb09ed0a"


class HeadAudioTest(unittest.TestCase):
    def test_sources_are_disjoint_and_references_are_complete(self) -> None:
        db = audio_options(REVISION, DIGEST)
        self.assertEqual(db["status"], "ok")
        self.assertEqual(len(db["phones"]), 28)
        self.assertEqual(len(db["levels"]), 112)
        for phone in db["phones"].values():
            self.assertEqual(set(phone["api"]), set(API_FIELDS))
            self.assertEqual(set(phone["extra"]), EXTERNAL_FIELDS)
            self.assertNotIn("RolloffMultiplier", phone["extra"])
            self.assertIn(phone["source"], db["providers"])
            self.assertEqual(bands(phone["extra"]), phone["bands"])
        self.assertEqual(db["phones"][DX5]["api"]["distanceModifier"], 1.055)
        self.assertEqual(db["phones"][DX5]["channels"], [-2, -5, -6, -10])
        self.assertEqual(db["median"]["channels"], [-4, -8, -6, -10])
        self.assertEqual(db["levels"]["5a7c4850e899ef00150be885"], "Low")
        self.assertEqual(db["levels"]["5aa7e276e5b5b000171d0647"], "High")
        self.assertEqual(db["levels"]["5a154d5cfcdbcb001a3b00da"], "None")
        with closing(sqlite3.connect(AUDIO_DB.as_uri() + "?mode=ro", uri=True)) as sql:
            self.assertEqual(sql.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(list(sql.execute("PRAGMA foreign_key_check")), [])
            self.assertEqual(sql.execute("SELECT count(*) FROM dev_equipment").fetchone()[0], 483)
            self.assertEqual(sql.execute("SELECT count(*) FROM external_mix WHERE source_id='carls'").fetchone()[0], 17)

    def test_unknown_catalog_and_missing_or_invalid_db_cannot_supply_values(self) -> None:
        self.assertEqual(audio_options("other", DIGEST), {"status": "stale"})
        self.assertEqual(audio_options(REVISION, "changed"), {"status": "stale"})
        with TemporaryDirectory() as tmp:
            copy = Path(tmp) / "audio.sqlite3"
            self.assertEqual(audio_options(REVISION, DIGEST, copy), {"status": "missing"})
            shutil.copyfile(AUDIO_DB, copy)
            with closing(sqlite3.connect(copy)) as db, db:
                db.execute(
                    "UPDATE external_mix SET parameters=? WHERE item_id=?", (json.dumps({"distanceModifier": 9}), DX5)
                )
            self.assertEqual(audio_options(REVISION, DIGEST, copy), {"status": "invalid"})
