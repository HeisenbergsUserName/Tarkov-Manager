from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import cast

import pytest

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO, CatalogTextDTO
from tarkov_optimizer_cli.loadout_tree import (
    InstallationEdge,
    InstallationTree,
    ScaledAttributes,
    build_installation_tree,
)
from tarkov_optimizer_cli.loadout_validation import (
    CatalogConflictExtension,
    CatalogConflictRule,
    LoadoutCatalogProjection,
    LoadoutValidationResult,
    ProjectionValidationError,
    validate_loadout_tree,
)


def _item(
    item_id: str,
    *,
    categories: tuple[str, ...] = (),
    slots: tuple[CatalogSlotDTO, ...] = (),
    conflicts: tuple[str, ...] = (),
    attributes: tuple[tuple[str, int], ...] = (),
) -> CatalogItemDTO:
    return CatalogItemDTO(
        item_id=item_id,
        width=1,
        height=1,
        stack_max_size=1,
        texts=(CatalogTextDTO("en", item_id),),
        item_types=("gun",) if item_id in {"gun", "gun-root"} else (),
        category_ids=categories,
        slots=slots,
        conflicting_item_ids=conflicts,
        scaled_attributes=attributes,
    )


def _slot(
    slot_id: str,
    *allowed: str,
    required: bool = False,
    excluded: tuple[str, ...] = (),
) -> CatalogSlotDTO:
    return CatalogSlotDTO(slot_id, required, allowed, excluded)


def _complete_extension(*rules: CatalogConflictRule) -> CatalogConflictExtension:
    return CatalogConflictExtension(
        "signed-loadout-conflicts-v1",
        rules,
        category_conflicts_complete=True,
        slot_conflicts_complete=True,
    )


def _projection(
    items: tuple[CatalogItemDTO, ...],
    *,
    disabled: tuple[str, ...] = (),
    extension: CatalogConflictExtension | None = None,
) -> LoadoutCatalogProjection:
    return LoadoutCatalogProjection.from_catalog_items(
        "catalog-revision-1",
        items,
        disabled_item_ids=disabled,
        conflict_extension=extension if extension is not None else _complete_extension(),
        attribute_scale=1000,
        loadout_attributes_complete=True,
    )


@pytest.mark.parametrize(
    ("types", "has_slots", "accepted"),
    [
        ((), True, False),
        (("wearable",), True, False),
        (("ammo", "grenade"), True, False),
        (("gun", "specialSlot"), True, True),
        (("weapon",), True, True),
        (("weaponMod",), True, False),
        (("gun",), False, False),
        (("gun", "specialSlot"), False, False),
        (("weapon",), False, False),
    ],
)
def test_root_requires_type_and_slot(types: tuple[str, ...], has_slots: bool, accepted: bool) -> None:
    item = replace(_item("sample", slots=(_slot("optional"),) if has_slots else ()), item_types=types)
    projection = _projection((item,))
    tree = build_installation_tree("sample", (), root_ref="root", root_attributes=ScaledAttributes(1000, ()))
    result = validate_loadout_tree(tree, projection)
    assert result.valid is accepted
    assert {d.code for d in result.diagnostics} == (set() if accepted else {"root_not_weapon"})


def _core_items(*, precision_conflicts: bool = True) -> tuple[CatalogItemDTO, ...]:
    return (
        _item(
            "gun-root",
            slots=(
                _slot("optic", "optic-basic", "optic-precision", required=True),
                _slot("muzzle", "muzzle-brake", "suppressor-body", required=True),
            ),
        ),
        _item("optic-basic", categories=("optic",)),
        _item(
            "optic-precision",
            categories=("optic",),
            conflicts=("suppressor-body",) if precision_conflicts else (),
        ),
        _item("muzzle-brake", categories=("muzzle",)),
        _item(
            "suppressor-body",
            categories=("muzzle",),
            slots=(_slot("mount", "suppressor-mount", required=True),),
        ),
        _item("suppressor-mount", categories=("mount",)),
    )


