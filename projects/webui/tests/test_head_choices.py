"""Independent head projection fixtures, including a cyclic attachment catalog."""

import unittest
from typing import Any

from tarkov_core.head_choices import EYEWEAR, FACE_COVER, HEADPHONES, HEADWEAR, HELMET_HEADSET, head_choices
from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO


class HeadChoicesTest(unittest.TestCase):
    def test_root_positions_are_distinct_from_mountable_items_and_presets(self) -> None:
        def item(key: str, *cats: str, **kwargs: Any) -> CatalogItemDTO:
            return CatalogItemDTO(key, 1, 1, 1, (), category_ids=cats, **kwargs)

        rows = [
            item("helmet", HEADWEAR, slots=(CatalogSlotDTO("top", False, ("clip", "skip", "missing"), ("skip",)),)),
            item("package", HEADWEAR, item_types=("preset",)),
            item("hat", HEADWEAR),
            item("mask", FACE_COVER),
            item("glasses", EYEWEAR),
            item("phones", HEADPHONES),
            item("skip"),
            item("unrelated"),
            item("clip", slots=(CatalogSlotDTO("inner", False, ("attached",)),)),
            item("attached", HEADPHONES, HELMET_HEADSET, slots=(CatalogSlotDTO("cycle", False, ("clip",)),)),
        ]
        actual = head_choices(rows)
        self.assertEqual(
            {k: v["position"] for k, v in actual.items()},
            {
                "helmet": "head",
                "hat": "head",
                "mask": "face",
                "glasses": "eyes",
                "phones": "ears",
                "clip": None,
                "attached": None,
            },
        )
        self.assertEqual(actual["helmet"]["slots"][0]["ids"], ["clip"])
        self.assertEqual(actual["clip"]["slots"][0]["ids"], ["attached"])

    def test_directed_conflicts_survive_projection(self) -> None:
        mask = CatalogItemDTO(
            "mask",
            1,
            1,
            1,
            (),
            category_ids=(FACE_COVER,),
            conflicting_item_ids=("hat",),
            conflicting_category_ids=(EYEWEAR,),
            conflicting_slot_ids=("inner",),
        )
        facts = head_choices([mask])["mask"]
        self.assertEqual(facts["blockedItems"], ("hat",))
        self.assertEqual(facts["blockedCategories"], (EYEWEAR,))
        self.assertEqual(facts["blockedSlots"], ("inner",))
