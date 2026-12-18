"""Small, invented slot graphs for the game preview contract."""

from __future__ import annotations

import unittest
from dataclasses import replace
from time import monotonic
from typing import Any

from tarkov_core.equivalents import Alternatives
from tarkov_optimizer_cli.loadout_model import (
    LoadoutModelMode,
    ParentSlotRule,
    ProcurementChoice,
    ProcurementSourceKind,
    ProductionLoadoutModel,
    ProductionModelCandidate,
    ProductionModelSlot,
)
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints


def fixture(*, group: bool = True, budget: int = 500, exclude: tuple[str, ...] = ()) -> Alternatives:
    # Both branches contribute (5, 2). The tempting decoy has the same weighted
    # score but changes the two underlying game attributes. The second branch
    # consumes a shared batch and is incompatible with the alternate leaf.
    slots = []
    candidates = []
    for owner, slot, items in [
        ("base", "main", [("a", 3, 1, 7), ("b", 1, 0, 20), ("decoy", 8, 3, 2)]),
        ("a", "first", [("c", 2, 1, 3)]),
        ("b", "second", [("d", 4, 2, 20)]),
        ("base", "side", [("s", 0, 0, 1), ("t", 0, 0, 4)]),
    ]:
        keys = tuple(it[0] for it in items)
        slots.append(ProductionModelSlot(slot, owner, slot, (ParentSlotRule(owner, True, keys),), keys))
        for item, attr1, attr2, cost in items:
            batch = "shared" if item in {"b", "d"} else item
            choice = ProcurementChoice(item, batch, ProcurementSourceKind.ROUTE, batch, item, cost)
            candidates.append(
                ProductionModelCandidate(
                    item, slot, owner, slot, item, (), attr1, attr2, ("t",) if item == "b" else (), (), (), (choice,)
                )
            )
    model = ProductionLoadoutModel(
        1,
        LoadoutModelMode.FULL,
        "demo",
        "base",
        (),
        0,
        0,
        (),
        (),
        (),
        tuple(slots),
        tuple(candidates),
        (),
        (),
        True,
        True,
        (),
        item_graph=True,
    )
    domain = {
        "tree": {"attributes": {"ergonomics": 5, "recoil": 2}, "actualCostRUB": 11},
        "storage": {},
        "solution": {
            "netCostRUB": 11,
            "ergonomicsMilli": 5,
            "recoilPercentageMilli": 2,
            "solutionId": "initial",
            "procurementBatches": [],
            "selections": [
                {"path": p, "candidateId": i}
                for p, i in [("root/main", "a"), ("root/main/first", "c"), ("root/side", "s")]
            ],
        },
    }
    roles = {"main": "test-group", "first": "test-group"} if group else {}
    return Alternatives(
        model, ProductionSolveConstraints(budget_max_rub=budget, excluded_item_ids=exclude), domain, roles, 3000
    )


def find(session: Alternatives, key: str = "") -> dict[str, Any]:
    return session.search(key, monotonic() + 4)


def group_fixture(
    graph: list[tuple[str, str, bool, list[tuple[str, int, int]]]],
    selected: dict[str, str],
    costs: dict[str, int] | None = None,
) -> Alternatives:
    slots = []
    candidates = []
    for owner, slot, required, choices in graph:
        ids = tuple(item for item, _, _ in choices)
        keys = tuple(f"{slot}:{item}" for item in ids)
        slots.append(ProductionModelSlot(slot, owner, slot, (ParentSlotRule(owner, required, ids),), keys))
        for key, (item, first, second) in zip(keys, choices, strict=True):
            route = ProcurementChoice(item, item, ProcurementSourceKind.ROUTE, item, item, (costs or {}).get(item, 1))
            candidates.append(
                ProductionModelCandidate(key, slot, owner, slot, item, (), first, second, (), (), (), (route,))
            )
    model = replace(fixture().data, slots=tuple(slots), candidates=tuple(candidates))
    domain = {
        "tree": {"actualCostRUB": len(selected)},
        "solution": {
            "netCostRUB": len(selected),
            "ergonomicsMilli": 10,
            "recoilPercentageMilli": 6,
            "solutionId": "initial",
            "procurementBatches": [],
            "selections": [{"path": path, "candidateId": key} for path, key in selected.items()],
        },
    }
    roles = {"outer": "same", "inner": "same"}
    return Alternatives(model, ProductionSolveConstraints(), domain, roles, 3000)