def _tree(*item_ids: str) -> InstallationTree:
    edges: list[InstallationEdge] = []
    if "optic-basic" in item_ids:
        edges.append(InstallationEdge("root", "optic", "optic", "optic-basic"))
    if "optic-precision" in item_ids:
        edges.append(InstallationEdge("root", "optic", "optic", "optic-precision"))
    if "muzzle-brake" in item_ids:
        edges.append(InstallationEdge("root", "muzzle", "muzzle", "muzzle-brake"))
    if "suppressor-body" in item_ids:
        edges.append(InstallationEdge("root", "suppressor", "muzzle", "suppressor-body"))
    if "suppressor-mount" in item_ids:
        edges.append(InstallationEdge("suppressor", "mount", "mount", "suppressor-mount"))
    return build_installation_tree(
        "gun-root",
        tuple(edges),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )


def _codes(result: LoadoutValidationResult) -> list[str]:
    return [diagnostic.code for diagnostic in result.diagnostics]


def test_hand_calculated_core_golden_legal_and_rejected_structures() -> None:
    golden_path = (
        Path(__file__).resolve().parents[3] / "docs" / "development" / "golden" / "m3-loadout-core-small-graph.json"
    )
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    projection = _projection(_core_items())

    legal = validate_loadout_tree(_tree("optic-basic", "suppressor-body", "suppressor-mount"), projection)
    rejected_conflict = validate_loadout_tree(
        _tree("optic-precision", "suppressor-body", "suppressor-mount"), projection
    )
    rejected_required = validate_loadout_tree(_tree("optic-basic", "suppressor-body"), projection)

    assert legal.valid is True
    assert legal.diagnostics == ()
    assert _codes(rejected_conflict) == [golden["input"]["conflicts"][0]["code"]]
    assert _codes(rejected_required) == golden["rejected_trees"][1]["reason_codes"]


def test_allowed_excluded_and_missing_parent_slot_are_path_localized() -> None:
    items = (
        _item(
            "gun-root",
            slots=(
                _slot("optic", "allowed", excluded=("excluded",)),
                _slot("free"),
            ),
        ),
        _item("allowed"),
        _item("wrong"),
        _item("excluded"),
    )
    projection = _projection(items)

    wrong = build_installation_tree(
        "gun-root",
        (InstallationEdge("root", "child", "optic", "wrong"),),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )
    excluded = build_installation_tree(
        "gun-root",
        (InstallationEdge("root", "child", "optic", "excluded"),),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )
    missing_slot = build_installation_tree(
        "gun-root",
        (InstallationEdge("root", "child", "unknown-slot", "allowed"),),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )
    empty_allow_list = build_installation_tree(
        "gun-root",
        (InstallationEdge("root", "child", "free", "allowed"),),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )

    assert _codes(validate_loadout_tree(wrong, projection)) == ["parent_slot_not_allowed"]
    assert _codes(validate_loadout_tree(excluded, projection)) == ["parent_slot_excluded"]
    assert _codes(validate_loadout_tree(missing_slot, projection)) == ["parent_slot_missing"]
    assert _codes(validate_loadout_tree(empty_allow_list, projection)) == ["parent_slot_not_allowed"]


def test_required_slot_is_checked_for_root_and_installed_descendant() -> None:
    projection = _projection(_core_items())

    root_missing = validate_loadout_tree(_tree("optic-basic"), projection)
    child_missing = validate_loadout_tree(_tree("optic-basic", "suppressor-body"), projection)

    assert _codes(root_missing) == ["required_child_missing"]
    assert root_missing.diagnostics[0].slot_ids == ("muzzle",)
    assert _codes(child_missing) == ["required_child_missing"]
    assert child_missing.diagnostics[0].paths == ("gun-root/muzzle:suppressor-body@0",)
    assert child_missing.diagnostics[0].slot_ids == ("mount",)


