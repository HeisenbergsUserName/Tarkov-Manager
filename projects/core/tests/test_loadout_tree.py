from __future__ import annotations

from collections.abc import Callable
from dataclasses import FrozenInstanceError
from typing import cast

import pytest

from tarkov_optimizer_cli.loadout_tree import (
    MAX_SCALED_INTEGER,
    InstallationEdge,
    InstallationTree,
    ScaledAttributes,
    TreeValidationError,
    aggregate_scaled_attributes,
    build_installation_tree,
)


def _attrs(**values: int) -> ScaledAttributes:
    return ScaledAttributes(1000, tuple(values.items()))


def _small_tree(
    *,
    reversed_input: bool = False,
    child_refs: tuple[str, str] = ("stock-ref", "scope-ref"),
) -> InstallationTree:
    stock_ref, scope_ref = child_refs
    edges = (
        InstallationEdge("root", stock_ref, "stock", "stock-item", 0, _attrs(ergonomics=-2, recoil=-10)),
        InstallationEdge(stock_ref, scope_ref, "optic", "scope-item", 0, _attrs(ergonomics=-1, zoom=4)),
    )
    return build_installation_tree(
        "gun-item",
        tuple(reversed(edges)) if reversed_input else edges,
        root_ref="root",
        root_attributes=_attrs(ergonomics=50, recoil=100),
    )


def test_tree_builds_stable_paths_instances_edges_and_scaled_totals() -> None:
    tree = _small_tree()

    assert [instance.path for instance in tree.instances] == [
        "gun-item",
        "gun-item/stock:stock-item@0",
        "gun-item/stock:stock-item@0/optic:scope-item@0",
    ]
    assert [(edge.parent_path, edge.slot_id, edge.child_path) for edge in tree.edges] == [
        ("gun-item", "stock", "gun-item/stock:stock-item@0"),
        (
            "gun-item/stock:stock-item@0",
            "optic",
            "gun-item/stock:stock-item@0/optic:scope-item@0",
        ),
    ]
    assert tree.attributes == ScaledAttributes(
        1000,
        (("ergonomics", 47), ("recoil", 90), ("zoom", 4)),
    )
    assert len(tree.solution_id) == 64
    assert all(len(instance.instance_id) == 64 for instance in tree.instances)


def test_input_order_refs_and_properties_do_not_change_solution_identity() -> None:
    original = _small_tree()
    reordered = _small_tree(reversed_input=True, child_refs=("localized-stock", "本地化瞄具"))
    different_properties = build_installation_tree(
        "gun-item",
        (
            InstallationEdge("root", "a", "stock", "stock-item", attributes=_attrs(ergonomics=999)),
            InstallationEdge("a", "b", "optic", "scope-item", attributes=_attrs(recoil=999)),
        ),
        root_ref="root",
        root_attributes=_attrs(zoom=999),
    )

    assert original.solution_id == reordered.solution_id == different_properties.solution_id
    assert [instance.instance_id for instance in original.instances] == [
        instance.instance_id for instance in reordered.instances
    ]
    assert original.attributes != different_properties.attributes


@pytest.mark.parametrize(
    ("slot_id", "occurrence"),
    (("stock-alt", 0), ("stock", 1)),
)
def test_path_or_occurrence_change_changes_instance_and_solution_identity(slot_id: str, occurrence: int) -> None:
    original = _small_tree()
    changed = build_installation_tree(
        "gun-item",
        (
            InstallationEdge("root", "stock", slot_id, "stock-item", occurrence, _attrs()),
            InstallationEdge("stock", "scope", "optic", "scope-item", 0, _attrs()),
        ),
        root_ref="root",
        root_attributes=_attrs(),
    )

    original_stock = next(instance for instance in original.instances if instance.item_id == "stock-item")
    changed_stock = next(instance for instance in changed.instances if instance.item_id == "stock-item")
    assert original_stock.instance_id != changed_stock.instance_id
    assert original.solution_id != changed.solution_id


@pytest.mark.parametrize(
    ("edges", "code"),
    (
        (
            (
                InstallationEdge("root", "a", "slot", "item-a", attributes=_attrs()),
                InstallationEdge("root", "a", "slot", "item-a", attributes=_attrs()),
            ),
            "duplicate_edge",
        ),
        ((InstallationEdge("missing", "a", "slot", "item-a", attributes=_attrs()),), "orphan_parent_path"),
        (
            (
                InstallationEdge("b", "a", "slot-a", "item-a", attributes=_attrs()),
                InstallationEdge("a", "b", "slot-b", "item-b", attributes=_attrs()),
            ),
            "installation_cycle",
        ),
        (
            (
                InstallationEdge("root", "a", "slot-a", "same-item", attributes=_attrs()),
                InstallationEdge("root", "b", "slot-b", "same-item", attributes=_attrs()),
            ),
            "duplicate_final_item",
        ),
        (
            (
                InstallationEdge("root", "a", "slot-a", "item-a", attributes=_attrs()),
                InstallationEdge("root", "a", "slot-b", "item-b", attributes=_attrs()),
            ),
            "duplicate_child_ref",
        ),
    ),
)
def test_invalid_graphs_fail_closed(edges: tuple[InstallationEdge, ...], code: str) -> None:
    with pytest.raises(TreeValidationError) as caught:
        build_installation_tree("gun", edges, root_ref="root", root_attributes=_attrs())
    assert caught.value.code == code


