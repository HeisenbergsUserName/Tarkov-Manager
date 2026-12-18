from __future__ import annotations

import random
from dataclasses import replace
from typing import Any, cast

import pytest
from oracle_loadout_solver import (
    FromZeroRequest,
    RouteCapacity,
    SolverCandidate,
    SolverSlot,
    SolveStatus,
    solve_from_zero,
)

from tarkov_optimizer_cli.economy import (
    BarterOffer,
    BarterRequirement,
    EconomyGraph,
    FleaQuote,
    RouteCandidate,
    RouteSelection,
    TraderCashOffer,
)
from tarkov_optimizer_cli.loadout_execution import CancellationReason, MonotonicDeadline, StopToken
from tarkov_optimizer_cli.loadout_model import (
    MOUNT_CATEGORY,
    SIGHT_CATEGORY,
    BaselineModelInstance,
    CapacityLimit,
    CapacityUse,
    ItemAvailability,
    LoadoutModelMode,
    ModelProjectionError,
    ParentSlotRule,
    ProcurementChoice,
    ProcurementSourceKind,
    ProductionLoadoutModel,
    ProductionModelCandidate,
    ProductionModelSlot,
    ProjectedItemProcurement,
    ProjectionLimits,
    blocked_purchase_ids,
    procurement_from_route_selection,
    project_reachable_model,
    sight_items,
    without_sights,
)
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_solver_port import (
    ProductionSolveConstraints,
    ProductionSolveStatus,
    SensitivitySolvePoint,
    SolverProgress,
    SolverProgressPhase,
)
from tarkov_optimizer_cli.loadout_tree import ScaledAttributes
from tarkov_optimizer_cli.loadout_validation import (
    IRON_SIGHT_CATEGORY,
    OPTIC_CATEGORY,
    LoadoutCatalogProjection,
    ProjectedCatalogItem,
    ProjectedSlot,
    ProjectionCapability,
)


def _deadline() -> MonotonicDeadline:
    return MonotonicDeadline.start(10)


def _item(
    item_id: str,
    *,
    slots: tuple[ProjectedSlot, ...] = (),
    ergonomics: int = 0,
    recoil: int = 0,
    categories: tuple[str, ...] = (),
    item_conflicts: tuple[str, ...] = (),
    category_conflicts: tuple[str, ...] = (),
    slot_conflicts: tuple[str, ...] = (),
) -> ProjectedCatalogItem:
    return ProjectedCatalogItem(
        item_id,
        categories,
        slots,
        item_conflicts,
        category_conflicts,
        slot_conflicts,
        ScaledAttributes(1000, (("ergonomics", ergonomics), ("recoil", recoil))),
    )


def _catalog(items: tuple[ProjectedCatalogItem, ...], *, disabled: tuple[str, ...] = ()) -> LoadoutCatalogProjection:
    # The first item in these solver fixtures represents the selected root.
    items = (replace(items[0], item_types=("gun",)), *items[1:])
    capabilities = tuple(
        ProjectionCapability(value, True, "test")
        for value in (
            "category_conflicts",
            "item_conflicts",
            "loadout_attributes",
            "slot_conflicts",
            "slot_filters",
        )
    )
    return LoadoutCatalogProjection("catalog-test", items, disabled, capabilities)


def _route_choice(
    item_id: str,
    cost: int | None,
    *,
    route_id: str | None = None,
    capacity: tuple[CapacityUse, ...] = (),
    sensitivity_only: bool = False,
) -> ProcurementChoice:
    route = route_id or f"route-{item_id}"
    return ProcurementChoice(
        choice_id=f"choice-{route}-{item_id}",
        batch_id=f"batch-{route}-{item_id}",
        source_kind=ProcurementSourceKind.ROUTE,
        source_id=route,
        supplied_instance_id=f"supply-{route}-{item_id}",
        batch_cost_rub=cost,
        capacity_usage=capacity,
        missing_price_reason=None if cost is not None else "quote_missing",
        sensitivity_only=sensitivity_only,
    )


def _procurement(
    item_id: str,
    cost: int,
    *,
    route_id: str | None = None,
    capacity: tuple[CapacityUse, ...] = (),
    sensitivity_only: bool = False,
) -> ProjectedItemProcurement:
    return ProjectedItemProcurement(
        item_id,
        (
            _route_choice(
                item_id,
                cost,
                route_id=route_id,
                capacity=capacity,
                sensitivity_only=sensitivity_only,
            ),
        ),
        True,
    )


def _golden_model(*, budget_model_complete: bool = True) -> ProductionLoadoutModel:
    catalog = _catalog(
        (
            _item(
                "gun-root",
                slots=(
                    ProjectedSlot("optic", True, ("optic-basic", "optic-precision"), ()),
                    ProjectedSlot("muzzle", True, ("muzzle-brake", "suppressor-body"), ()),
                ),
                ergonomics=50_000,
            ),
            _item("optic-basic", ergonomics=-1_000, recoil=-1_000),
            _item(
                "optic-precision",
                ergonomics=-2_000,
                recoil=-3_000,
                item_conflicts=("suppressor-body",),
            ),
            _item("muzzle-brake", ergonomics=-2_000, recoil=-4_000),
            _item(
                "suppressor-body",
                slots=(ProjectedSlot("mount", True, ("suppressor-mount",), ()),),
                ergonomics=-3_000,
                recoil=-5_000,
            ),
            _item("suppressor-mount", ergonomics=-1_000, recoil=-1_000),
        )
    )
    shared = (CapacityUse("shared-route", 1),)
    procurement = (
        _procurement("optic-basic", 30_000),
        _procurement("optic-precision", 50_000, route_id="precision", capacity=shared),
        _procurement("muzzle-brake", 40_000),
        _procurement("suppressor-body", 60_000),
        _procurement("suppressor-mount", 10_000, route_id="mount", capacity=shared),
    )
    model = project_reachable_model(
        catalog,
        "gun-root",
        procurement,
        capacity_limits=(CapacityLimit("shared-route", 1),),
    )
    if budget_model_complete:
        return model
    return replace(model, candidate_complete=False, incomplete_reasons=("model_candidate_limit",))