def test_item_category_and_global_slot_conflicts_are_symmetric_and_stable() -> None:
    base = _core_items(precision_conflicts=False)
    extension = _complete_extension(
        CatalogConflictRule("optic-precision", conflicting_category_ids=("muzzle",)),
        CatalogConflictRule("optic-basic", conflicting_slot_ids=("muzzle",)),
    )
    projection = _projection(base, extension=extension)

    category = validate_loadout_tree(_tree("optic-precision", "muzzle-brake"), projection)
    slot = validate_loadout_tree(_tree("optic-basic", "muzzle-brake"), projection)

    assert _codes(category) == ["category_conflict"]
    assert category.diagnostics[0].item_ids == ("muzzle-brake", "optic-precision")
    assert _codes(slot) == ["slot_conflict"]
    assert slot.diagnostics[0].slot_ids == ("muzzle",)


def test_disabled_unknown_item_and_duplicate_final_item_fail_closed() -> None:
    projection = _projection(_core_items(), disabled=("muzzle-brake",))
    original = _tree("optic-basic", "muzzle-brake")
    disabled = validate_loadout_tree(original, projection)
    unknown_tree = replace(
        original,
        instances=(
            replace(original.instances[0], item_id="unknown"),
            *original.instances[1:],
        ),
    )
    duplicate_tree = replace(
        original,
        instances=tuple(
            replace(instance, item_id="optic-basic") if instance.item_id == "muzzle-brake" else instance
            for instance in original.instances
        ),
    )

    assert _codes(disabled) == ["item_disabled"]
    assert "catalog_item_missing" in _codes(validate_loadout_tree(unknown_tree, projection))
    assert "duplicate_final_item" in _codes(validate_loadout_tree(duplicate_tree, projection))


def test_parent_replacement_revalidates_retained_descendants() -> None:
    items = (
        _item("gun", slots=(_slot("adapter", "adapter-a", "adapter-b", required=True),)),
        _item("adapter-a", slots=(_slot("accessory", "laser", required=True),)),
        _item("adapter-b", slots=(_slot("accessory", "flashlight", required=True),)),
        _item("laser"),
        _item("flashlight"),
    )
    projection = _projection(items)
    replaced = build_installation_tree(
        "gun",
        (
            InstallationEdge("root", "adapter", "adapter", "adapter-b"),
            InstallationEdge("adapter", "accessory", "accessory", "laser"),
        ),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )

    result = validate_loadout_tree(replaced, projection)

    assert _codes(result) == ["parent_slot_not_allowed"]
    assert result.diagnostics[0].paths == (
        "gun/adapter:adapter-b@0",
        "gun/adapter:adapter-b@0/accessory:laser@0",
    )


def test_substitute_golden_rejection_codes_come_from_full_tree_validation() -> None:
    golden_path = (
        Path(__file__).resolve().parents[3] / "docs" / "development" / "golden" / "m3-head-and-substitute.json"
    )
    candidates = json.loads(golden_path.read_text(encoding="utf-8"))["substitute"]["candidates"]
    projection = _projection(
        (
            _item(
                "gun",
                slots=(
                    _slot("optic", "optic-balanced", "optic-local-best", required=True),
                    _slot("muzzle", "muzzle-brake", required=True),
                ),
            ),
            _item("optic-balanced"),
            _item("optic-local-best", conflicts=("muzzle-brake",)),
            _item("optic-wrong-mount"),
            _item("muzzle-brake"),
        )
    )

    results: dict[str, list[str]] = {}
    for candidate in candidates:
        item_id = candidate["item_id"]
        tree = build_installation_tree(
            "gun",
            (
                InstallationEdge("root", "optic", "optic", item_id),
                InstallationEdge("root", "muzzle", "muzzle", "muzzle-brake"),
            ),
            root_ref="root",
            root_attributes=ScaledAttributes(1000, ()),
        )
        results[item_id] = _codes(validate_loadout_tree(tree, projection))

    assert results == {row["item_id"]: row["reason_codes"] for row in candidates}