def nested_fixture() -> Alternatives:
    # A/B/C and D/F/G both total (10, 6). D can also replace B with C
    # reparented, while H/I can only replace B/C as a complete subtree.
    return group_fixture(
        [
            ("base", "outer", True, [("A", 2, 1), ("D", 3, 2)]),
            ("A", "inner", True, [("B", 3, 2), ("D", 3, 2), ("H", 6, 1)]),
            ("B", "b_child", True, [("C", 5, 3)]),
            ("D", "d_child", True, [("C", 5, 3), ("F", 3, 1)]),
            ("F", "f_child", True, [("G", 4, 3)]),
            ("H", "h_child", True, [("I", 2, 4)]),
        ],
        {"root/outer": "outer:A", "root/outer/inner": "inner:B", "root/outer/inner/b_child": "b_child:C"},
    )


class EquivalentTests(unittest.TestCase):
    def test_child_owns_both_same_slot_and_cross_slot_swaps(self) -> None:
        graph = [
            ("base", "outer", True, [("A", 7, 4)]),
            ("A", "inner", False, [("B", 3, 2), ("C", 3, 2)]),
            ("A", "other", False, [("D", 3, 2), ("wrong", 3, 3)]),
        ]
        for role in ("same", "different", None):
            with self.subTest(role=role):
                session = group_fixture(graph, {"root/outer": "outer:A", "root/outer/inner": "inner:B"})
                if role:
                    session.roles["inner"] = role
                else:
                    session.roles.pop("inner")
                panels = {p["anchor"]: p for p in find(session)["panels"]}
                self.assertEqual(set(panels), {"B"})
                options = {o["itemId"]: o["key"] for o in panels["B"]["options"]}
                self.assertEqual(set(options), {"B", "C", "D"})
                changed = find(session, options["D"])
                self.assertEqual(changed["view"]["tree"]["items"][-1], {"itemId": "D", "path": "root/outer/other"})
                self.assertEqual(find(session, "initial")["key"], "initial")

    def test_nested_leaf_without_replacements_does_not_create_an_empty_panel(self) -> None:
        session = fixture()
        self.assertEqual(session.group_roots(session.primary.selected), {"root/main", "root/main/first"})
        view = find(session)
        panels = {p["anchor"]: p for p in view["panels"]}
        self.assertEqual(set(panels), {"a", "s"})
        self.assertEqual([o["itemId"] for o in panels["a"]["options"]], ["a", "b"])
        self.assertEqual([o["cost"] for o in panels["a"]["options"]], [11, 21])
        self.assertEqual([o["cost"] for o in panels["s"]["options"]], [11, 14])
        switched = find(session, panels["a"]["options"][1]["key"])
        self.assertEqual(switched["view"]["tree"]["actualCostRUB"], 21)
        self.assertEqual(len(switched["view"]["storage"]["procurementBatches"]), 2)
        self.assertEqual([p["anchor"] for p in switched["panels"]], ["b"])
        self.assertEqual(find(session, "initial")["view"]["tree"]["actualCostRUB"], 11)

    def test_nested_groups_search_both_scopes_and_preserve_the_outer_parent(self) -> None:
        for role in ("same", "different"):
            with self.subTest(role=role):
                session = nested_fixture()
                session.roles["inner"] = role
                panels = {p["anchor"]: p for p in find(session)["panels"]}
                self.assertEqual(set(panels), {"A", "B"})
                self.assertTrue(all(p["group"] for p in panels.values()))
                outer = {o["itemId"]: o["key"] for o in panels["A"]["options"]}
                inner = {o["itemId"]: o["key"] for o in panels["B"]["options"]}
                self.assertEqual(set(outer), {"A", "D"})
                self.assertEqual(set(inner), {"B", "D", "H"})
                for scope, expected in ((inner["D"], ["A", "D", "C"]), (outer["D"], ["D", "F", "G"])):
                    tree = find(session, scope)["view"]["tree"]
                    self.assertEqual([row["itemId"] for row in tree["items"]], ["base", *expected])
                    self.assertEqual(tree["actualCostRUB"], 3)
                    find(session, "initial")

    def test_each_item_gets_one_cheapest_completion_before_the_limit(self) -> None:
        children = [(f"child-{i}", 3, 2) for i in range(30)]
        session = group_fixture(
            [
                ("base", "outer", True, [("A", 10, 6), ("D", 7, 4), ("E", 10, 6)]),
                ("D", "ordinary", True, children),
            ],
            {"root/outer": "outer:A"},
            {**{name: 31 - i for i, (name, _, _) in enumerate(children)}, "E": 100},
        )
        root = find(session)["panels"][0]
        self.assertFalse(root["limited"])
        self.assertEqual([(o["itemId"], o["cost"]) for o in root["options"]], [("A", 1), ("D", 3), ("E", 100)])
        self.assertTrue(all("items" not in o for o in root["options"]))
        switched = find(session, root["options"][1]["key"])
        self.assertEqual(switched["view"]["tree"]["items"][-1]["itemId"], "child-29")
        panels = {p["anchor"]: p for p in switched["panels"]}
        self.assertTrue(panels["child-29"]["limited"])
        selected = find(session, panels["child-29"]["options"][1]["key"])
        tree = selected["view"]["tree"]
        self.assertEqual([n["itemId"] for n in tree["items"]], ["base", "D", "child-28"])
        self.assertEqual(tree["actualCostRUB"], 4)
        parent = next(p for p in selected["panels"] if p["anchor"] == "D")
        self.assertEqual([o["cost"] for o in parent["options"] if o["itemId"] == "D"], [4])
        back = find(session, "initial")
        again = find(session, back["panels"][0]["options"][1]["key"])
        self.assertEqual(again["view"]["tree"]["actualCostRUB"], 3)

    def test_unmapped_branch_inside_group_can_switch_its_own_descendants(self) -> None:
        session = nested_fixture()
        session.roles = {"outer": "same"}
        panels = {p["anchor"]: p for p in find(session)["panels"]}
        pick = next(o for o in panels["B"]["options"] if o["itemId"] == "H")
        tree = find(session, pick["key"])["view"]["tree"]
        self.assertEqual([n["itemId"] for n in tree["items"]], ["base", "A", "H", "I"])

    def test_changing_second_child_preserves_manual_first_child(self) -> None:
        session = group_fixture(
            [
                ("base", "outer", True, [("A", 5, 3)]),
                ("A", "one", True, [("B", 2, 1), ("D", 2, 1)]),
                ("A", "two", True, [("C", 3, 2), ("E", 3, 2)]),
            ],
            {"root/outer": "outer:A", "root/outer/one": "one:B", "root/outer/two": "two:C"},
            {"D": 9, "E": 11},
        )
        view = find(session)
        self.assertEqual({p["anchor"] for p in view["panels"]}, {"B", "C"})
        for before, after in (("B", "D"), ("C", "E")):
            panel = next(p for p in view["panels"] if p["anchor"] == before)
            view = find(session, next(o["key"] for o in panel["options"] if o["itemId"] == after))
        self.assertEqual([n["itemId"] for n in view["view"]["tree"]["items"]], ["base", "A", "D", "E"])
        self.assertEqual(view["view"]["tree"]["actualCostRUB"], 21)

    def test_excluding_a_root_choice_still_allows_that_item_as_a_descendant(self) -> None:
        session = group_fixture(
            [
                ("base", "outer", True, [("A", 10, 6), ("B", 10, 6), ("D", 0, 0)]),
                ("D", "child", True, [("B", 10, 6)]),
            ],
            {"root/outer": "outer:A"},
        )
        options = find(session)["panels"][0]["options"]
        self.assertEqual([(o["itemId"], o["cost"]) for o in options], [("A", 1), ("B", 1), ("D", 2)])

    def test_same_role_can_reappear_below_an_unmapped_slot(self) -> None:
        session = nested_fixture()
        session.roles = {"outer": "same", "b_child": "same"}
        self.assertEqual(session.group_roots(session.primary.selected), {"root/outer", "root/outer/inner/b_child"})

    def test_category_cannot_create_a_group_or_mask_a_named_descendant(self) -> None:
        session = fixture(group=False)
        session.by_key["a"] = replace(session.by_key["a"], category_ids=("55818a594bdc2db9688b456a",))
        self.assertEqual(session.group_roots(session.primary.selected), set())
        session.roles = {"first": "mod_stock"}
        self.assertEqual(session.group_roots(session.primary.selected), {"root/main/first"})

    def test_different_explicit_roles_can_nest(self) -> None:
        session = fixture()
        session.roles["first"] = "another-group"
        self.assertEqual(session.group_roots(session.primary.selected), {"root/main", "root/main/first"})

    def test_no_subtree_expansion_outside_scoped_roots(self) -> None:
        self.assertEqual([p["anchor"] for p in find(fixture(group=False))["panels"]], ["s"])

    def test_no_over_budget_or_excluded_options(self) -> None:
        self.assertEqual(find(fixture(budget=12))["panels"], [])
        self.assertEqual(find(fixture(exclude=("d", "t")))["panels"], [])

    def test_default_prefers_lowest_known_total_without_overriding_manual_choice(self) -> None:
        session = fixture()
        session.primary.cost = 31
        first = find(session)
        self.assertEqual(first["view"]["tree"]["actualCostRUB"], 14)
        self.assertEqual(find(session, "initial")["key"], "initial")

    def test_stale_selection_and_time_limit(self) -> None:
        session = fixture()
        with self.assertRaises(ValueError):
            find(session, "forged")
        limited = session.search("", monotonic() - 1)
        self.assertTrue(limited["limited"])
        self.assertEqual(limited["panels"], [])
