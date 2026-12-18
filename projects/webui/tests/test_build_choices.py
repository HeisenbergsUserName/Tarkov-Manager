"""Small structural fixtures independent of prices and the installed game catalog."""

import unittest
from dataclasses import replace

from tarkov_core.build_choices import MAGAZINE_CATEGORY, build_choices
from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO
from tarkov_optimizer_cli.loadout_validation import IRON_SIGHT_CATEGORY, SIGHT_CATEGORY


def node(key: str, *children: str) -> CatalogItemDTO:
    slots = (CatalogSlotDTO("slot-" + key, False, children, ()),) if children else ()
    return CatalogItemDTO(key, 1, 1, 1, (), slots=slots)


class BuildChoicesTest(unittest.TestCase):
    def test_cycle_alternate_path_and_conflicts_with_ancestors(self) -> None:
        rows = (
            replace(node("root", "a", "b"), item_types=("gun",), category_ids=("base",)),
            node("a", "common"),
            replace(node("b", "common"), conflicting_item_ids=("alternative",)),
            node("common", "a", "alternative", "bad-item", "bad-category", "bad-slot", "bad-descendant"),
            node("alternative"),
            replace(node("bad-item"), conflicting_item_ids=("root",)),
            replace(node("bad-category"), conflicting_category_ids=("base",)),
            replace(node("bad-slot"), conflicting_slot_ids=("slot-root",)),
            replace(node("bad-descendant"), conflicting_slot_ids=("slot-common",)),
        )
        for catalog in (rows, tuple(reversed(rows))):
            with self.subTest(first=catalog[0].item_id):
                index = build_choices(catalog, tuple(row.item_id for row in rows))
                self.assertEqual(set(index.root_parts["root"]), {1, 2, 3, 4})
                self.assertEqual(index.root_categories, {"base"})
                self.assertNotIn("root", index.parts)

    def test_direct_only_magazines_and_no_traversal_through_other_roots(self) -> None:
        rows = (
            replace(
                node("root"),
                item_types=("weapon",),
                slots=(CatalogSlotDTO("slot", False, ("direct", "other", "excluded", "missing"), ("excluded",)),),
            ),
            replace(node("direct", "nested"), category_ids=(MAGAZINE_CATEGORY,)),
            replace(node("nested"), category_ids=(MAGAZINE_CATEGORY,)),
            replace(node("other", "leaf"), item_types=("gun",)),
            node("leaf"),
            node("excluded"),
        )
        index = build_choices(rows, tuple(row.item_id for row in rows))
        self.assertEqual(index.parts, {"direct", "nested", "leaf"})
        self.assertEqual(index.root_parts, {"root": [1, 2], "other": [4]})
        self.assertEqual(index.magazines, {"root": ["direct"], "other": []})
        self.assertEqual(index.policy_parts, {"direct"})

    def test_policy_union_includes_other_roots_but_not_unreachable_optics_or_iron(self) -> None:
        rows = (
            replace(node("a", "mount"), item_types=("gun",)),
            replace(node("b", "mag"), item_types=("weapon",)),
            replace(node("mount", "mag", "optic", "iron", "blocked"), category_ids=("mixed",)),
            replace(node("mag"), category_ids=(MAGAZINE_CATEGORY, "drum")),
            replace(node("optic"), category_ids=(SIGHT_CATEGORY, "mixed", "scope")),
            replace(node("iron"), category_ids=(SIGHT_CATEGORY, IRON_SIGHT_CATEGORY)),
            replace(node("blocked"), category_ids=(SIGHT_CATEGORY, "other"), conflicting_item_ids=("a",)),
        )
        keys = tuple(row.item_id for row in rows)
        index = build_choices(rows, keys)
        self.assertIn(keys.index("mag"), index.root_parts["a"])
        self.assertEqual(index.magazines, {"a": [], "b": ["mag"]})
        self.assertEqual(index.policy_parts, {"mag", "optic"})
        self.assertEqual(index.policy_categories, {MAGAZINE_CATEGORY, "drum", SIGHT_CATEGORY, "mixed", "scope"})
        self.assertEqual(build_choices(rows, keys[::-1]).policy_parts, index.policy_parts)
        self.assertEqual(build_choices(rows, tuple(k for k in keys if k != "b")).policy_parts, {"optic"})

    def test_mandatory_siblings_need_a_joint_completion_and_cache_tracks_edges(self) -> None:
        rows = (
            replace(
                node("root"),
                item_types=("gun",),
                slots=(
                    CatalogSlotDTO("optional", False, ("ok", "conflict", "dead"), ()),
                    CatalogSlotDTO("left", True, ("shared", "spare"), ()),
                    CatalogSlotDTO("right", True, ("shared",), ()),
                ),
            ),
            node("ok"),
            replace(node("conflict"), conflicting_item_ids=("spare",)),
            replace(node("dead"), slots=(CatalogSlotDTO("required", True, ("missing",), ()),)),
            node("shared"),
            node("spare"),
        )
        keys = tuple(row.item_id for row in rows)
        index = build_choices(rows, keys)
        self.assertEqual(index.root_parts["root"], [1, 4, 5])
        self.assertEqual(index.parts, set(keys[1:]))
        updated = (*rows[:2], node("conflict"), *rows[3:])
        self.assertEqual(build_choices(updated, keys).root_parts["root"], [1, 2, 4, 5])
