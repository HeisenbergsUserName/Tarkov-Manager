from __future__ import annotations

import pytest

from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_preset import (
    BaselineType,
    ItemDefinition,
    PresetContent,
    PresetDefinition,
    SlotDefinition,
    TreeChangeKind,
    diff_preset_trees,
    format_child_path,
    format_root_path,
    hydrate_default_preset,
    parse_instance_path,
    validate_baseline_selection,
)


def _item(
    item_id: str,
    *,
    slots: tuple[SlotDefinition, ...] = (),
    types: tuple[str, ...] = (),
    categories: tuple[str, ...] = (),
    conflicting_items: tuple[str, ...] = (),
    conflicting_categories: tuple[str, ...] = (),
    conflicting_slots: tuple[str, ...] = (),
) -> ItemDefinition:
    return ItemDefinition(
        item_id=item_id,
        types=types,
        category_ids=categories,
        slots=slots,
        conflicting_item_ids=conflicting_items,
        conflicting_category_ids=conflicting_categories,
        conflicting_slot_ids=conflicting_slots,
    )


def _slot(
    slot_id: str,
    *allowed: str,
    required: bool = False,
    allowed_categories: tuple[str, ...] = (),
    excluded_items: tuple[str, ...] = (),
    excluded_categories: tuple[str, ...] = (),
) -> SlotDefinition:
    return SlotDefinition(
        slot_id=slot_id,
        required=required,
        allowed_item_ids=allowed,
        allowed_category_ids=allowed_categories,
        excluded_item_ids=excluded_items,
        excluded_category_ids=excluded_categories,
    )


def _preset(*contents: tuple[str, int], preset_id: str = "preset", root: str = "gun") -> PresetDefinition:
    return PresetDefinition(
        preset_id=preset_id,
        types=("preset",),
        base_item_id=root,
        contents=tuple(PresetContent(item_id, count) for item_id, count in contents),
    )


def _error_code(callable_: object) -> str:
    with pytest.raises(AppError) as caught:
        callable_()  # type: ignore[operator]
    return caught.value.code


def test_path_round_trip_is_locale_free_and_percent_encodes_delimiters() -> None:
    root = format_root_path("weapon/root")
    child = format_child_path(root, 2, "mod:stock", "item/stock", 3)

    assert root == "root:weapon%2Froot"
    assert child == "root:weapon%2Froot/2:mod%3Astock:item%2Fstock:3"
    parsed = parse_instance_path(child)
    assert parsed.root_item_id == "weapon/root"
    assert parsed.segments[0].slot_index == 2
    assert parsed.segments[0].slot_id == "mod:stock"
    assert parsed.segments[0].item_id == "item/stock"
    assert parsed.segments[0].ordinal == 3


@pytest.mark.parametrize(
    "path",
    ["gun", "root:", "root:gun/not-a-segment", "root:gun/-1:slot:item:0", "root:gun/0:slot:item:01"],
)
def test_path_parser_rejects_noncanonical_or_incomplete_paths(path: str) -> None:
    with pytest.raises(ValueError):
        parse_instance_path(path)


def test_hydration_selects_same_first_legal_tree_for_permuted_inputs() -> None:
    # "bridge" fits either root slot. The stable candidate ordering must always choose slot-a.
    gun = _item("gun", slots=(_slot("slot-a", "bridge"), _slot("slot-b", "bridge")))
    bridge = _item("bridge")
    preset = _preset(("bridge", 1), ("gun", 1))

    first = hydrate_default_preset("gun", "preset", preset, {"bridge": bridge, "gun": gun})
    second = hydrate_default_preset("gun", "preset", preset, {"gun": gun, "bridge": bridge})

    expected = "root:gun/0:slot-a:bridge:0"
    assert first.paths == ("root:gun", expected)
    assert second.paths == first.paths


def test_hydration_preserves_repeated_item_instances_and_filters_ammo() -> None:
    gun = _item("gun", slots=(_slot("left", "rail"), _slot("right", "rail")))
    rail = _item("rail")
    ammo = _item("ammo", types=("ammo",))
    tree = hydrate_default_preset(
        "gun",
        "preset",
        _preset(("ammo", 30), ("rail", 2), ("gun", 1)),
        {"gun": gun, "rail": rail, "ammo": ammo},
    )

    assert [(node.item_id, node.ordinal) for node in tree.nodes] == [("gun", 0), ("rail", 0), ("rail", 1)]
    assert tree.paths == ("root:gun", "root:gun/0:left:rail:0", "root:gun/1:right:rail:1")


@pytest.mark.parametrize(
    ("preset", "items", "expected"),
    [
        (_preset(("gun", 1), ("missing", 1)), {"gun": _item("gun")}, "preset_item_missing"),
        (_preset(("gun", 2)), {"gun": _item("gun")}, "preset_root_count_invalid"),
        (
            _preset(("gun", 1), ("mod", 1)),
            {"gun": _item("gun", slots=(_slot("mount", "other"),)), "mod": _item("mod")},
            "preset_hydration_invalid",
        ),
        (
            _preset(("gun", 1)),
            {"gun": _item("gun", slots=(_slot("required", "mod", required=True),))},
            "preset_hydration_invalid",
        ),
        (
            _preset(("gun", 1), ("mod", 1), ("blocker", 1)),
            {
                "gun": _item("gun", slots=(_slot("one", "mod"), _slot("two", "blocker"))),
                "mod": _item("mod", conflicting_items=("blocker",)),
                "blocker": _item("blocker"),
            },
            "preset_hydration_invalid",
        ),
    ],
)
def test_hydration_fails_closed_for_bad_references_slots_requirements_and_conflicts(
    preset: PresetDefinition, items: dict[str, ItemDefinition], expected: str
) -> None:
    assert _error_code(lambda: hydrate_default_preset("gun", "preset", preset, items)) == expected


