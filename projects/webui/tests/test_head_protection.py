"""Head protection uses the native per-zone details where available."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from build_head_protection import layers_for
from tarkov_optimizer_webui.head_protection import PROTECTION_FILE, protection_options


class HeadProtectionTest(unittest.TestCase):
    def test_zones_override_parent_and_keep_native_zeroes(self) -> None:
        part = dict(
            nameId="visor",
            armorMaterial="Glass",
            durability=10,
            bluntThroughput=0,
            zones=["Collider Type Eyes", "Collider Type Jaw"],
            ricochetX=0,
            ricochetY=0.6,
            ricochetZ=60,
        )
        part["class"] = 1
        item = {
            "armorClass": "0",
            "maxDurability": 0,
            "properties": {
                "class": 4,
                "material": "Aramid",
                "armorSlots": [
                    part,
                    dict(
                        part, nameId="shell", armorMaterial="Aramid", zones=["Collider Type BackHead"], **{"class": 4}
                    ),
                ],
            },
        }
        layers = layers_for(item)
        self.assertEqual([r["grade"] for r in layers], [1, 4])
        self.assertEqual(layers[0]["zones"], ["Eyes", "Jaw"])
        self.assertEqual(layers[0]["blunt"], 0)
        self.assertEqual(layers[0]["material"], "Glass")
        self.assertEqual(layers[0]["xyz"], [0, 0.6, 60])
        del part["ricochetX"]
        with self.assertRaises(ValueError):
            layers_for(item)

    def test_no_inferred_eyewear_zone(self) -> None:
        raw = {"properties": {"class": 1, "material": "Glass", "armorSlots": []}}
        glasses = layers_for(raw)[0]
        self.assertEqual(glasses["zones"], [])
        for attr in ("part", "blunt", "xyz", "durability"):
            self.assertIsNone(glasses[attr])
        self.assertEqual(layers_for({"properties": {"class": 0}}), [])
        self.assertEqual(layers_for({}), [])

    def test_packaged_projection(self) -> None:
        data = json.loads(PROTECTION_FILE.read_bytes())
        rows = data["items"]
        result = protection_options(data["revision"], data["contentDigest"], set(rows))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(rows), 483)
        self.assertEqual(sum(bool(v) for v in rows.values()), 197)
        self.assertEqual(sum(len(v) for v in rows.values()), 358)
        self.assertEqual(sum(bool(x["part"]) for v in rows.values() for x in v), 252)
        self.assertEqual(sum(not x["zones"] for v in rows.values() for x in v), 6)
        self.assertEqual(sum(len({x["grade"] for x in v}) > 1 for v in rows.values()), 11)
        self.assertEqual(sum(len({str(x["xyz"]) for x in v}) > 1 for v in rows.values()), 9)

    def test_mismatched_or_broken_data_is_unavailable(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.json"

            def status() -> str:
                return str(protection_options("a", "b", {"hat"}, path)["status"])

            self.assertEqual(status(), "missing")
            self.assertFalse(path.exists())
            data = dict(
                source="json.tarkov.dev",
                revision="a",
                contentDigest="b",
                items={"hat": layers_for({"properties": {"class": 3, "material": "Aramid"}})},
            )
            path.write_text(json.dumps(data))
            self.assertEqual(status(), "ok")
            self.assertEqual(protection_options("other", "b", {"hat"}, path), {"status": "stale"})
            self.assertEqual(protection_options("a", "wrong", {"hat"}, path), {"status": "stale"})
            self.assertEqual(protection_options("a", "b", {"hat", "second"}, path), {"status": "invalid"})
            rows = data["items"]
            assert isinstance(rows, dict)
            rows["hat"][0]["zones"] = ["Unrecognized"]
            path.write_text(json.dumps(data))
            self.assertEqual(status(), "invalid")
            path.write_text("not json")
            self.assertEqual(status(), "invalid")
