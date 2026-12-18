from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

import tarkov_optimizer_cli.loadout_substitute as substitute_module
from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO, CatalogTextDTO
from tarkov_optimizer_cli.loadout_substitute import SubstituteRequestError, evaluate_substitutes
from tarkov_optimizer_cli.loadout_tree import (
    InstallationEdge,
    InstallationTree,
    ScaledAttributes,
    build_installation_tree,
)
from tarkov_optimizer_cli.loadout_validation import (
    CatalogConflictExtension,
    LoadoutCatalogProjection,
    LoadoutValidationResult,
    validate_loadout_tree,
)


def _item(
    item_id: str,
    *,
    categories: tuple[str, ...] = (),
    slots: tuple[CatalogSlotDTO, ...] = (),
    conflicts: tuple[str, ...] = (),
) -> CatalogItemDTO:
    return CatalogItemDTO(
        item_id,
        1,
        1,
        1,
        (CatalogTextDTO("en", item_id),),
        item_types=("gun",) if item_id in {"gun", "root"} else (),
        category_ids=categories,
        slots=slots,
        conflicting_item_ids=conflicts,
    )


def _slot(slot_id: str, *allowed: str, required: bool = False) -> CatalogSlotDTO:
    return CatalogSlotDTO(slot_id, required, allowed)


def _projection(items: tuple[CatalogItemDTO, ...]) -> LoadoutCatalogProjection:
    return LoadoutCatalogProjection.from_catalog_items(
        "catalog-r1",
        items,
        disabled_item_ids=(),
        conflict_extension=CatalogConflictExtension(
            "signed-conflicts-v1",
            category_conflicts_complete=True,
            slot_conflicts_complete=True,
        ),
        loadout_attributes_complete=True,
        attribute_source_id="signed-attributes-v1",
    )


def _source_tree() -> InstallationTree:
    return build_installation_tree(
        "root",
        (
            InstallationEdge("root-ref", "optic-ref", "optic", "optic-current"),
            InstallationEdge("root-ref", "muzzle-ref", "muzzle", "muzzle-brake"),
        ),
        root_ref="root-ref",
        root_attributes=ScaledAttributes(1000, (("ergonomics", 50),)),
    )


def _golden_projection() -> LoadoutCatalogProjection:
    return _projection(
        (
            _item(
                "root",
                slots=(
                    _slot(
                        "optic",
                        "optic-current",
                        "optic-balanced",
                        "optic-local-best",
                        required=True,
                    ),
                    _slot("muzzle", "muzzle-brake", required=True),
                ),
            ),
            _item("optic-current", categories=("optic",)),
            _item("optic-balanced", categories=("optic",)),
            _item("optic-local-best", categories=("optic",), conflicts=("muzzle-brake",)),
            _item("optic-wrong-mount", categories=("optic",)),
            _item("muzzle-brake", categories=("muzzle",)),
        )
    )


def _target_path(tree: InstallationTree, item_id: str = "optic-current") -> str:
    return next(instance.path for instance in tree.instances if instance.item_id == item_id)


def test_substitute_golden_is_stably_enumerated_and_full_tree_validated() -> None:
    golden_path = (
        Path(__file__).resolve().parents[3] / "docs" / "development" / "golden" / "m3-head-and-substitute.json"
    )
    expected = json.loads(golden_path.read_text(encoding="utf-8"))["substitute"]
    tree = _source_tree()

    result = evaluate_substitutes(tree, _golden_projection(), _target_path(tree))

    assert [row.candidate_item_id for row in result.candidates] == expected["expected_stable_order"]
    assert [row.structural_compatible for row in result.candidates] == [
        row["accepted"] for row in expected["candidates"]
    ]
    assert [[reason.code for reason in row.diagnostics] for row in result.candidates] == [
        row["reason_codes"] for row in expected["candidates"]
    ]
    assert all(row.selectable is False for row in result.candidates)
    assert all(row.requires_attribute_revalidation is True for row in result.candidates)
    assert all(row.attribute_status == "source_aggregate_not_recomputed" for row in result.candidates)


def test_structurally_compatible_candidate_has_a_real_rebuilt_tree_but_is_not_selectable() -> None:
    tree = _source_tree()
    result = evaluate_substitutes(
        tree,
        _golden_projection(),
        _target_path(tree),
        candidate_item_ids=("optic-balanced",),
    ).candidates[0]

    assert result.structural_compatible is True
    assert result.selectable is False
    assert result.simulated_tree is not None
    assert result.simulated_tree.solution_id != tree.solution_id
    assert "optic-balanced" in {instance.item_id for instance in result.simulated_tree.instances}
    assert "optic-current" not in {instance.item_id for instance in result.simulated_tree.instances}
    assert result.simulated_tree.attributes == tree.attributes
    assert result.replacement_path == "root/optic:optic-balanced@0"


def test_descendants_are_retained_repathed_and_rejected_against_the_new_parent() -> None:
    projection = _projection(
        (
            _item("gun", slots=(_slot("adapter", "adapter-a", "adapter-b", required=True),)),
            _item(
                "adapter-a",
                categories=("adapter",),
                slots=(_slot("accessory", "laser", required=True),),
            ),
            _item(
                "adapter-b",
                categories=("adapter",),
                slots=(_slot("accessory", "flashlight", required=True),),
            ),
            _item("laser"),
            _item("flashlight"),
        )
    )
    tree = build_installation_tree(
        "gun",
        (
            InstallationEdge("root", "adapter", "adapter", "adapter-a"),
            InstallationEdge("adapter", "laser", "accessory", "laser"),
        ),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )
    target = _target_path(tree, "adapter-a")

    candidate = evaluate_substitutes(
        tree,
        projection,
        target,
        candidate_item_ids=("adapter-b",),
    ).candidates[0]

    assert candidate.structural_compatible is False
    assert [row.code for row in candidate.diagnostics] == ["parent_slot_not_allowed"]
    assert candidate.simulated_tree is not None
    assert candidate.path_changes == (
        ("gun/adapter:adapter-a@0", "gun/adapter:adapter-b@0"),
        (
            "gun/adapter:adapter-a@0/accessory:laser@0",
            "gun/adapter:adapter-b@0/accessory:laser@0",
        ),
    )


