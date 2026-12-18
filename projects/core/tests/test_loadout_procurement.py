from __future__ import annotations

import pytest

from tarkov_optimizer_cli.loadout_procurement import (
    MAX_RUB,
    IndependentRoute,
    OfficialPresetOffer,
    PresetSupplyInstance,
    ProcurementError,
    TargetInstance,
    plan_procurement,
)


def _targets() -> tuple[TargetInstance, ...]:
    return (TargetInstance("root/slot-a", "target-a"), TargetInstance("root/slot-b", "target-b"))


def _routes() -> tuple[IndependentRoute, ...]:
    return (
        IndependentRoute("target-a", "route-a", 70_000),
        IndependentRoute("target-b", "route-b", 60_000),
    )


def _preset(*, purchase: int = 100_000, recovery: int = 15_000) -> OfficialPresetOffer:
    return OfficialPresetOffer(
        "official-preset-alpha",
        "batch-official-preset-alpha-001",
        purchase,
        (
            PresetSupplyInstance("p-target-a", "target-a"),
            PresetSupplyInstance("p-target-b", "target-b"),
            PresetSupplyInstance("p-leftover", "leftover-part", highest_legal_trader_rub=recovery),
            PresetSupplyInstance("p-ammo", "ammo", ammunition=True, highest_legal_trader_rub=30_000),
        ),
    )


def test_joint_preset_golden_counts_one_batch_and_ignores_ammunition_recovery() -> None:
    plan = plan_procurement(_targets(), _routes(), official_presets=(_preset(),), allow_joint_preset=True)

    assert plan.source_policy == "joint_preset_breakdown"
    assert len(plan.batches) == 1
    assert plan.batches[0].purchase_cost_rub == 100_000
    assert plan.batches[0].eligible_recovery_rub == 15_000
    assert plan.batches[0].net_cost_rub == 85_000
    assert plan.new_purchase_pool_rub == 85_000
    assert {reference.procurement_batch_id for reference in plan.node_references} == {"batch-official-preset-alpha-001"}
    assert all(reference.node_cost_rub == 0 for reference in plan.node_references)


def test_ordinary_optimize_cannot_see_joint_preset_source() -> None:
    plan = plan_procurement(_targets(), _routes(), official_presets=(_preset(),), allow_joint_preset=False)
    assert plan.source_policy == "independent_routes"
    assert plan.new_purchase_pool_rub == 130_000
    assert {batch.source_kind for batch in plan.batches} == {"route"}


def test_incremental_baseline_pool_is_distinct_and_negative_net_is_preserved() -> None:
    plan = plan_procurement(
        _targets(),
        _routes(),
        official_presets=(_preset(),),
        allow_joint_preset=True,
        baseline_recovery_pool_rub=20_000,
    )
    negative = plan_procurement(
        _targets(),
        _routes(),
        official_presets=(_preset(purchase=40_000, recovery=50_000),),
        allow_joint_preset=True,
        baseline_recovery_pool_rub=5_000,
    )

    assert plan.new_purchase_pool_rub == 85_000
    assert plan.baseline_recovery_pool_rub == 20_000
    assert plan.net_cost_rub == 65_000
    assert negative.new_purchase_pool_rub == 0
    assert negative.net_cost_rub == -5_000
    assert negative.warnings == ("preset_recovery_exceeds_purchase",)


def test_repeated_target_instances_use_distinct_supply_instances_and_one_batch() -> None:
    targets = (TargetInstance("root/a", "same"), TargetInstance("root/b", "same"))
    routes = (IndependentRoute("same", "route-same", 60),)
    preset = OfficialPresetOffer(
        "preset",
        "batch",
        50,
        (PresetSupplyInstance("same-1", "same"), PresetSupplyInstance("same-2", "same")),
    )

    plan = plan_procurement(targets, routes, official_presets=(preset,), allow_joint_preset=True)

    assert [value.supplied_instance_id for value in plan.node_references] == ["same-1", "same-2"]
    assert len(plan.batches) == 1
    assert plan.batches[0].net_cost_rub == 50


def test_joint_preset_can_be_the_only_complete_source_for_a_target() -> None:
    target = (TargetInstance("root/preset-only", "preset-only"),)
    preset = OfficialPresetOffer(
        "preset-only-offer",
        "preset-only-batch",
        42,
        (PresetSupplyInstance("preset-only-instance", "preset-only"),),
    )

    plan = plan_procurement(target, (), official_presets=(preset,), allow_joint_preset=True)

    assert plan.source_policy == "joint_preset_breakdown"
    assert plan.net_cost_rub == 42
    assert plan.node_references[0].procurement_batch_id == "preset-only-batch"


def test_unused_preset_is_not_selected_for_arbitrage() -> None:
    unrelated = OfficialPresetOffer(
        "unrelated",
        "unrelated-batch",
        1,
        (PresetSupplyInstance("leftover", "other", highest_legal_trader_rub=MAX_RUB),),
    )
    plan = plan_procurement(_targets(), _routes(), official_presets=(unrelated,), allow_joint_preset=True)
    assert plan.source_policy == "independent_routes"
    assert plan.net_cost_rub == 130_000


