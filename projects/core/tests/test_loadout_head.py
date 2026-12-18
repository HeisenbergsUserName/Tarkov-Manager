from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

import tarkov_optimizer_cli.loadout_head as loadout_head
from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO, CatalogTextDTO
from tarkov_optimizer_cli.loadout_head import HeadTaxonomy, evaluate_head_loadout

TAXONOMY = HeadTaxonomy(
    helmet_categories=frozenset({"helmet"}),
    attachment_categories=frozenset({"helmet_attachment"}),
    headset_categories=frozenset({"headset"}),
    face_cover_categories=frozenset({"face_cover"}),
    night_vision_categories=frozenset({"night_vision"}),
    thermal_categories=frozenset({"thermal"}),
    eye_coverage_categories=frozenset({"covers_eyes"}),
    headset_blocking_categories=frozenset({"blocks_headset"}),
)


def _item(
    item_id: str,
    *categories: str,
    slots: tuple[CatalogSlotDTO, ...] = (),
    conflicts: tuple[str, ...] = (),
) -> CatalogItemDTO:
    return CatalogItemDTO(
        item_id,
        1,
        1,
        1,
        (CatalogTextDTO("en", item_id),),
        category_ids=categories,
        slots=slots,
        conflicting_item_ids=conflicts,
    )


def _slot(slot_id: str, *allowed: str, excluded: tuple[str, ...] = ()) -> CatalogSlotDTO:
    return CatalogSlotDTO(slot_id, False, allowed, excluded)


def _valid_catalog() -> tuple[CatalogItemDTO, ...]:
    return (
        _item("helmet", "helmet", slots=(_slot("front", "face-shield"), _slot("mount", "nvg-mount"))),
        _item("face-shield", "face_cover", "covers_eyes"),
        _item("nvg-mount", "helmet_attachment", slots=(_slot("optic", "nvg", "thermal"),)),
        _item("nvg", "night_vision"),
        _item("thermal", "thermal"),
        _item("headset", "headset"),
        _item("mask", "face_cover", "covers_eyes"),
    )


def test_recursive_allowed_items_returns_complete_attachment_chain() -> None:
    result = evaluate_head_loadout(
        _valid_catalog(),
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("nvg", "headset"),
    )

    assert result.compatible is True
    assert result.rejections == ()
    assert [(edge.parent_item_id, edge.slot_id, edge.item_id, edge.depth) for edge in result.attachment_chain] == [
        ("helmet", "mount", "nvg-mount", 1),
        ("nvg-mount", "optic", "nvg", 2),
    ]
    assert result.resolved_item_ids == ("headset", "helmet", "nvg", "nvg-mount")


def test_second_simple_attachment_path_is_used_when_first_path_conflicts() -> None:
    items = (
        _item("helmet", "helmet", slots=(_slot("a-first", "bad-mount"), _slot("z-second", "good-mount"))),
        _item("bad-mount", "helmet_attachment", slots=(_slot("optic", "nvg"),), conflicts=("headset",)),
        _item("good-mount", "helmet_attachment", slots=(_slot("optic", "nvg"),)),
        _item("nvg", "night_vision"),
        _item("headset", "headset"),
    )

    result = evaluate_head_loadout(
        items,
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("nvg", "headset"),
    )

    assert result.compatible is True
    assert result.rejections == ()
    assert [(edge.parent_item_id, edge.slot_id, edge.item_id) for edge in result.attachment_chain] == [
        ("helmet", "z-second", "good-mount"),
        ("good-mount", "optic", "nvg"),
    ]
    assert result.resolved_item_ids == ("good-mount", "headset", "helmet", "nvg")


def test_all_attachment_paths_report_each_stable_path_rejection() -> None:
    items = (
        _item("helmet", "helmet", slots=(_slot("a-first", "conflicting"), _slot("z-second", "blocking"))),
        _item("conflicting", "helmet_attachment", slots=(_slot("optic", "nvg"),), conflicts=("headset",)),
        _item("blocking", "helmet_attachment", "blocks_headset", slots=(_slot("optic", "nvg"),)),
        _item("nvg", "night_vision"),
        _item("headset", "headset"),
    )

    first = evaluate_head_loadout(
        items,
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("nvg", "headset"),
    )
    second = evaluate_head_loadout(
        tuple(reversed(items)),
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("headset", "nvg"),
    )

    assert first == second
    assert first.compatible is False
    assert [(reason.code, reason.item_ids) for reason in first.rejections] == [
        ("headset_blocked", ("blocking", "headset")),
        ("item_conflict", ("conflicting", "headset")),
    ]


def test_attachment_path_search_limit_is_explicit_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loadout_head, "_MAX_ENUMERATED_ATTACHMENT_PATHS", 3)
    items = (
        _item("helmet", "helmet", slots=(_slot("a-first", "bad-mount"), _slot("z-second", "good-mount"))),
        _item("bad-mount", "helmet_attachment", slots=(_slot("optic", "nvg"),), conflicts=("headset",)),
        _item("good-mount", "helmet_attachment", slots=(_slot("optic", "nvg"),)),
        _item("nvg", "night_vision"),
        _item("headset", "headset"),
    )

    result = evaluate_head_loadout(
        items,
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("nvg", "headset"),
    )

    assert result.compatible is False
    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("attachment_path_search_truncated", ("helmet",)),
        ("item_conflict", ("bad-mount", "headset")),
    ]