def test_missing_conflict_capabilities_are_visible_and_fail_closed() -> None:
    projection = LoadoutCatalogProjection.from_catalog_items("catalog-revision-1", _core_items(), disabled_item_ids=())

    result = validate_loadout_tree(_tree("optic-basic", "muzzle-brake"), projection)

    assert result.valid is False
    assert _codes(result) == ["catalog_capability_missing"]
    assert result.diagnostics[0].related_ids == ("category_conflicts", "loadout_attributes", "slot_conflicts")
    assert [(row.capability, row.complete, row.source_id) for row in result.capabilities] == [
        ("category_conflicts", False, "missing"),
        ("item_conflicts", True, "CatalogItemDTO.conflicting_item_ids"),
        ("loadout_attributes", False, "missing"),
        ("slot_conflicts", False, "missing"),
        ("slot_filters", True, "CatalogItemDTO.slots"),
    ]


def test_projection_exposes_generic_scaled_attributes_without_hardcoded_names() -> None:
    projection = _projection(
        (_item("one", attributes=(("recoil", -10_000), ("ergonomics", 45_000), ("custom-stat", 7))),)
    )

    projected = projection.items[0]
    assert projected.attributes == ScaledAttributes(
        1000,
        (("custom-stat", 7), ("ergonomics", 45_000), ("recoil", -10_000)),
    )
    capability = next(value for value in projection.capabilities if value.capability == "loadout_attributes")
    assert capability.complete is True


def test_structure_corruption_reports_stable_diagnostics_instead_of_crashing() -> None:
    projection = _projection(_core_items())
    tree = _tree("optic-basic", "muzzle-brake")
    bad_edge = replace(tree.edges[0], parent_path="missing-parent")
    corrupt = replace(tree, edges=(bad_edge, *tree.edges[1:]))

    first = validate_loadout_tree(corrupt, projection)
    second = validate_loadout_tree(corrupt, projection)

    assert first == second
    assert _codes(first) == sorted(_codes(first))
    assert "tree_edge_parent_missing" in _codes(first)
    assert "tree_orphan_instance" in _codes(first)


def test_all_structural_corruption_classes_are_reported() -> None:
    projection = _projection(_core_items())
    tree = _tree("optic-basic", "muzzle-brake")
    root, muzzle, optic = tree.instances

    duplicate_instance = replace(
        tree,
        instances=(root, muzzle, replace(optic, path=muzzle.path, instance_id=muzzle.instance_id)),
    )
    duplicate_edge = replace(tree, edges=(*tree.edges, tree.edges[0]))
    missing_child = replace(tree, edges=(replace(tree.edges[0], child_path="missing-child"), *tree.edges[1:]))
    identity_mismatch = replace(
        tree,
        edges=(replace(tree.edges[0], parent_instance_id="wrong"), *tree.edges[1:]),
    )
    metadata_mismatch = replace(
        tree,
        instances=(root, replace(muzzle, slot_id="wrong"), optic),
    )
    two_roots = replace(tree, instances=(root, replace(muzzle, parent_path=None), optic))
    wrong_root_item = replace(tree, root_item_id="different-root")
    self_cycle = replace(
        tree,
        edges=(replace(tree.edges[0], parent_path=tree.edges[0].child_path), *tree.edges[1:]),
    )
    same_slot = replace(
        tree,
        edges=(tree.edges[0], replace(tree.edges[1], slot_id=tree.edges[0].slot_id)),
    )

    assert {"tree_path_duplicate", "tree_instance_id_duplicate"}.issubset(
        _codes(validate_loadout_tree(duplicate_instance, projection))
    )
    assert {"tree_edge_duplicate", "tree_multiple_parents"}.issubset(
        _codes(validate_loadout_tree(duplicate_edge, projection))
    )
    assert "tree_edge_child_missing" in _codes(validate_loadout_tree(missing_child, projection))
    assert "tree_edge_instance_mismatch" in _codes(validate_loadout_tree(identity_mismatch, projection))
    assert "tree_edge_child_metadata_mismatch" in _codes(validate_loadout_tree(metadata_mismatch, projection))
    assert "tree_root_count_invalid" in _codes(validate_loadout_tree(two_roots, projection))
    assert "tree_root_item_mismatch" in _codes(validate_loadout_tree(wrong_root_item, projection))
    assert "tree_cycle" in _codes(validate_loadout_tree(self_cycle, projection))
    assert "slot_occupied_multiple" in _codes(validate_loadout_tree(same_slot, projection))