@pytest.mark.parametrize(
    ("factory", "code"),
    (
        (lambda: InstallationEdge(" root", "a", "slot", "item", attributes=_attrs()), "stable_id_invalid"),
        (lambda: InstallationEdge("root", "a", "", "item", attributes=_attrs()), "stable_id_invalid"),
        (lambda: InstallationEdge("root", "a", "slot", "item", True, _attrs()), "occurrence_invalid"),
        (lambda: ScaledAttributes(1000, (("ergonomics", True),)), "scaled_integer_invalid"),
        (lambda: ScaledAttributes(0, ()), "attribute_scale_invalid"),
    ),
)
def test_invalid_ids_occurrence_and_scaled_values_are_rejected(factory: Callable[[], object], code: str) -> None:
    with pytest.raises(TreeValidationError) as caught:
        factory()
    assert caught.value.code == code


def test_attribute_scale_mismatch_and_sum_overflow_are_explicit() -> None:
    with pytest.raises(TreeValidationError) as scale_error:
        build_installation_tree(
            "gun",
            (InstallationEdge("root", "a", "slot", "item", attributes=ScaledAttributes(10, ())),),
            root_ref="root",
            root_attributes=_attrs(),
        )
    assert scale_error.value.code == "attribute_scale_mismatch"

    with pytest.raises(TreeValidationError) as overflow:
        build_installation_tree(
            "gun",
            (InstallationEdge("root", "a", "slot", "item", attributes=_attrs(power=1)),),
            root_ref="root",
            root_attributes=_attrs(power=MAX_SCALED_INTEGER),
        )
    assert overflow.value.code == "attribute_sum_overflow"

    with pytest.raises(TreeValidationError) as negative_overflow:
        build_installation_tree(
            "gun",
            (InstallationEdge("root", "a", "slot", "item", attributes=_attrs(power=-1)),),
            root_ref="root",
            root_attributes=_attrs(power=-MAX_SCALED_INTEGER),
        )
    assert negative_overflow.value.code == "attribute_sum_overflow"


def test_ambiguous_display_separators_are_escaped_in_paths() -> None:
    tree = build_installation_tree(
        "gun/root",
        (InstallationEdge("root", "a", "side:slot", "item@one", attributes=_attrs()),),
        root_ref="root",
        root_attributes=_attrs(),
    )

    assert tree.instances[0].path == "gun%2Froot"
    assert tree.instances[1].path == "gun%2Froot/side%3Aslot:item%40one@0"


def test_duplicate_structural_path_is_rejected_before_repeated_item_check() -> None:
    with pytest.raises(TreeValidationError) as caught:
        build_installation_tree(
            "gun",
            (
                InstallationEdge("root", "a", "slot", "same-item", attributes=_attrs()),
                InstallationEdge("root", "b", "slot", "same-item", attributes=_attrs()),
            ),
            root_ref="root",
            root_attributes=_attrs(),
        )
    assert caught.value.code == "duplicate_instance_path"


@pytest.mark.parametrize(
    ("action", "code"),
    (
        (lambda: ScaledAttributes(1000, (("power", 1), ("power", 2))), "duplicate_attribute"),
        (lambda: ScaledAttributes(1000, (("power", MAX_SCALED_INTEGER + 1),)), "scaled_integer_invalid"),
        (lambda: aggregate_scaled_attributes(()), "attributes_missing"),
        (
            lambda: InstallationEdge("root", "a", "slot", "item", attributes=cast(ScaledAttributes, object())),
            "attributes_invalid",
        ),
        (
            lambda: build_installation_tree(
                "gun",
                cast(tuple[InstallationEdge, ...], []),
                root_ref="root",
                root_attributes=_attrs(),
            ),
            "edges_invalid",
        ),
        (
            lambda: build_installation_tree(
                "gun",
                (),
                root_ref="root",
                root_attributes=cast(ScaledAttributes, object()),
            ),
            "attributes_invalid",
        ),
    ),
)
def test_remaining_fail_closed_domain_boundaries(action: Callable[[], object], code: str) -> None:
    with pytest.raises(TreeValidationError) as caught:
        action()
    assert caught.value.code == code


def test_detached_acyclic_component_is_an_orphan() -> None:
    with pytest.raises(TreeValidationError) as caught:
        build_installation_tree(
            "gun",
            (
                InstallationEdge("root", "a", "slot-a", "item-a", attributes=_attrs()),
                InstallationEdge("missing-parent", "b", "slot-b", "item-b", attributes=_attrs()),
            ),
            root_ref="root",
            root_attributes=_attrs(),
        )
    assert caught.value.code == "orphan_parent_path"


def test_tree_dtos_are_deeply_frozen() -> None:
    tree = _small_tree()

    with pytest.raises(FrozenInstanceError):
        tree.solution_id = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        tree.instances[0].path = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        tree.edges[0].slot_id = "changed"  # type: ignore[misc]