def test_optic_filter_leaves_raw_categories_and_default_cli_exclusions_intact() -> None:
    catalog = _catalog(
        (
            _item("root", slots=(ProjectedSlot("entry", False, ("iron", "optic"), ()),)),
            _item("iron", categories=(SIGHT_CATEGORY, IRON_SIGHT_CATEGORY)),
            _item("optic", categories=(SIGHT_CATEGORY,)),
        )
    )
    _, iron, optic = catalog.items
    assert iron.filter_category_ids == iron.category_ids == (SIGHT_CATEGORY, IRON_SIGHT_CATEGORY)
    assert optic.filter_category_ids == (SIGHT_CATEGORY, OPTIC_CATEGORY)
    assert optic.category_ids == (SIGHT_CATEGORY,)
    assert sight_items(catalog) == {"iron", "optic"}
    assert without_sights(catalog, iron_only=True).items[0].slots[0].allowed_item_ids == ("optic",)


def test_default_catalog_filter_preserves_non_target_categories_and_unrelated_links() -> None:
    catalog = _catalog(
        (
            _item("root", slots=(ProjectedSlot("entry", False, ("s", "m", "other", "loop"), ()),)),
            _item("s", categories=(SIGHT_CATEGORY,)),
            _item("m", categories=(MOUNT_CATEGORY,), slots=(ProjectedSlot("a", False, ("nested",), ()),)),
            _item("nested", categories=(MOUNT_CATEGORY,), slots=(ProjectedSlot("b", False, ("s",), ()),)),
            _item("other", categories=(MOUNT_CATEGORY,), slots=(ProjectedSlot("c", False, ("s",), ("s",)),)),
            _item("loop", categories=(MOUNT_CATEGORY,), slots=(ProjectedSlot("d", False, ("loop",), ()),)),
        )
    )
    assert sight_items(catalog) == {"s", "m", "nested"}
    assert without_sights(catalog).items[0].slots[0].allowed_item_ids == ("other", "loop")
    assert catalog.items[0].slots[0].allowed_item_ids == ("s", "m", "other", "loop")


def test_reachable_projection_and_hand_calculated_golden() -> None:
    model = _golden_model()
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )

    assert [slot.path for slot in model.slots] == ["root/muzzle", "root/optic", "root/muzzle/mount"]
    assert result.status is ProductionSolveStatus.OPTIMAL
    assert result.optimality_proven is True
    assert result.solution is not None
    assert result.solution.selected_item_ids == ("muzzle-brake", "optic-precision")
    assert result.solution.purchase_cost_rub == 90_000
    assert result.solution.ergonomics_milli == 46_000
    assert result.solution.recoil_percentage_milli == -7_000
    assert result.solution.score_micro == 67_000_000
    assert result.best_bound_micro == result.solution.score_micro


@pytest.mark.parametrize("compact", [True, False])
def test_reachable_slot_preserves_placements_from_each_parent_ancestry(compact: bool) -> None:
    middle = ProjectedSlot("middle", False, ("c",), ())
    catalog = _catalog(
        (
            _item("gun", slots=(ProjectedSlot("top", True, ("a", "b"), ()),)),
            _item("a", slots=(middle,)),
            _item("b", slots=(middle,)),
            _item("c", slots=(ProjectedSlot("tail", True, ("b",), ()),)),
        )
    )
    model = project_reachable_model(catalog, "gun", tuple(_procurement(item, 1) for item in "abc"), item_graph=compact)
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(required_item_groups=(("c",),)),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.status is ProductionSolveStatus.OPTIMAL
    assert result.solution is not None
    assert [(row.path, row.item_id) for row in result.solution.selections] == [
        ("root/top", "a"),
        ("root/top/middle", "c"),
        ("root/top/middle/tail", "b"),
    ]


def test_compact_projection_has_no_path_depth_cutoff_or_disconnected_cycles() -> None:
    chain = tuple(_item(str(i), slots=(ProjectedSlot("next", True, (str(i + 1),), ()),)) for i in range(12))
    catalog = _catalog(
        (
            *chain,
            _item("12", slots=(ProjectedSlot("optional", False, ("a",), ()),)),
            _item("a", slots=(ProjectedSlot("link", True, ("b",), ()),), ergonomics=1000),
            _item("b", slots=(ProjectedSlot("link", True, ("a",), ()),), ergonomics=1000),
        )
    )
    model = project_reachable_model(
        catalog, "0", tuple(_procurement(row.item_id, 1) for row in catalog.items[1:]), item_graph=True
    )
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.optimality_proven and result.solution is not None
    assert len(result.solution.selections) == 12
    assert result.solution.selections[-1].path == "root" + "/next" * 12
    assert result.solution.purchase_cost_rub == 12
    with pytest.raises(ValueError, match="path limits"):
        project_reachable_model(catalog, "0", (), item_graph=True, limits=ProjectionLimits())