def test_attachment_path_combination_limit_is_explicit_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loadout_head, "_MAX_ATTACHMENT_PATH_COMBINATIONS", 1)
    items = (
        _item("helmet", "helmet", slots=(_slot("a-first", "bad-mount"), _slot("z-second", "good-mount"))),
        _item("bad-mount", "helmet_attachment", slots=(_slot("optic", "nvg"),), conflicts=("headset",)),
        _item("good-mount", "helmet_attachment", slots=(_slot("optic", "nvg"),)),
        _item("nvg", "night_vision"),
        _item("headset", "headset"),
    )

    result = evaluate_head_loadout(
        items,
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("nvg", "headset"),
    )

    assert result.compatible is False
    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("attachment_path_combinations_truncated", ("helmet",)),
        ("item_conflict", ("bad-mount", "headset")),
    ]


def test_required_path_hidden_by_search_limit_reports_uncertainty_not_false_absence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(loadout_head, "_MAX_ENUMERATED_ATTACHMENT_PATHS", 1)
    items = (
        _item("helmet", "helmet", slots=(_slot("mount", "mount"),)),
        _item("mount", "helmet_attachment", slots=(_slot("optic", "nvg"),)),
        _item("nvg", "night_vision"),
    )

    result = evaluate_head_loadout(items, TAXONOMY, helmet_id="helmet", selected_item_ids=("nvg",))

    assert result.compatible is False
    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("attachment_path_search_truncated", ("helmet",))
    ]


def test_input_order_does_not_change_chain_or_rejection_order() -> None:
    first = evaluate_head_loadout(
        _valid_catalog(),
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("headset", "mask", "face-shield"),
    )
    second = evaluate_head_loadout(
        tuple(reversed(_valid_catalog())),
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("face-shield", "mask", "headset"),
    )

    assert first == second
    assert first.compatible is False
    assert [reason.code for reason in first.rejections] == ["eye_coverage_conflict"]
    assert first.rejections[0].item_ids == ("face-shield", "mask")


def test_explicit_conflict_is_symmetric_and_stable() -> None:
    items = (
        _item("helmet", "helmet", slots=(_slot("front", "face-shield"),)),
        _item("face-shield", "face_cover", conflicts=("mask",)),
        _item("mask", "face_cover"),
    )

    result = evaluate_head_loadout(items, TAXONOMY, helmet_id="helmet", selected_item_ids=("mask", "face-shield"))

    assert result.compatible is False
    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("item_conflict", ("face-shield", "mask"))
    ]


def test_headset_blocking_fact_rejects_headset() -> None:
    items = (
        _item("helmet", "helmet", "blocks_headset"),
        _item("headset", "headset"),
    )

    result = evaluate_head_loadout(items, TAXONOMY, helmet_id="helmet", selected_item_ids=("headset",))

    assert result.compatible is False
    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("headset_blocked", ("headset", "helmet"))
    ]


@pytest.mark.parametrize("device", ("nvg", "thermal"))
def test_night_vision_and_thermal_require_a_recursive_mount_path(device: str) -> None:
    items = (
        _item("helmet", "helmet", slots=(_slot("mount", "mount"),)),
        _item("mount", "helmet_attachment", slots=(_slot("optic", "nvg"),)),
        _item("nvg", "night_vision"),
        _item("thermal", "thermal"),
    )

    result = evaluate_head_loadout(items, TAXONOMY, helmet_id="helmet", selected_item_ids=(device,))

    if device == "nvg":
        assert result.compatible is True
    else:
        assert result.compatible is False
        assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
            ("attachment_not_allowed", ("thermal",))
        ]


def test_two_vision_devices_are_rejected_even_when_both_are_mountable() -> None:
    result = evaluate_head_loadout(
        _valid_catalog(),
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("thermal", "nvg"),
    )

    assert result.compatible is False
    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("multiple_vision_devices", ("nvg", "thermal")),
        ("slot_occupied", ("nvg-mount", "nvg", "thermal")),
    ]


def test_cycle_and_orphan_in_reachable_allowed_graph_fail_closed() -> None:
    cycle = (
        _item("helmet", "helmet", slots=(_slot("mount", "a"),)),
        _item("a", "helmet_attachment", slots=(_slot("next", "b"),)),
        _item("b", "helmet_attachment", slots=(_slot("back", "a"),)),
    )
    orphan = (_item("helmet", "helmet", slots=(_slot("mount", "missing"),)),)

    cycle_result = evaluate_head_loadout(cycle, TAXONOMY, helmet_id="helmet", selected_item_ids=("a",))
    orphan_result = evaluate_head_loadout(orphan, TAXONOMY, helmet_id="helmet", selected_item_ids=())

    assert [(reason.code, reason.item_ids) for reason in cycle_result.rejections] == [
        ("allowed_items_cycle", ("a", "b", "a"))
    ]
    assert [(reason.code, reason.item_ids) for reason in orphan_result.rejections] == [
        ("allowed_item_orphan", ("helmet", "missing"))
    ]