def test_explicit_candidate_order_is_canonical_and_unknown_candidate_is_structured() -> None:
    tree = _source_tree()
    result = evaluate_substitutes(
        tree,
        _golden_projection(),
        _target_path(tree),
        candidate_item_ids=("unknown-optic", "optic-balanced"),
    )

    assert [row.candidate_item_id for row in result.candidates] == [
        "optic-balanced",
        "unknown-optic",
    ]
    unknown = result.candidates[1]
    assert unknown.structural_compatible is False
    assert [row.code for row in unknown.diagnostics] == [
        "catalog_item_missing",
        "parent_slot_not_allowed",
    ]


def test_duplicate_final_item_from_substitution_is_a_stable_rebuild_rejection() -> None:
    tree = _source_tree()
    candidate = evaluate_substitutes(
        tree,
        _golden_projection(),
        _target_path(tree),
        candidate_item_ids=("muzzle-brake",),
    ).candidates[0]

    assert candidate.simulated_tree is None
    assert candidate.structural_compatible is False
    assert [row.code for row in candidate.diagnostics] == ["duplicate_final_item"]


def test_full_validator_is_invoked_for_every_successfully_rebuilt_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = _source_tree()
    calls: list[str] = []
    real_validate = validate_loadout_tree

    def recording_validate(
        candidate_tree: InstallationTree, projection: LoadoutCatalogProjection
    ) -> LoadoutValidationResult:
        calls.append(candidate_tree.solution_id)
        return real_validate(candidate_tree, projection)

    monkeypatch.setattr(substitute_module, "validate_loadout_tree", recording_validate)
    result = evaluate_substitutes(
        tree,
        _golden_projection(),
        _target_path(tree),
        candidate_item_ids=("optic-wrong-mount", "optic-balanced"),
    )

    assert len(calls) == 2
    assert calls == [row.simulated_tree.solution_id for row in result.candidates if row.simulated_tree]


def test_categoryless_target_falls_back_to_parent_allowed_items() -> None:
    projection = _projection(
        (
            _item("root", slots=(_slot("part", "current", "replacement", required=True),)),
            _item("current"),
            _item("replacement"),
        )
    )
    tree = build_installation_tree(
        "root",
        (InstallationEdge("root", "part", "part", "current"),),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )

    result = evaluate_substitutes(tree, projection, _target_path(tree, "current"))

    assert [row.candidate_item_id for row in result.candidates] == ["replacement"]


def test_missing_target_catalog_fact_and_empty_fallback_fail_closed() -> None:
    tree = _source_tree()
    target = _target_path(tree)
    target_missing = _projection(
        (
            _item("root", slots=(_slot("optic"), _slot("muzzle", "muzzle-brake"))),
            _item("muzzle-brake"),
        )
    )
    with pytest.raises(SubstituteRequestError) as missing:
        evaluate_substitutes(tree, target_missing, target)
    assert missing.value.code == "target_catalog_item_missing"

    no_candidates = _projection(
        (
            _item("root", slots=(_slot("part", "current"),)),
            _item("current"),
        )
    )
    categoryless_tree = build_installation_tree(
        "root",
        (InstallationEdge("root", "part", "part", "current"),),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )
    with pytest.raises(SubstituteRequestError) as empty:
        evaluate_substitutes(categoryless_tree, no_candidates, _target_path(categoryless_tree, "current"))
    assert empty.value.code == "candidate_items_empty"


def test_corrupt_source_root_is_rejected_before_candidate_application() -> None:
    tree = _source_tree()
    corrupt = InstallationTree(
        tree.root_item_id,
        tuple(instance for instance in tree.instances if instance.parent_path is not None),
        tree.edges,
        tree.attributes,
        tree.solution_id,
    )

    with pytest.raises(SubstituteRequestError) as caught:
        evaluate_substitutes(
            corrupt,
            _golden_projection(),
            _target_path(corrupt),
            candidate_item_ids=("optic-balanced",),
        )
    assert caught.value.code == "source_tree_root_invalid"


@pytest.mark.parametrize(
    ("target", "candidates", "code"),
    (
        ("missing", None, "target_path_missing"),
        ("root", None, "target_root_not_replaceable"),
        (None, (), "candidate_items_empty"),
        (None, ("same", "same"), "candidate_item_duplicate"),
        (None, (" bad",), "candidate_item_id_invalid"),
    ),
)
def test_invalid_requests_fail_closed(
    target: str | None,
    candidates: tuple[str, ...] | None,
    code: str,
) -> None:
    tree = _source_tree()
    target_path = target if target is not None else _target_path(tree)
    with pytest.raises(SubstituteRequestError) as caught:
        evaluate_substitutes(
            tree,
            _golden_projection(),
            target_path,
            candidate_item_ids=candidates,
        )
    assert caught.value.code == code


def test_results_are_deeply_frozen() -> None:
    tree = _source_tree()
    result = evaluate_substitutes(
        tree,
        _golden_projection(),
        _target_path(tree),
        candidate_item_ids=("optic-balanced",),
    )

    with pytest.raises(FrozenInstanceError):
        result.target_path = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.candidates[0].selectable = True  # type: ignore[misc]
