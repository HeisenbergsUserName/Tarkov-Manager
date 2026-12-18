from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, cast

import pytest

from tarkov_optimizer_cli.loadout_operations import OperationAction, plan_loadout_operations
from tarkov_optimizer_cli.loadout_preset import TreeChange, TreeChangeKind

GOLDEN = Path(__file__).parents[3] / "docs" / "development" / "golden" / "m3-incremental-net-budget.json"


def _golden() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(GOLDEN.read_text(encoding="utf-8")))


def test_incremental_golden_operation_order_matches_signed_expected() -> None:
    fixture = _golden()
    changes = fixture["expected"]["changes"]
    values = (
        *(TreeChange(TreeChangeKind.KEPT, row["item_id"], row["path"], row["path"]) for row in changes["kept"]),
        *(
            TreeChange(
                TreeChangeKind.REPLACED,
                row["removed"],
                row["path"],
                row["path"],
                other_item_id=row["added"],
            )
            for row in changes["replaced"]
        ),
        *(TreeChange(TreeChangeKind.REMOVED, row["item_id"], baseline_path=row["path"]) for row in changes["removed"]),
        *(TreeChange(TreeChangeKind.ADDED, row["item_id"], final_path=row["path"]) for row in changes["added"]),
    )

    steps = plan_loadout_operations(values)
    rendered = [
        f"remove {step.baseline_path}"
        if step.action is OperationAction.REMOVE
        else f"install {step.final_path} {step.item_id}"
        for step in steps
    ]

    assert rendered == fixture["expected"]["operation_order"]
    assert [step.sequence for step in steps] == [1, 2, 3, 4, 5]


def test_parent_replacement_removes_deepest_descendant_then_installs_parent_before_child() -> None:
    old_parent = "root:gun/2:mount:old-parent:0"
    old_child = f"{old_parent}/0:optic:old-child:0"
    new_parent = "root:gun/2:mount:new-parent:0"
    new_child = f"{new_parent}/1:optic:new-child:0"
    parent = TreeChange(
        TreeChangeKind.REPLACED,
        "old-parent",
        old_parent,
        new_parent,
        other_item_id="new-parent",
    )
    removed_child = TreeChange(
        TreeChangeKind.REMOVED,
        "old-child",
        baseline_path=old_child,
        caused_by_ancestor_path=old_parent,
    )
    added_child = TreeChange(
        TreeChangeKind.ADDED,
        "new-child",
        final_path=new_child,
        caused_by_ancestor_path=new_parent,
    )

    steps = plan_loadout_operations((added_child, parent, removed_child))

    assert [(step.action, step.item_id) for step in steps] == [
        (OperationAction.REMOVE, "old-child"),
        (OperationAction.REMOVE, "old-parent"),
        (OperationAction.INSTALL, "new-parent"),
        (OperationAction.INSTALL, "new-child"),
    ]
    assert steps[0].baseline_path == old_child
    assert steps[0].final_path is None
    assert steps[0].caused_by_ancestor_path == old_parent
    assert steps[2].baseline_path == old_parent
    assert steps[2].final_path == new_parent
    assert steps[3].caused_by_ancestor_path == new_parent


def test_move_becomes_remove_and_install_with_both_paths_and_cause_preserved() -> None:
    change = TreeChange(
        TreeChangeKind.MOVED,
        "scope",
        baseline_path="root:gun/1:left:scope:0",
        final_path="root:gun/4:right:scope:0",
        caused_by_ancestor_path="root:gun/1:left:old-mount:0",
    )

    remove, install = plan_loadout_operations((change,))

    assert remove.action is OperationAction.REMOVE
    assert install.action is OperationAction.INSTALL
    assert remove.item_id == install.item_id == "scope"
    assert remove.baseline_path == install.baseline_path == change.baseline_path
    assert remove.final_path == install.final_path == change.final_path
    assert remove.caused_by_ancestor_path == install.caused_by_ancestor_path == change.caused_by_ancestor_path


def test_kept_nodes_and_empty_diff_generate_no_actions() -> None:
    kept = TreeChange(TreeChangeKind.KEPT, "scope", "root:gun/0:optic:scope:0", "root:gun/0:optic:scope:0")

    assert plan_loadout_operations(()) == ()
    assert plan_loadout_operations((kept,)) == ()


def test_duplicate_item_instances_remain_distinct_remove_steps() -> None:
    changes = (
        TreeChange(TreeChangeKind.REMOVED, "rail", baseline_path="root:gun/0:left:rail:0"),
        TreeChange(TreeChangeKind.REMOVED, "rail", baseline_path="root:gun/1:right:rail:1"),
    )

    steps = plan_loadout_operations(changes)

    assert len(steps) == 2
    assert [step.baseline_path for step in steps] == [change.baseline_path for change in changes]
    assert [step.item_id for step in steps] == ["rail", "rail"]


def test_same_depth_actions_use_numeric_slot_path_order_not_lexical_order() -> None:
    changes = (
        TreeChange(TreeChangeKind.REMOVED, "slot-ten", baseline_path="root:gun/10:ten:slot-ten:0"),
        TreeChange(TreeChangeKind.REMOVED, "slot-two", baseline_path="root:gun/2:two:slot-two:0"),
    )

    steps = plan_loadout_operations(changes)

    assert [step.item_id for step in steps] == ["slot-two", "slot-ten"]


@pytest.mark.parametrize(
    "change",
    [
        TreeChange(TreeChangeKind.REMOVED, "item"),
        TreeChange(TreeChangeKind.ADDED, "item"),
        TreeChange(TreeChangeKind.MOVED, "item", baseline_path="root:gun"),
        TreeChange(TreeChangeKind.REPLACED, "old", "root:gun", "root:gun", other_item_id=None),
        TreeChange(TreeChangeKind.KEPT, "item", "root:gun", "different"),
    ],
)
def test_invalid_change_shape_fails_closed(change: TreeChange) -> None:
    with pytest.raises(ValueError):
        plan_loadout_operations((change,))


def test_operation_steps_are_frozen() -> None:
    step = plan_loadout_operations((TreeChange(TreeChangeKind.ADDED, "part", final_path="root:gun/0:slot:part:0"),))[0]

    with pytest.raises(FrozenInstanceError):
        step.sequence = 99  # type: ignore[misc]