def test_compact_locks_pin_the_entire_path_and_reuse_identity() -> None:
    catalog = _catalog(
        (
            _item(
                "root", slots=(ProjectedSlot("first", False, ("x",), ()), ProjectedSlot("second", False, ("x",), ()))
            ),
            _item("x", slots=(ProjectedSlot("end", True, ("y",), ()),)),
            _item("y"),
        )
    )
    model = project_reachable_model(
        catalog,
        "root",
        (_procurement("x", 2),),
        mode=LoadoutModelMode.INCREMENTAL,
        baseline_instances=(BaselineModelInstance("base", "root/second/end", "y", 5),),
        item_graph=True,
    )
    result = ProductionSolverAdapter().solve_incremental(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(locked_subtree_paths=("root/second",)),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.optimality_proven and result.solution is not None
    assert [r.path for r in result.solution.selections] == ["root/second", "root/second/end"]
    assert result.solution.retained_baseline_instance_ids == ("base",)


def test_rule_blocks_are_mode_local_and_require_positive_evidence() -> None:
    def recipe(target: str, source: str) -> BarterOffer:
        return BarterOffer("pve", target, target + "-" + source, "shop", 1, (BarterRequirement(source, 1),))

    banned = ("voucher", "object", "sub", "choice", "cash", "cycle-a", "cycle-b", "unknown", "dual")
    graph = EconomyGraph(
        "pve",
        (
            *(FleaQuote("pve", key, "market-" + key, None, "flea_prohibited", no_flea=True) for key in banned),
            FleaQuote("pve", "dual", "another", None, "missing"),
        ),
        (TraderCashOffer("pve", "cash", "cash-record", "shop", None, "missing"),),
        (
            recipe("object", "voucher"),
            recipe("sub", "object"),
            recipe("choice", "voucher"),
            recipe("choice", "cash"),
            recipe("cycle-a", "cycle-b"),
            recipe("cycle-b", "cycle-a"),
            recipe("unknown", "not_referenced"),
        ),
    )
    assert blocked_purchase_ids(graph) == {"voucher", "object", "sub"}
    assert not blocked_purchase_ids(EconomyGraph("pvp", (FleaQuote("pvp", "voucher", "f", 100),)))


def test_unavailable_subtree_audit_preserves_blocked_ids_without_weakening_unknown_price_proof() -> None:
    catalog = _catalog(
        (
            _item("box", slots=(ProjectedSlot("content", True, ("a", "b"), ()),)),
            _item("a", slots=(ProjectedSlot("inner", False, ("c",), ()),)),
            _item("b"),
            _item("c"),
        )
    )
    missing = ProjectedItemProcurement("a", (), True, ("no_flea",))
    rows = (missing, _procurement("b", 10), ProjectedItemProcurement("c", (), True))
    flags = frozenset({"a", "c"})
    model = project_reachable_model(catalog, "box", rows, item_graph=True, blocked_purchases=flags)
    assert model.procurement_complete
    assert {row.item_id for row in model.candidates} == {"a", "b"}
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(allow_unpriced=True),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.optimality_proven and result.solution is not None
    assert result.solution.selected_item_ids == ("b",)
    assert {code for code in result.diagnostics if code.startswith("purchase_blocked_by_rules:")} == {
        "purchase_blocked_by_rules:a",
        "purchase_blocked_by_rules:c",
    }
    for changed in (replace(missing, routes_complete=False), replace(missing, choices=(_route_choice("a", None),))):
        incomplete = project_reachable_model(
            catalog, "box", (changed, *rows[1:]), item_graph=True, blocked_purchases=flags
        )
        assert not incomplete.procurement_complete and "a" not in incomplete.blocked_purchase_items
    baseline = project_reachable_model(
        catalog,
        "box",
        rows,
        mode=LoadoutModelMode.INCREMENTAL,
        baseline_instances=(BaselineModelInstance("a1", "root/content", "a", 0),),
        item_graph=True,
        blocked_purchases=flags,
    )
    result = ProductionSolverAdapter().solve_incremental(
        baseline,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(budget_max_rub=0),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.solution is not None and result.solution.retained_baseline_instance_ids == ("a1",)


def test_truncation_cannot_deliver_a_weapon_missing_a_required_slot() -> None:
    catalog = _catalog(
        (
            _item(
                "gun",
                slots=(ProjectedSlot("first", True, ("a",), ()), ProjectedSlot("second", True, ("b",), ())),
            ),
            _item("a"),
            _item("b"),
        )
    )
    model = project_reachable_model(
        catalog, "gun", (_procurement("a", 1), _procurement("b", 1)), limits=ProjectionLimits(max_slots=1)
    )
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.status is ProductionSolveStatus.UNKNOWN
    assert result.solution is None


def test_wide_model_and_procurement_do_not_use_the_python_recursion_stack() -> None:
    item_ids = tuple(f"part-{index:04d}" for index in range(1_010))
    slots = tuple(ProjectedSlot(item_id, True, (item_id,), ()) for item_id in item_ids)
    catalog = _catalog((_item("gun", slots=slots), *(_item(item_id) for item_id in item_ids)))
    model = project_reachable_model(catalog, "gun", tuple(_procurement(item_id, 1) for item_id in item_ids))
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=MonotonicDeadline.start(30),
        stop_token=StopToken(),
    )
    assert result.status is ProductionSolveStatus.OPTIMAL
    assert result.solution is not None
    assert len(result.solution.selections) == len(item_ids)
    assert result.solution.purchase_cost_rub == len(item_ids)


def test_budget_minus_one_shared_capacity_conflict_and_determinism() -> None:
    model = _golden_model()
    adapter = ProductionSolverAdapter()
    exact = adapter.solve_full(
        model,
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(budget_max_rub=90_000),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    under = adapter.solve_full(
        model,
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(budget_max_rub=89_999),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    shuffled = replace(
        model,
        slots=tuple(reversed(model.slots)),
        candidates=tuple(reversed(model.candidates)),
        capacity_limits=tuple(reversed(model.capacity_limits)),
    )
    reordered = adapter.solve_full(
        shuffled,
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )

    assert exact.solution is not None and exact.solution.purchase_cost_rub == 90_000
    assert under.solution is not None
    assert under.solution.selected_item_ids == ("muzzle-brake", "optic-basic")
    assert under.solution.purchase_cost_rub == 70_000
    assert reordered.solution == exact.solution


def _oracle_model(request: FromZeroRequest) -> ProductionLoadoutModel:
    candidates = tuple(
        ProductionModelCandidate(
            candidate_id=value.item_id,
            path=next(slot.path for slot in request.slots if value.item_id in slot.allowed_item_ids),
            parent_path="root",
            slot_id=next(
                slot.path.rsplit("/", 1)[-1] for slot in request.slots if value.item_id in slot.allowed_item_ids
            ),
            item_id=value.item_id,
            category_ids=(),
            ergonomics_milli=value.ergonomics_milli,
            recoil_percentage_milli=value.recoil_percentage_milli,
            conflicting_item_ids=value.conflicting_item_ids,
            conflicting_category_ids=(),
            conflicting_slot_ids=(),
            procurement_choices=(
                ProcurementChoice(
                    f"choice-{value.item_id}",
                    f"batch-{value.item_id}",
                    ProcurementSourceKind.ROUTE,
                    value.route_id,
                    f"supply-{value.item_id}",
                    value.cost_rub,
                    (CapacityUse(value.route_id, value.route_units),)
                    if any(row.route_id == value.route_id for row in request.route_capacities)
                    else (),
                ),
            ),
            available=value.available,
        )
        for value in request.candidates
    )
    return ProductionLoadoutModel(
        1,
        LoadoutModelMode.FULL,
        "differential",
        request.root_item_id,
        (),
        request.root_ergonomics_milli,
        request.root_recoil_percentage_milli,
        (),
        (),
        (),
        tuple(
            ProductionModelSlot(
                slot.path,
                "root",
                slot.path.rsplit("/", 1)[-1],
                (ParentSlotRule(request.root_item_id, slot.required, slot.allowed_item_ids),),
                slot.allowed_item_ids,
            )
            for slot in request.slots
        ),
        candidates,
        (),
        tuple(CapacityLimit(value.route_id, value.maximum_units) for value in request.route_capacities),
        True,
        True,
        (),
    )


@pytest.mark.parametrize("seed", range(40))
def test_small_generated_graphs_match_independent_exhaustive_oracle(seed: int) -> None:
    randomizer = random.Random(seed)
    slots: list[SolverSlot] = []
    candidates: list[SolverCandidate] = []
    for slot_index in range(4):
        item_ids = tuple(f"s{slot_index}-c{candidate_index}" for candidate_index in range(3))
        slots.append(SolverSlot(f"root/s{slot_index}", item_ids))
        for item_id in item_ids:
            candidate_index = int(item_id.rsplit("c", 1)[1])
            candidates.append(
                SolverCandidate(
                    item_id,
                    randomizer.randint(1, 100),
                    randomizer.randint(-5, 8) * 1_000,
                    randomizer.randint(-5, 2) * 1_000,
                    f"shared-{candidate_index}",
                    conflicting_item_ids=("s1-c0",) if item_id == "s0-c0" else (),
                )
            )
    request = FromZeroRequest(
        "gun",
        20_000,
        0,
        3_000,
        tuple(slots),
        tuple(candidates),
        tuple(RouteCapacity(f"shared-{index}", 3) for index in range(3)),
        budget_max_rub=260,
    )
    oracle = solve_from_zero(request)
    production = ProductionSolverAdapter().solve_full(
        _oracle_model(request),
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(budget_max_rub=260),
        deadline=_deadline(),
        stop_token=StopToken(),
    )

    assert (production.status is ProductionSolveStatus.OPTIMAL) == (oracle.status is SolveStatus.OPTIMAL)
    assert production.solution is not None
    assert oracle.complete_cost_rub is not None and oracle.score_milli is not None
    assert production.solution.selected_item_ids == oracle.selected_item_ids
    assert production.solution.purchase_cost_rub == oracle.complete_cost_rub
    assert production.solution.score_micro == oracle.score_milli * 1_000


def _incremental_model() -> ProductionLoadoutModel:
    baseline = (
        BaselineModelInstance("base-stock", "root/stock", "stock-old", 20_000),
        BaselineModelInstance("base-grip", "root/grip", "grip-old", 10_000),
        BaselineModelInstance("base-scope", "root/scope", "scope-kept", 15_000),
        BaselineModelInstance("base-adapter", "root/adapter", "adapter-missing", None),
        BaselineModelInstance("base-handguard", "root/handguard", "handguard-kept", 5_000),
    )
    catalog = _catalog(
        (
            _item(
                "weapon",
                slots=(
                    ProjectedSlot("stock", True, ("stock-old", "stock-new"), ()),
                    ProjectedSlot("scope", True, ("scope-kept",), ()),
                    ProjectedSlot("handguard", True, ("handguard-kept",), ()),
                ),
            ),
            _item("stock-old"),
            _item("stock-new", ergonomics=10_000),
            _item("scope-kept", ergonomics=1_000),
            _item(
                "handguard-kept",
                slots=(ProjectedSlot("laser", True, ("laser-new",), ()),),
            ),
            _item("laser-new", ergonomics=5_000),
        )
    )
    return project_reachable_model(
        catalog,
        "weapon",
        (
            _procurement("stock-old", 1),
            _procurement("stock-new", 60_000),
            _procurement("scope-kept", 1),
            _procurement("handguard-kept", 1),
            _procurement("laser-new", 30_000),
        ),
        mode=LoadoutModelMode.INCREMENTAL,
        baseline_instances=baseline,
    )


def test_incremental_net_budget_recovery_and_lock_are_in_model() -> None:
    model = _incremental_model()
    adapter = ProductionSolverAdapter()
    exact = adapter.solve_incremental(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(budget_max_rub=60_000, minimum_ergonomics_milli=16_000),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    under = adapter.solve_incremental(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(budget_max_rub=59_999, minimum_ergonomics_milli=16_000),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    locked = adapter.solve_incremental(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(
            budget_max_rub=60_000,
            minimum_ergonomics_milli=16_000,
            locked_paths=("root/stock",),
        ),
        deadline=_deadline(),
        stop_token=StopToken(),
    )

    assert exact.status is ProductionSolveStatus.OPTIMAL
    assert exact.solution is not None
    assert exact.solution.purchase_cost_rub == 90_000
    assert exact.solution.removed_recovery_net_rub == 30_000
    assert exact.solution.net_cost_rub == 60_000
    assert exact.solution.retained_baseline_instance_ids == ("base-handguard", "base-scope")
    assert exact.solution.removed_baseline_instance_ids == (
        "base-adapter",
        "base-grip",
        "base-stock",
    )
    assert exact.solution.warnings == ("missing_recovery_quote:base-adapter",)
    assert under.status is ProductionSolveStatus.INFEASIBLE
    assert locked.status is ProductionSolveStatus.INFEASIBLE


def _joint_preset_model() -> ProductionLoadoutModel:
    root = _item(
        "gun",
        slots=(
            ProjectedSlot("a", True, ("target-a",), ()),
            ProjectedSlot("b", True, ("target-b",), ()),
        ),
    )
    shared_a = ProcurementChoice(
        "preset-a",
        "preset-batch",
        ProcurementSourceKind.DEFAULT_PRESET,
        "official-preset",
        "preset-instance-a",
        85_000,
        sensitivity_only=True,
    )
    shared_b = replace(shared_a, choice_id="preset-b", supplied_instance_id="preset-instance-b")
    return project_reachable_model(
        _catalog((root, _item("target-a", ergonomics=1_000), _item("target-b", ergonomics=1_000))),
        "gun",
        (
            ProjectedItemProcurement("target-a", (_route_choice("target-a", 70_000), shared_a), True),
            ProjectedItemProcurement("target-b", (_route_choice("target-b", 60_000), shared_b), True),
        ),
    )


def test_sensitivity_only_joint_preset_is_one_unique_batch() -> None:
    model = _joint_preset_model()
    adapter = ProductionSolverAdapter()
    ordinary = adapter.solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    sensitivity = adapter.solve_sensitivity_point(
        model,
        SensitivitySolvePoint(0, None),
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )

    assert ordinary.solution is not None and ordinary.solution.purchase_cost_rub == 130_000
    assert sensitivity.solution is not None and sensitivity.solution.purchase_cost_rub == 85_000
    assert len(sensitivity.solution.procurement_batches) == 1
    assert {value.procurement_batch_id for value in sensitivity.solution.selections} == {"preset-batch"}


def test_route_projection_preserves_partial_and_search_completeness() -> None:
    complete = RouteCandidate("flea", "route-complete", "item", 1, 1, 1, 1, 0, 50, True, True)
    missing = RouteCandidate(
        "trader_cash",
        "route-missing",
        "item",
        1,
        1,
        1,
        1,
        0,
        None,
        False,
        True,
        ("quote_missing",),
    )
    projected = procurement_from_route_selection(
        "item",
        RouteSelection(complete, (), (missing,), optimality="not_proven"),
        routes_complete=True,
    )

    assert projected.routes_complete is False
    assert [value.complete for value in projected.choices] == [True, False]
    assert projected.incomplete_reasons == ("quote_missing", "route_search_not_proven")

    unavailable = replace(missing, available=False)
    proven = procurement_from_route_selection(
        "item",
        RouteSelection(complete, (), (unavailable,)),
        routes_complete=True,
    )
    assert proven.routes_complete is True
    assert len(proven.choices) == 1
    with pytest.raises(ModelProjectionError) as mismatch:
        procurement_from_route_selection(
            "other",
            RouteSelection(complete, (), ()),
            routes_complete=True,
        )
    assert mismatch.value.code == "route_item_mismatch"
    with pytest.raises(ModelProjectionError):
        procurement_from_route_selection("item", cast(RouteSelection, object()), routes_complete=True)
    with pytest.raises(ModelProjectionError):
        procurement_from_route_selection("item", RouteSelection(complete, (), ()), routes_complete=cast(bool, 1))


def test_truncation_partial_price_cancel_deadline_and_progress_are_honest() -> None:
    adapter = ProductionSolverAdapter()
    incomplete_model = _golden_model(budget_model_complete=False)
    incomplete = adapter.solve_full(
        incomplete_model,
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    token = StopToken()
    token.request_stop(CancellationReason.EXPLICIT)
    cancelled = adapter.solve_full(
        _golden_model(),
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=token,
    )
    expired = adapter.solve_full(
        _golden_model(),
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(),
        deadline=MonotonicDeadline(0.0, 10.0, 10, lambda: 11.0),
        stop_token=StopToken(),
    )
    progress: list[SolverProgress] = []
    completed = adapter.solve_full(
        _golden_model(),
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
        progress=progress.append,
    )

    assert incomplete.status is ProductionSolveStatus.FEASIBLE
    assert incomplete.all_stages_optimal is False
    assert incomplete.best_bound_micro is None  # Omitted candidates have no known global score ceiling.
    assert cancelled.status is ProductionSolveStatus.CANCELLED and cancelled.solution is None
    assert expired.status is ProductionSolveStatus.UNKNOWN and expired.solution is None
    assert [value.phase for value in progress] == [
        SolverProgressPhase.MODEL,
        SolverProgressPhase.SCORE,
        SolverProgressPhase.COST,
        SolverProgressPhase.PROOF,
    ]
    assert completed.status is ProductionSolveStatus.OPTIMAL


def test_deadline_after_incumbent_returns_feasible_candidate_without_proof() -> None:
    first = _single_candidate(item_id="a")
    second = replace(
        _single_candidate(item_id="b"),
        candidate_id="candidate-b",
        procurement_choices=(_route_choice("b", 20),),
    )
    model = replace(
        _single_candidate_model(first),
        slots=(
            ProductionModelSlot(
                "root/slot",
                "root",
                "slot",
                (ParentSlotRule("root", True, ("a", "b")),),
                (first.candidate_id, second.candidate_id),
            ),
        ),
        candidates=(first, second),
    )
    # The deadline falls between the score optimization and the cost proof.
    ticks = iter((0.0, 0.0, 0.0, 0.0, 0.0, 11.0, 11.0))
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=MonotonicDeadline(0.0, 10.0, 10, lambda: next(ticks, 11.0)),
        stop_token=StopToken(),
    )

    assert result.status is ProductionSolveStatus.FEASIBLE
    assert result.solution is not None
    assert result.solution.selected_item_ids == ("a",)
    assert result.all_stages_optimal is False
    assert "deadline_exceeded" in result.diagnostics


def test_deadline_is_polled_inside_procurement_search() -> None:
    model = _single_candidate_model(_single_candidate(item_id="a"))
    ticks = iter((0.0, 0.0, 0.0, 11.0, 11.0))

    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=MonotonicDeadline(0.0, 10.0, 10, lambda: next(ticks, 11.0)),
        stop_token=StopToken(),
    )

    assert result.status is ProductionSolveStatus.UNKNOWN
    assert result.solution is None
    assert "deadline_exceeded" in result.diagnostics
    assert not result.all_stages_optimal


def test_projection_depth_limit_and_missing_procurement_are_explicit() -> None:
    catalog = _catalog(
        (
            _item("root", slots=(ProjectedSlot("a", True, ("a",), ()),)),
            _item("a", slots=(ProjectedSlot("b", True, ("b",), ()),)),
            _item("b"),
        )
    )
    model = project_reachable_model(
        catalog,
        "root",
        (_procurement("a", 1),),
        limits=ProjectionLimits(max_depth=1),
    )

    assert model.candidate_complete is False
    assert model.procurement_complete is True
    assert model.incomplete_reasons == ("model_depth_limit:root/a",)


def _single_candidate_model(
    candidate: ProductionModelCandidate,
    *,
    root_categories: tuple[str, ...] = (),
    root_item_conflicts: tuple[str, ...] = (),
    root_category_conflicts: tuple[str, ...] = (),
    root_slot_conflicts: tuple[str, ...] = (),
    candidate_complete: bool = True,
    procurement_complete: bool = True,
    baseline: tuple[BaselineModelInstance, ...] = (),
    mode: LoadoutModelMode = LoadoutModelMode.FULL,
    capacities: tuple[CapacityLimit, ...] = (),
) -> ProductionLoadoutModel:
    return ProductionLoadoutModel(
        1,
        mode,
        "catalog",
        "root",
        root_categories,
        0,
        0,
        root_item_conflicts,
        root_category_conflicts,
        root_slot_conflicts,
        (
            ProductionModelSlot(
                candidate.path,
                candidate.parent_path,
                candidate.slot_id,
                (ParentSlotRule("root", True, (candidate.item_id,)),),
                (candidate.candidate_id,),
            ),
        ),
        (candidate,),
        baseline,
        capacities,
        candidate_complete,
        procurement_complete,
        (),
    )


def _single_candidate(
    *,
    item_id: str = "part",
    choice: ProcurementChoice | None = None,
    **changes: Any,
) -> ProductionModelCandidate:
    value = ProductionModelCandidate(
        "candidate",
        "root/slot",
        "root",
        "slot",
        item_id,
        (),
        1_000,
        0,
        (),
        (),
        (),
        (_route_choice(item_id, 10) if choice is None else choice,),
    )
    return replace(value, **changes)


@pytest.mark.parametrize(
    ("value", "reason", "optimal"),
    [
        (1, "price_gaps_proven_irrelevant", True),
        (2, "price_gaps_may_reduce_cost", False),
        (3, "price_gaps_may_raise_score", False),
    ],
)
def test_price_bound_distinguishes_dominated_tied_and_better_candidates(value: int, reason: str, optimal: bool) -> None:
    catalog = _catalog(
        (
            _item("box", slots=(ProjectedSlot("choice", True, ("blue", "red"), ()),)),
            _item("blue", ergonomics=2),
            _item("red", ergonomics=value),
        )
    )
    model = project_reachable_model(
        catalog,
        "box",
        (
            _procurement("blue", 7),
            ProjectedItemProcurement("red", (_route_choice("red", None),), True, ("upstream_price_missing",)),
        ),
        item_graph=True,
    )
    assert not model.procurement_complete and model.only_price_gaps
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(budget_max_rub=7),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.optimality_proven is optimal
    assert result.procurement_complete is optimal
    assert result.solution and result.solution.selected_item_ids == ("blue",)
    assert result.solution.net_cost_rub == 7 and result.solution.unpriced_batch_count == 0
    assert reason in result.diagnostics
    assert result.best_bound_micro == (2000 if value <= 2 else None)
    assert not replace(model, candidate_complete=False).only_price_gaps
    assert not replace(
        model, incomplete_reasons=(*model.incomplete_reasons, "procurement_routes_incomplete:red")
    ).only_price_gaps
    assert not replace(model, incomplete_reasons=(*model.incomplete_reasons, "procurement_missing:red")).only_price_gaps


def test_unpriced_candidate_limits_known_cost_only_and_never_claims_complete_price() -> None:
    partial = _route_choice("part", None)
    model = _single_candidate_model(_single_candidate(choice=partial), procurement_complete=False)
    adapter = ProductionSolverAdapter()
    allowed = adapter.solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(allow_unpriced=True),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    budgeted = adapter.solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(allow_unpriced=True, budget_max_rub=0),
        deadline=_deadline(),
        stop_token=StopToken(),
    )

    assert allowed.status is ProductionSolveStatus.FEASIBLE
    assert allowed.solution is not None
    assert allowed.solution.purchase_cost_rub is None
    assert allowed.solution.unpriced_batch_count == 1
    assert allowed.solution.warnings == (f"unpriced_batch:{partial.batch_id}",)
    assert budgeted.status is ProductionSolveStatus.FEASIBLE
    assert budgeted.solution is not None and budgeted.solution.known_net_cost_rub == 0
    assert budgeted.solution.net_cost_rub is None


def test_flea_recovery_uses_only_positive_deterministic_advantages() -> None:
    baseline = (
        BaselineModelInstance("a", "root/a", "a", 10_000, 18_000),
        BaselineModelInstance("b", "root/b", "b", 20_000, 28_000),
        BaselineModelInstance("c", "root/c", "c", 12_000, 10_000),
    )
    candidate = _single_candidate()
    model = _single_candidate_model(
        candidate,
        baseline=baseline,
        mode=LoadoutModelMode.INCREMENTAL,
    )
    result = ProductionSolverAdapter().solve_incremental(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(flea_resale_item_limit=1),
        deadline=_deadline(),
        stop_token=StopToken(),
    )

    assert result.solution is not None
    assert result.solution.removed_recovery_net_rub == 50_000
    assert result.solution.net_cost_rub == -49_990


@pytest.mark.parametrize(
    "candidate",
    [
        _single_candidate(available=False, unavailable_reasons=("profile_locked",)),
        _single_candidate(item_id="root"),
        _single_candidate(conflicting_item_ids=("root",)),
        _single_candidate(category_ids=("blocked",)),
        _single_candidate(conflicting_category_ids=("root-category",)),
        _single_candidate(slot_id="blocked-slot"),
    ],
)
def test_availability_uniqueness_and_root_conflicts_are_hard(candidate: ProductionModelCandidate) -> None:
    model = _single_candidate_model(
        candidate,
        root_categories=("root-category",),
        root_category_conflicts=("blocked",),
        root_slot_conflicts=("blocked-slot",),
    )
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.status is ProductionSolveStatus.INFEASIBLE


def test_required_excluded_attributes_capacity_and_lock_validation() -> None:
    capacity_choice = _route_choice("part", 10, capacity=(CapacityUse("limited", 2),))
    model = _single_candidate_model(
        _single_candidate(choice=capacity_choice),
        capacities=(CapacityLimit("limited", 1),),
    )
    adapter = ProductionSolverAdapter()
    cases: tuple[ProductionSolveConstraints, ...] = (
        ProductionSolveConstraints(required_item_ids=("missing",)),
        ProductionSolveConstraints(excluded_item_ids=("part",)),
        ProductionSolveConstraints(minimum_ergonomics_milli=2_000),
        ProductionSolveConstraints(minimum_recoil_percentage_milli=1),
        ProductionSolveConstraints(maximum_recoil_percentage_milli=-1),
    )
    for constraints in cases:
        result = adapter.solve_full(
            model,
            recoil_weight_milli=0,
            constraints=constraints,
            deadline=_deadline(),
            stop_token=StopToken(),
        )
        assert result.status is ProductionSolveStatus.INFEASIBLE
    with pytest.raises(ValueError, match="absent"):
        adapter.solve_full(
            model,
            recoil_weight_milli=0,
            constraints=ProductionSolveConstraints(locked_paths=("root/missing",)),
            deadline=_deadline(),
            stop_token=StopToken(),
        )


def test_projection_applies_disabled_and_profile_availability() -> None:
    catalog = _catalog(
        (
            _item("root", slots=(ProjectedSlot("slot", True, ("disabled", "locked"), ()),)),
            _item("disabled"),
            _item("locked"),
        ),
        disabled=("disabled",),
    )
    model = project_reachable_model(
        catalog,
        "root",
        (_procurement("disabled", 1), _procurement("locked", 1)),
        availability=(ItemAvailability("locked", False, "profile_locked"),),
    )
    assert {value.item_id: value.unavailable_reasons for value in model.candidates} == {
        "disabled": ("item_disabled",),
        "locked": ("profile_locked",),
    }
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert result.status is ProductionSolveStatus.INFEASIBLE
    unavailable_without_routes = project_reachable_model(
        catalog,
        "root",
        (),
        availability=(ItemAvailability("locked", False, "profile_locked"),),
    )
    assert unavailable_without_routes.procurement_complete is True


def test_owned_incremental_item_does_not_need_a_purchase_route_for_proof() -> None:
    catalog = _catalog(
        (
            _item("root", slots=(ProjectedSlot("slot", True, ("owned",), ()),)),
            _item("owned", ergonomics=1_000),
        )
    )
    model = project_reachable_model(
        catalog,
        "root",
        (),
        mode=LoadoutModelMode.INCREMENTAL,
        baseline_instances=(BaselineModelInstance("owned-instance", "root/slot", "owned", 10),),
    )
    result = ProductionSolverAdapter().solve_incremental(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=_deadline(),
        stop_token=StopToken(),
    )
    assert model.procurement_complete is True
    assert result.status is ProductionSolveStatus.OPTIMAL
    assert result.solution is not None and result.solution.purchase_cost_rub == 0


@pytest.mark.parametrize("item_graph", [True, False])
def test_purchase_restriction_preserves_owned_parent_but_checks_its_children(item_graph: bool) -> None:
    catalog = _catalog(
        (
            _item("root", slots=(ProjectedSlot("slot", True, ("owned",), ()),)),
            _item("owned", slots=(ProjectedSlot("child", True, ("new",), ()),)),
            _item("new"),
        )
    )
    owned = BaselineModelInstance("original", "root/slot", "owned", 12)
    blocked = ItemAvailability("owned", False, "profile_unavailable")

    def solve(
        *,
        disabled: tuple[str, ...] = (),
        excluded: tuple[str, ...] = (),
        availability: tuple[ItemAvailability, ...] = (blocked,),
    ) -> ProductionSolveStatus:
        model = project_reachable_model(
            replace(catalog, disabled_item_ids=disabled),
            "root",
            (_procurement("new", 7),),
            mode=LoadoutModelMode.INCREMENTAL,
            baseline_instances=(owned,),
            availability=availability,
            item_graph=item_graph,
        )
        result = ProductionSolverAdapter().solve_incremental(
            model,
            recoil_weight_milli=0,
            constraints=ProductionSolveConstraints(locked_paths=("root/slot",), excluded_item_ids=excluded),
            deadline=_deadline(),
            stop_token=StopToken(),
        )
        if result.solution is not None:
            assert result.solution.retained_baseline_instance_ids == ("original",)
            assert result.solution.removed_recovery_net_rub == 0
            assert result.solution.purchase_cost_rub == result.solution.net_cost_rub == 7
            assert len(result.solution.procurement_batches) == 1
        return result.status

    assert solve() is ProductionSolveStatus.OPTIMAL
    assert solve(disabled=("owned",)) is ProductionSolveStatus.INFEASIBLE
    assert solve(excluded=("owned",)) is ProductionSolveStatus.INFEASIBLE
    assert solve(availability=(blocked, ItemAvailability("new", False, "profile_unavailable"))) is (
        ProductionSolveStatus.INFEASIBLE
    )


def test_projection_limits_and_route_capacity_fail_closed() -> None:
    catalog = _catalog(
        (
            _item(
                "root",
                slots=(
                    ProjectedSlot("a", True, ("a",), ()),
                    ProjectedSlot("b", True, ("b",), ()),
                ),
            ),
            _item("a"),
            _item("b"),
        )
    )
    slot_limited = project_reachable_model(
        catalog,
        "root",
        (_procurement("a", 1), _procurement("b", 1)),
        limits=ProjectionLimits(max_slots=1),
    )
    candidate_limited = project_reachable_model(
        catalog,
        "root",
        (_procurement("a", 1), _procurement("b", 1)),
        limits=ProjectionLimits(max_candidates=1),
    )
    assert slot_limited.candidate_complete is False and "model_slot_limit" in slot_limited.incomplete_reasons
    assert candidate_limited.candidate_complete is False
    assert "model_candidate_limit" in candidate_limited.incomplete_reasons

    capacity_procurement = ProjectedItemProcurement(
        "a",
        (_route_choice("a", 1, capacity=(CapacityUse("missing", 1),)),),
        True,
    )
    with pytest.raises(ModelProjectionError) as missing_limit:
        project_reachable_model(catalog, "root", (capacity_procurement, _procurement("b", 1)))
    assert missing_limit.value.code == "capacity_limit_missing"


def test_projection_input_validation_has_stable_codes() -> None:
    catalog = _catalog((_item("root", slots=(ProjectedSlot("optional", False, (), ()),)),))
    incomplete_catalog = replace(
        catalog,
        capabilities=(ProjectionCapability("slot_filters", False, "missing"),),
    )
    baseline = BaselineModelInstance("id", "root/x", "x", 0)
    cases: tuple[tuple[tuple[Any, ...], dict[str, Any], str], ...] = (
        ((cast(LoadoutCatalogProjection, object()), "root", ()), {}, "catalog_projection_invalid"),
        ((catalog, "root", ()), {"mode": cast(LoadoutModelMode, "full")}, "model_mode_invalid"),
        ((catalog, "root", ()), {"limits": cast(ProjectionLimits, object())}, "projection_limits_invalid"),
        ((incomplete_catalog, "root", ()), {}, "catalog_capability_missing"),
        ((catalog, "missing", ()), {}, "root_item_missing"),
        ((_catalog((_item("root"),)), "root", ()), {}, "root_not_weapon"),
        ((catalog, "root", ()), {"baseline_instances": (baseline,)}, "baseline_forbidden"),
        (
            (replace(catalog, disabled_item_ids=("root",)), "root", ()),
            {},
            "root_item_disabled",
        ),
        (
            (catalog, "root", (ProjectedItemProcurement("x", (), True),) * 2),
            {},
            "procurement_duplicate",
        ),
        (
            (catalog, "root", ()),
            {"availability": (ItemAvailability("x", False, "locked"),) * 2},
            "availability_duplicate",
        ),
        (
            (catalog, "root", ()),
            {
                "mode": LoadoutModelMode.INCREMENTAL,
                "baseline_instances": (baseline, replace(baseline, instance_id="id-2")),
            },
            "baseline_identity_duplicate",
        ),
        (
            (catalog, "root", ()),
            {"capacity_limits": (CapacityLimit("same", 1), CapacityLimit("same", 2))},
            "capacity_limit_duplicate",
        ),
    )
    for args, kwargs, code in cases:
        with pytest.raises(ModelProjectionError) as error:
            cast(Any, project_reachable_model)(*args, **kwargs)
        assert error.value.code == code


def test_model_value_validation_rejects_ambiguous_or_invalid_facts() -> None:
    valid = _route_choice("item", 1)
    constructors = (
        lambda: ProcurementChoice("c", "b", cast(ProcurementSourceKind, "route"), "s", "i", 1),
        lambda: replace(valid, sensitivity_only=cast(bool, 1)),
        lambda: replace(valid, batch_cost_rub=None),
        lambda: replace(valid, missing_price_reason="reason"),
        lambda: replace(valid, capacity_usage=cast(tuple[CapacityUse, ...], [])),
        lambda: replace(valid, capacity_usage=(CapacityUse("same", 1), CapacityUse("same", 2))),
        lambda: ProjectedItemProcurement("item", cast(tuple[ProcurementChoice, ...], []), True),
        lambda: ProjectedItemProcurement("item", (), cast(bool, 1)),
        lambda: ProjectedItemProcurement("item", (valid, valid), True),
        lambda: ItemAvailability("item", cast(bool, 1)),
        lambda: ItemAvailability("item", True, "reason"),
        lambda: ItemAvailability("item", False),
        lambda: ParentSlotRule("root", cast(bool, 1), ("item",)),
        lambda: replace(_single_candidate(), available=cast(bool, 1)),
        lambda: replace(_single_candidate(), reuse_instance_id="reuse"),
        lambda: replace(
            _single_candidate(),
            procurement_choices=(_route_choice("item", 1), _route_choice("item", 1)),
        ),
        lambda: ProductionModelSlot("root/x", "root", "x", (), ("candidate",)),
        lambda: ProjectionLimits(max_depth=0),
    )
    for constructor in constructors:
        with pytest.raises(ModelProjectionError):
            constructor()


def test_solver_port_value_validation_and_wrong_mode_are_rejected() -> None:
    with pytest.raises(ValueError):
        ProductionSolveConstraints(budget_max_rub=-1)
    with pytest.raises(ValueError):
        ProductionSolveConstraints(minimum_recoil_percentage_milli=1, maximum_recoil_percentage_milli=0)
    with pytest.raises(ValueError):
        ProductionSolveConstraints(required_item_ids=("same",), excluded_item_ids=("same",))
    with pytest.raises(ValueError):
        SensitivitySolvePoint(-1, None)
    with pytest.raises(ValueError):
        SensitivitySolvePoint(0, -1)
    with pytest.raises(ValueError):
        SensitivitySolvePoint(0, None, cast(bool, 1))
    with pytest.raises(ValueError):
        ProductionSolveConstraints(allow_unpriced=cast(bool, 1))
    with pytest.raises(ValueError):
        ProductionSolveConstraints(required_item_ids=cast(tuple[str, ...], []))
    with pytest.raises(ValueError):
        ProductionSolveConstraints(required_item_ids=(" ",))
    with pytest.raises(ValueError):
        ProductionSolveConstraints(required_item_ids=("same", "same"))

    adapter = ProductionSolverAdapter()
    with pytest.raises(ValueError, match="full model"):
        adapter.solve_full(
            replace(_golden_model(), mode=LoadoutModelMode.INCREMENTAL),
            recoil_weight_milli=0,
            constraints=ProductionSolveConstraints(),
            deadline=_deadline(),
            stop_token=StopToken(),
        )
    with pytest.raises(ValueError, match="sensitivity-only"):
        adapter.solve_full(
            _golden_model(),
            recoil_weight_milli=0,
            constraints=ProductionSolveConstraints(allow_joint_preset=True),
            deadline=_deadline(),
            stop_token=StopToken(),
        )
    with pytest.raises(ValueError, match="incremental model"):
        adapter.solve_incremental(
            _golden_model(),
            recoil_weight_milli=0,
            constraints=ProductionSolveConstraints(),
            deadline=_deadline(),
            stop_token=StopToken(),
        )
    with pytest.raises(ValueError, match="sensitivity-only"):
        adapter.solve_incremental(
            replace(_golden_model(), mode=LoadoutModelMode.INCREMENTAL),
            recoil_weight_milli=0,
            constraints=ProductionSolveConstraints(allow_joint_preset=True),
            deadline=_deadline(),
            stop_token=StopToken(),
        )
    with pytest.raises(ValueError, match="wrong type"):
        cast(Any, adapter._solve)(object(), 0, ProductionSolveConstraints(), _deadline(), StopToken(), None)
    with pytest.raises(ValueError):
        cast(Any, adapter._solve)(_golden_model(), -1, ProductionSolveConstraints(), _deadline(), StopToken(), None)
    with pytest.raises(ValueError, match="constraints"):
        cast(Any, adapter._solve)(_golden_model(), 0, object(), _deadline(), StopToken(), None)
    with pytest.raises(ValueError, match="execution-control"):
        cast(Any, adapter._solve)(_golden_model(), 0, ProductionSolveConstraints(), object(), StopToken(), None)


def test_projection_marks_missing_incomplete_and_unpriced_routes_separately() -> None:
    catalog = _catalog(
        (
            _item(
                "root",
                slots=(
                    ProjectedSlot("missing", False, ("missing",), ()),
                    ProjectedSlot("truncated", False, ("truncated",), ()),
                    ProjectedSlot("unpriced", False, ("unpriced",), ()),
                ),
            ),
            _item("missing"),
            _item("truncated"),
            _item("unpriced"),
        )
    )
    model = project_reachable_model(
        catalog,
        "root",
        (
            ProjectedItemProcurement("truncated", (_route_choice("truncated", 1),), False, ("frontier_limit",)),
            ProjectedItemProcurement("unpriced", (_route_choice("unpriced", None),), True),
        ),
    )
    assert model.procurement_complete is False
    assert set(model.incomplete_reasons) == {
        "procurement_missing:missing",
        "procurement_routes_incomplete:truncated",
        "procurement:truncated:frontier_limit",
        "procurement_price_incomplete:unpriced",
    }


def test_shared_batch_facts_must_be_identical() -> None:
    catalog = _catalog(
        (
            _item(
                "root",
                slots=(ProjectedSlot("a", True, ("a",), ()), ProjectedSlot("b", True, ("b",), ())),
            ),
            _item("a"),
            _item("b"),
        )
    )
    a = replace(_route_choice("a", 1), batch_id="shared", supplied_instance_id="a")
    b = replace(_route_choice("b", 2), batch_id="shared", supplied_instance_id="b")
    with pytest.raises(ModelProjectionError) as error:
        project_reachable_model(
            catalog,
            "root",
            (ProjectedItemProcurement("a", (a,), True), ProjectedItemProcurement("b", (b,), True)),
        )
    assert error.value.code == "procurement_batch_inconsistent"