def test_only_the_api_default_preset_baseline_is_accepted() -> None:
    preset = _preset(("gun", 1))
    items = {"gun": _item("gun")}

    assert (
        _error_code(lambda: hydrate_default_preset("gun", "preset", preset, items, baseline_type=BaselineType.CUSTOM))
        == "unsupported_baseline_type"
    )
    assert _error_code(lambda: hydrate_default_preset("gun", "other", preset, items)) == "default_preset_mismatch"
    invalid_type = PresetDefinition("preset", ("item",), "gun", (PresetContent("gun", 1),))
    assert _error_code(lambda: hydrate_default_preset("gun", "preset", invalid_type, items)) == "preset_type_invalid"
    wrong_root = PresetDefinition("preset", ("preset",), "other", (PresetContent("gun", 1),))
    assert (
        _error_code(lambda: hydrate_default_preset("gun", "preset", wrong_root, items)) == "preset_base_item_mismatch"
    )


def test_locked_paths_expand_ancestors_and_subtree_while_disabled_items_become_must_remove() -> None:
    tree = hydrate_default_preset(
        "gun",
        "preset",
        _preset(("gun", 1), ("mount", 1), ("sight", 1), ("grip", 1)),
        {
            "gun": _item("gun", slots=(_slot("mount", "mount"), _slot("grip", "grip"))),
            "mount": _item("mount", slots=(_slot("optic", "sight"),)),
            "sight": _item("sight"),
            "grip": _item("grip"),
        },
    )
    mount_path = "root:gun/0:mount:mount:0"
    sight_path = f"{mount_path}/0:optic:sight:0"
    selection = validate_baseline_selection(
        tree,
        disabled_item_ids=("grip",),
        locked_paths=(sight_path,),
        locked_subtree_paths=(mount_path,),
    )

    assert selection.must_remove_paths == ("root:gun/1:grip:grip:0",)
    assert selection.locked_paths == ("root:gun", mount_path, sight_path)


def test_locked_path_validation_rejects_missing_duplicate_and_must_remove_conflicts() -> None:
    tree = hydrate_default_preset(
        "gun",
        "preset",
        _preset(("gun", 1), ("rail", 2)),
        {"gun": _item("gun", slots=(_slot("left", "rail"), _slot("right", "rail"))), "rail": _item("rail")},
    )
    left, right = tree.paths[1:]

    assert (
        _error_code(lambda: validate_baseline_selection(tree, locked_paths=("root:gun/missing",)))
        == "locked_path_not_found"
    )
    assert (
        _error_code(lambda: validate_baseline_selection(tree, locked_paths=(left, right)))
        == "duplicate_locked_instances"
    )
    assert (
        _error_code(lambda: validate_baseline_selection(tree, excluded_item_ids=("rail",), locked_paths=(left,)))
        == "locked_excluded_conflict"
    )


def test_tree_diff_uses_exact_keep_slot_replace_unique_move_and_duplicate_remove_add() -> None:
    baseline = hydrate_default_preset(
        "gun",
        "preset",
        _preset(("gun", 1), ("keep", 1), ("replace-old", 1), ("move", 1), ("dup", 2)),
        {
            "gun": _item(
                "gun",
                slots=(
                    _slot("keep", "keep"),
                    _slot("replace", "replace-old"),
                    _slot("from", "move"),
                    _slot("dup-a", "dup"),
                    _slot("dup-b", "dup"),
                ),
            ),
            "keep": _item("keep"),
            "replace-old": _item("replace-old"),
            "move": _item("move"),
            "dup": _item("dup"),
        },
    )
    final = hydrate_default_preset(
        "gun",
        "final",
        _preset(("gun", 1), ("keep", 1), ("replace-new", 1), ("move", 1), ("dup", 1), preset_id="final"),
        {
            "gun": _item(
                "gun",
                slots=(
                    _slot("keep", "keep"),
                    _slot("replace", "replace-new"),
                    _slot("from", "unused"),
                    _slot("dup-a", "unused"),
                    _slot("dup-b", "unused"),
                    _slot("to", "move"),
                    _slot("dup-new", "dup"),
                ),
            ),
            "keep": _item("keep"),
            "replace-new": _item("replace-new"),
            "move": _item("move"),
            "dup": _item("dup"),
        },
    )

    changes = diff_preset_trees(baseline, final)
    kinds = [(change.kind, change.item_id, change.other_item_id) for change in changes]
    assert (TreeChangeKind.KEPT, "keep", None) in kinds
    assert (TreeChangeKind.REPLACED, "replace-old", "replace-new") in kinds
    assert (TreeChangeKind.MOVED, "move", None) in kinds
    assert sum(change.kind is TreeChangeKind.REMOVED and change.item_id == "dup" for change in changes) == 2
    assert sum(change.kind is TreeChangeKind.ADDED and change.item_id == "dup" for change in changes) == 1