@pytest.mark.parametrize(
    ("targets", "routes", "presets", "code"),
    [
        (
            (TargetInstance("same", "a"), TargetInstance("same", "b")),
            (IndependentRoute("a", "a", 1), IndependentRoute("b", "b", 1)),
            (),
            "target_path_duplicate",
        ),
        ((_targets()[0],), (), (), "independent_route_missing"),
        (
            (_targets()[0],),
            (IndependentRoute("target-a", "same", 1), IndependentRoute("unused", "same", 1)),
            (),
            "independent_batch_duplicate",
        ),
        (
            (_targets()[0],),
            (IndependentRoute("target-a", "a", 1),),
            (
                OfficialPresetOffer("p1", "same", 1, (PresetSupplyInstance("i1", "target-a"),)),
                OfficialPresetOffer("p2", "same", 1, (PresetSupplyInstance("i2", "target-a"),)),
            ),
            "preset_batch_duplicate",
        ),
    ],
)
def test_procurement_identity_failures_are_explicit(
    targets: tuple[TargetInstance, ...],
    routes: tuple[IndependentRoute, ...],
    presets: tuple[OfficialPresetOffer, ...],
    code: str,
) -> None:
    with pytest.raises(ProcurementError) as error:
        plan_procurement(targets, routes, official_presets=presets, allow_joint_preset=True)
    assert error.value.code == code


def test_rub_overflow_and_preset_enumeration_bound_are_rejected() -> None:
    with pytest.raises(ProcurementError) as overflow:
        plan_procurement(
            (TargetInstance("a", "same"), TargetInstance("b", "same")),
            (IndependentRoute("same", "route", MAX_RUB),),
        )
    assert overflow.value.code == "rub_overflow"

    presets = tuple(
        OfficialPresetOffer(
            f"preset-{index}",
            f"batch-{index}",
            1,
            (PresetSupplyInstance(f"supply-{index}", "same"),),
        )
        for index in range(17)
    )
    with pytest.raises(ProcurementError) as bounded:
        plan_procurement(
            (TargetInstance("root", "same"),),
            (IndependentRoute("same", "route", 1),),
            official_presets=presets,
            allow_joint_preset=True,
        )
    assert bounded.value.code == "preset_enumeration_limit"


def test_batch_identity_cannot_collide_across_route_and_preset_sources() -> None:
    with pytest.raises(ProcurementError) as collision:
        plan_procurement(
            (TargetInstance("root/item", "item"),),
            (IndependentRoute("item", "same-batch", 10),),
            official_presets=(
                OfficialPresetOffer(
                    "preset",
                    "same-batch",
                    5,
                    (PresetSupplyInstance("item-instance", "item"),),
                ),
            ),
            allow_joint_preset=True,
        )

    assert collision.value.code == "procurement_batch_duplicate"


def test_joint_preset_allocation_leaves_the_highest_value_duplicate_for_recovery() -> None:
    targets = (
        TargetInstance("root/a", "required-a"),
        TargetInstance("root/b", "required-b"),
        TargetInstance("root/x", "shared-x"),
    )
    presets = (
        OfficialPresetOffer(
            "preset-a",
            "batch-a",
            1_000,
            (
                PresetSupplyInstance("a-required", "required-a"),
                PresetSupplyInstance("a-x", "shared-x", highest_legal_trader_rub=900),
            ),
        ),
        OfficialPresetOffer(
            "preset-b",
            "batch-b",
            1_000,
            (
                PresetSupplyInstance("b-required", "required-b"),
                PresetSupplyInstance("b-x", "shared-x", highest_legal_trader_rub=100),
            ),
        ),
    )

    plan = plan_procurement(targets, (), official_presets=presets, allow_joint_preset=True)

    assert [reference.supplied_instance_id for reference in plan.node_references] == [
        "a-required",
        "b-required",
        "b-x",
    ]
    assert [(batch.batch_id, batch.eligible_recovery_rub) for batch in plan.batches] == [
        ("batch-a", 900),
        ("batch-b", 0),
    ]
    assert plan.net_cost_rub == 1_100


def test_joint_preset_duplicate_allocation_is_stable_under_reordered_inputs() -> None:
    targets = (
        TargetInstance("root/x-2", "shared-x"),
        TargetInstance("root/b", "required-b"),
        TargetInstance("root/x-1", "shared-x"),
        TargetInstance("root/a", "required-a"),
    )
    preset_a = OfficialPresetOffer(
        "preset-a",
        "batch-a",
        1_000,
        (
            PresetSupplyInstance("a-x-high", "shared-x", highest_legal_trader_rub=900),
            PresetSupplyInstance("a-required", "required-a"),
            PresetSupplyInstance("a-x-low", "shared-x", highest_legal_trader_rub=200),
        ),
    )
    preset_b = OfficialPresetOffer(
        "preset-b",
        "batch-b",
        1_000,
        (
            PresetSupplyInstance("b-x-high", "shared-x", highest_legal_trader_rub=800),
            PresetSupplyInstance("b-required", "required-b"),
            PresetSupplyInstance("b-x-low", "shared-x", highest_legal_trader_rub=100),
        ),
    )

    forward = plan_procurement(targets, (), official_presets=(preset_a, preset_b), allow_joint_preset=True)
    reverse = plan_procurement(
        tuple(reversed(targets)), (), official_presets=(preset_b, preset_a), allow_joint_preset=True
    )

    assert forward == reverse
    assert [(reference.path, reference.supplied_instance_id) for reference in forward.node_references] == [
        ("root/a", "a-required"),
        ("root/b", "b-required"),
        ("root/x-1", "a-x-low"),
        ("root/x-2", "b-x-low"),
    ]
    assert [(batch.batch_id, batch.eligible_recovery_rub) for batch in forward.batches] == [
        ("batch-a", 900),
        ("batch-b", 800),
    ]
    assert forward.net_cost_rub == 300