def test_missing_items_invalid_helmet_duplicate_selection_and_orphan_conflict_are_structured() -> None:
    missing = evaluate_head_loadout(_valid_catalog(), TAXONOMY, helmet_id="helmet", selected_item_ids=("not-found",))
    wrong_root = evaluate_head_loadout(_valid_catalog(), TAXONOMY, helmet_id="headset", selected_item_ids=())
    duplicate = evaluate_head_loadout(
        _valid_catalog(), TAXONOMY, helmet_id="helmet", selected_item_ids=("headset", "headset")
    )
    orphan_conflict = evaluate_head_loadout(
        (_item("helmet", "helmet", conflicts=("not-found",)),),
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=(),
    )

    assert [reason.code for reason in missing.rejections] == ["item_missing"]
    assert [reason.code for reason in wrong_root.rejections] == ["helmet_required"]
    assert [reason.code for reason in duplicate.rejections] == ["duplicate_selection"]
    assert [reason.code for reason in orphan_conflict.rejections] == ["conflict_item_orphan"]


def test_slot_exclusion_and_unsupported_head_item_are_rejected() -> None:
    items = (
        _item("helmet", "helmet", slots=(_slot("mount", "mount", excluded=("mount",)),)),
        _item("mount", "helmet_attachment"),
        _item("misc", "unrelated"),
    )

    result = evaluate_head_loadout(
        items,
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("mount", "misc"),
    )

    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("attachment_not_allowed", ("mount",)),
        ("slot_filter_overlap", ("helmet", "mount")),
        ("unsupported_head_item", ("misc",)),
    ]


def test_results_and_nested_values_are_frozen() -> None:
    result = evaluate_head_loadout(_valid_catalog(), TAXONOMY, helmet_id="helmet", selected_item_ids=("nvg",))

    with pytest.raises(FrozenInstanceError):
        result.compatible = False  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.attachment_chain[0].depth = 99  # type: ignore[misc]


def test_multiple_headsets_and_second_helmet_have_stable_rejections() -> None:
    items = (
        _item("helmet", "helmet"),
        _item("helmet-2", "helmet"),
        _item("headset-a", "headset"),
        _item("headset-b", "headset"),
    )

    result = evaluate_head_loadout(
        items,
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("headset-b", "helmet-2", "headset-a"),
    )

    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("multiple_headsets", ("headset-a", "headset-b")),
        ("multiple_helmets", ("helmet", "helmet-2")),
    ]


def test_missing_root_duplicate_catalog_and_excluded_orphan_fail_closed() -> None:
    duplicate = _item("helmet", "helmet", slots=(_slot("slot", excluded=("missing",)),))
    result = evaluate_head_loadout(
        (duplicate, duplicate),
        TAXONOMY,
        helmet_id="missing-root",
        selected_item_ids=(),
    )

    assert [(reason.code, reason.item_ids) for reason in result.rejections] == [
        ("catalog_item_duplicate", ("helmet",)),
        ("excluded_item_orphan", ("helmet", "missing")),
        ("item_missing", ("missing-root",)),
    ]


def test_invalid_taxonomy_and_request_ids_are_rejected_before_graph_work() -> None:
    with pytest.raises(ValueError, match="helmet_categories"):
        HeadTaxonomy(
            helmet_categories=frozenset({" bad"}),
            attachment_categories=frozenset(),
            headset_categories=frozenset(),
            face_cover_categories=frozenset(),
            night_vision_categories=frozenset(),
            thermal_categories=frozenset(),
            eye_coverage_categories=frozenset(),
            headset_blocking_categories=frozenset(),
        )
    with pytest.raises(ValueError, match="selected_item_id"):
        evaluate_head_loadout(_valid_catalog(), TAXONOMY, helmet_id="helmet", selected_item_ids=(" ",))


def test_two_attachment_paths_cannot_consume_the_same_parent_slot() -> None:
    items = (
        _item("helmet", "helmet", slots=(_slot("only", "mount-a", "mount-b"),)),
        _item("mount-a", "helmet_attachment", slots=(_slot("leaf", "device-a"),)),
        _item("mount-b", "helmet_attachment", slots=(_slot("leaf", "device-b"),)),
        _item("device-a", "helmet_attachment"),
        _item("device-b", "helmet_attachment"),
    )

    result = evaluate_head_loadout(
        items,
        TAXONOMY,
        helmet_id="helmet",
        selected_item_ids=("device-a", "device-b"),
    )

    assert result.compatible is False
    assert [(reason.code, reason.item_ids, reason.slot_id) for reason in result.rejections] == [
        ("slot_occupied", ("helmet", "mount-a", "mount-b"), "only")
    ]