def test_projection_and_validation_results_are_deeply_frozen() -> None:
    projection = _projection(_core_items())
    result = validate_loadout_tree(_tree("optic-basic", "muzzle-brake"), projection)

    with pytest.raises(FrozenInstanceError):
        projection.revision_id = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        projection.items[0].item_id = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.valid = False  # type: ignore[misc]


@pytest.mark.parametrize(
    ("items", "disabled", "extension", "code"),
    (
        ((_item("same"), _item("same")), (), _complete_extension(), "catalog_item_duplicate"),
        ((_item("one", slots=(_slot("x"), _slot("x"))),), (), _complete_extension(), "slot_duplicate"),
        ((_item("one", conflicts=("missing",)),), (), _complete_extension(), "catalog_reference_orphan"),
        ((_item("one"),), ("missing",), _complete_extension(), "disabled_item_orphan"),
        (
            (_item("one"),),
            (),
            _complete_extension(CatalogConflictRule("missing", conflicting_slot_ids=("slot",))),
            "conflict_rule_item_orphan",
        ),
    ),
)
def test_projection_rejects_ambiguous_or_orphan_facts(
    items: tuple[CatalogItemDTO, ...],
    disabled: tuple[str, ...],
    extension: CatalogConflictExtension,
    code: str,
) -> None:
    with pytest.raises(ProjectionValidationError) as caught:
        _projection(items, disabled=disabled, extension=extension)
    assert caught.value.code == code


@pytest.mark.parametrize(
    ("action", "code"),
    (
        (
            lambda: LoadoutCatalogProjection.from_catalog_items(
                " bad", (), disabled_item_ids=(), conflict_extension=_complete_extension()
            ),
            "stable_id_invalid",
        ),
        (
            lambda: _projection((_item("one", categories=("same", "same")),)),
            "stable_id_duplicate",
        ),
        (
            lambda: CatalogConflictExtension("source", (), category_conflicts_complete=cast(bool, 1)),
            "conflict_completeness_invalid",
        ),
        (
            lambda: CatalogConflictExtension("source", cast(tuple[CatalogConflictRule, ...], [])),
            "conflict_rules_invalid",
        ),
        (
            lambda: LoadoutCatalogProjection.from_catalog_items(
                "revision",
                cast(tuple[CatalogItemDTO, ...], []),
                disabled_item_ids=(),
            ),
            "catalog_items_invalid",
        ),
        (
            lambda: _projection(
                (_item("one"),),
                extension=_complete_extension(CatalogConflictRule("one"), CatalogConflictRule("one")),
            ),
            "conflict_rule_duplicate",
        ),
        (
            lambda: _projection(
                (
                    _item(
                        "one",
                        slots=(CatalogSlotDTO("slot", cast(bool, 1), (), ()),),
                    ),
                )
            ),
            "slot_required_invalid",
        ),
        (
            lambda: _projection((_item("one", slots=(_slot("slot", "missing"),)),)),
            "catalog_reference_orphan",
        ),
        (
            lambda: LoadoutCatalogProjection.from_catalog_items(
                "revision",
                (_item("one"),),
                disabled_item_ids=(),
                attribute_scale=cast(int, True),
                loadout_attributes_complete=True,
            ),
            "attribute_scale_invalid",
        ),
        (
            lambda: LoadoutCatalogProjection.from_catalog_items(
                "revision",
                (_item("one"),),
                disabled_item_ids=(),
                loadout_attributes_complete=cast(bool, 1),
            ),
            "attribute_completeness_invalid",
        ),
        (
            lambda: _projection((_item("one", attributes=(("x", 1), ("x", 2))),)),
            "duplicate_attribute",
        ),
    ),
)
def test_projection_type_and_completeness_boundaries_fail_closed(action: Callable[[], object], code: str) -> None:
    with pytest.raises(ProjectionValidationError) as caught:
        action()
    assert caught.value.code == code
