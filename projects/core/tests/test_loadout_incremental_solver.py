from __future__ import annotations

from dataclasses import replace
from typing import cast

import pytest
from oracle_loadout_incremental_solver import (
    MAX_INCREMENTAL_COMPLETE_ASSIGNMENTS,
    BaselineInstance,
    IncrementalCandidate,
    IncrementalRouteCapacity,
    IncrementalSlot,
    IncrementalSolveError,
    IncrementalSolveRequest,
    IncrementalSolveStatus,
    solve_incremental,
)


def _baseline(instance_id: str, path: str, item_id: str, recovery: int | None) -> BaselineInstance:
    return BaselineInstance(instance_id, path, item_id, recovery)


def _reuse(candidate_id: str, path: str, baseline: BaselineInstance, *, ergo: int = 0) -> IncrementalCandidate:
    return IncrementalCandidate(
        candidate_id=candidate_id,
        path=path,
        item_id=baseline.item_id,
        ergonomics_milli=ergo,
        recoil_percentage_milli=0,
        reuse_instance_id=baseline.instance_id,
    )


def _buy(
    candidate_id: str,
    path: str,
    item_id: str,
    cost: int | None,
    *,
    ergo: int = 0,
    route_id: str | None = None,
    route_units: int = 1,
) -> IncrementalCandidate:
    return IncrementalCandidate(
        candidate_id=candidate_id,
        path=path,
        item_id=item_id,
        ergonomics_milli=ergo,
        recoil_percentage_milli=0,
        purchase_cost_rub=cost,
        missing_price_reason=None if cost is not None else "route_price_missing",
        route_id=route_id or f"route:{candidate_id}",
        route_units=route_units,
        procurement_source_kind="route",
    )


def _golden_request(budget: int, *, locked_paths: tuple[str, ...] = ()) -> IncrementalSolveRequest:
    stock = _baseline("base-stock", "root/stock", "stock-old", 20_000)
    grip = _baseline("base-grip", "root/grip", "grip-old", 10_000)
    scope = _baseline("base-scope", "root/scope", "scope-kept", 15_000)
    adapter = _baseline("base-adapter", "root/adapter", "adapter-missing-quote", None)
    candidates = (
        _buy("new-stock", "root/stock", "stock-new", 60_000, ergo=10_000),
        _reuse("keep-scope", "root/scope", scope, ergo=1_000),
        _buy("new-laser", "root/handguard/laser", "laser-new", 30_000, ergo=5_000),
    )
    return IncrementalSolveRequest(
        root_item_id="weapon",
        root_ergonomics_milli=0,
        root_recoil_percentage_milli=0,
        recoil_weight_milli=0,
        baseline_instances=(stock, grip, scope, adapter),
        slots=(
            IncrementalSlot("root/stock", ("new-stock",)),
            IncrementalSlot("root/scope", ("keep-scope",)),
            IncrementalSlot("root/handguard/laser", ("new-laser",)),
        ),
        candidates=candidates,
        locked_paths=locked_paths,
        budget_max_rub=budget,
    )


def test_golden_net_budget_is_exact_and_one_ruble_less_is_infeasible() -> None:
    exact = solve_incremental(_golden_request(60_000))
    under = solve_incremental(_golden_request(59_999))

    assert exact.status is IncrementalSolveStatus.OPTIMAL
    assert exact.incremental_purchase_rub == 90_000
    assert exact.removed_recovery_net_rub == 30_000
    assert exact.net_upgrade_rub == 60_000
    assert exact.retained_baseline_instance_ids == ("base-scope",)
    assert exact.removed_baseline_instance_ids == ("base-adapter", "base-grip", "base-stock")
    assert exact.warnings == ("missing_recovery_quote:base-adapter",)
    assert under.status is IncrementalSolveStatus.INFEASIBLE


def test_locked_path_and_locked_subtree_are_hard_constraints() -> None:
    locked_replaced = solve_incremental(_golden_request(100_000, locked_paths=("root/stock",)))
    parent = _baseline("parent", "root/mount", "mount", 1_000)
    child = _baseline("child", "root/mount/optic", "optic", 2_000)
    subtree = solve_incremental(
        IncrementalSolveRequest(
            root_item_id="weapon",
            root_ergonomics_milli=0,
            root_recoil_percentage_milli=0,
            recoil_weight_milli=0,
            baseline_instances=(parent, child),
            slots=(IncrementalSlot("root/mount", ("keep-parent",)),),
            candidates=(_reuse("keep-parent", "root/mount", parent),),
            locked_subtree_paths=("root/mount",),
        )
    )

    assert locked_replaced.status is IncrementalSolveStatus.INFEASIBLE
    assert locked_replaced.diagnostics == ("locked_constraint_infeasible:root/stock",)
    assert subtree.status is IncrementalSolveStatus.INFEASIBLE
    assert subtree.diagnostics == ("locked_constraint_infeasible:root/mount/optic",)


def test_duplicate_baseline_item_instances_keep_instance_identity() -> None:
    first = _baseline("dup-a", "root/left", "same-item", 4_000)
    second = _baseline("dup-b", "root/right", "same-item", 7_000)
    result = solve_incremental(
        IncrementalSolveRequest(
            root_item_id="weapon",
            root_ergonomics_milli=0,
            root_recoil_percentage_milli=0,
            recoil_weight_milli=0,
            baseline_instances=(second, first),
            slots=(IncrementalSlot("root/left", ("reuse-a",)),),
            candidates=(_reuse("reuse-a", "root/left", first),),
        )
    )

    assert result.status is IncrementalSolveStatus.OPTIMAL
    assert result.retained_baseline_instance_ids == ("dup-a",)
    assert result.removed_baseline_instance_ids == ("dup-b",)
    assert result.removed_recovery_net_rub == 7_000
    assert result.net_upgrade_rub == -7_000


def test_performance_is_primary_and_shared_capacity_is_hard() -> None:
    candidates = (
        _buy("left-shared", "root/left", "left-best", 90, ergo=10, route_id="limited"),
        _buy("left-local", "root/left", "left-ok", 1, ergo=8),
        _buy("right-shared", "root/right", "right-best", 90, ergo=10, route_id="limited"),
        _buy("right-local", "root/right", "right-ok", 1, ergo=7),
    )
    result = solve_incremental(
        IncrementalSolveRequest(
            root_item_id="weapon",
            root_ergonomics_milli=0,
            root_recoil_percentage_milli=0,
            recoil_weight_milli=0,
            baseline_instances=(),
            slots=(
                IncrementalSlot("root/left", ("left-local", "left-shared")),
                IncrementalSlot("root/right", ("right-local", "right-shared")),
            ),
            candidates=candidates,
            route_capacities=(IncrementalRouteCapacity("limited", 1),),
            budget_max_rub=100,
        )
    )

    assert result.status is IncrementalSolveStatus.OPTIMAL
    assert result.score_milli == 18
    assert result.selected_candidate_ids == ("left-local", "right-shared")
    assert result.incremental_purchase_rub == 91
    assert result.capacity_usage == (("limited", 1, 1),)


def test_higher_performance_wins_even_when_lower_performance_is_much_cheaper() -> None:
    result = solve_incremental(
        IncrementalSolveRequest(
            root_item_id="weapon",
            root_ergonomics_milli=0,
            root_recoil_percentage_milli=0,
            recoil_weight_milli=0,
            baseline_instances=(),
            slots=(IncrementalSlot("root/mod", ("cheap", "best")),),
            candidates=(
                _buy("cheap", "root/mod", "cheap-item", 1, ergo=99),
                _buy("best", "root/mod", "best-item", 100, ergo=100),
            ),
            budget_max_rub=100,
        )
    )

    assert result.status is IncrementalSolveStatus.OPTIMAL
    assert result.selected_candidate_ids == ("best",)
    assert result.incremental_purchase_rub == 100


def test_negative_net_cost_is_not_clamped() -> None:
    old = _baseline("old", "root/old", "old", 30)
    result = solve_incremental(
        IncrementalSolveRequest(
            root_item_id="weapon",
            root_ergonomics_milli=0,
            root_recoil_percentage_milli=0,
            recoil_weight_milli=0,
            baseline_instances=(old,),
            slots=(IncrementalSlot("root/new", ("new",)),),
            candidates=(_buy("new", "root/new", "new", 10),),
            budget_max_rub=0,
        )
    )

    assert result.status is IncrementalSolveStatus.OPTIMAL
    assert result.net_upgrade_rub == -20


def test_missing_purchase_price_is_not_zero_cost_budget_evidence() -> None:
    request = IncrementalSolveRequest(
        root_item_id="weapon",
        root_ergonomics_milli=0,
        root_recoil_percentage_milli=0,
        recoil_weight_milli=0,
        baseline_instances=(),
        slots=(IncrementalSlot("root/mod", ("unknown",)),),
        candidates=(_buy("unknown", "root/mod", "unknown", None, ergo=100),),
        budget_max_rub=0,
    )

    budgeted = solve_incremental(request)
    unbudgeted = solve_incremental(replace(request, budget_max_rub=None))

    assert budgeted.status is IncrementalSolveStatus.INFEASIBLE
    assert unbudgeted.status is IncrementalSolveStatus.OPTIMAL
    assert unbudgeted.unpriced_purchase_count == 1
    assert unbudgeted.incremental_purchase_rub is None
    assert unbudgeted.net_upgrade_rub is None
    assert unbudgeted.known_net_upgrade_rub == 0


def test_score_ties_prefer_fewer_unpriced_then_lower_net_then_structure() -> None:
    old = _baseline("old", "root/old", "old", 10)
    candidates = (
        _buy("z-unpriced", "root/mod", "u", None, ergo=100),
        _buy("z-costly", "root/mod", "c", 60, ergo=100),
        _buy("a-cheap", "root/mod", "a", 50, ergo=100),
        _buy("b-cheap", "root/mod", "b", 50, ergo=100),
    )
    result = solve_incremental(
        IncrementalSolveRequest(
            root_item_id="weapon",
            root_ergonomics_milli=0,
            root_recoil_percentage_milli=0,
            recoil_weight_milli=0,
            baseline_instances=(old,),
            slots=(IncrementalSlot("root/mod", tuple(row.candidate_id for row in candidates)),),
            candidates=candidates,
        )
    )

    assert result.selected_candidate_ids == ("a-cheap",)
    assert result.net_upgrade_rub == 40


def test_shuffled_input_has_identical_stable_solution() -> None:
    request = _golden_request(60_000)
    shuffled = replace(
        request,
        baseline_instances=tuple(reversed(request.baseline_instances)),
        slots=tuple(reversed(request.slots)),
        candidates=tuple(reversed(request.candidates)),
    )

    assert solve_incremental(shuffled) == solve_incremental(request)


def test_attribute_fact_and_conflict_are_hard_constraints() -> None:
    left = _buy("left", "root/left", "left", 1, ergo=3)
    right = replace(_buy("right", "root/right", "right", 1, ergo=3), conflicting_item_ids=("left",))
    request = IncrementalSolveRequest(
        root_item_id="weapon",
        root_ergonomics_milli=0,
        root_recoil_percentage_milli=0,
        recoil_weight_milli=0,
        baseline_instances=(),
        slots=(IncrementalSlot("root/left", ("left",)), IncrementalSlot("root/right", ("right",))),
        candidates=(left, right),
        minimum_ergonomics_milli=6,
    )

    assert solve_incremental(request).status is IncrementalSolveStatus.INFEASIBLE


def test_joint_preset_source_and_over_bound_graph_fail_closed() -> None:
    preset_source = replace(_buy("preset", "root/mod", "mod", 1), procurement_source_kind="default_preset")
    with pytest.raises(IncrementalSolveError, match="ordinary incremental") as preset_error:
        solve_incremental(
            IncrementalSolveRequest(
                root_item_id="weapon",
                root_ergonomics_milli=0,
                root_recoil_percentage_milli=0,
                recoil_weight_milli=0,
                baseline_instances=(),
                slots=(IncrementalSlot("root/mod", ("preset",)),),
                candidates=(preset_source,),
            )
        )
    assert preset_error.value.code == "joint_preset_source_forbidden"

    candidates_by_slot = tuple(
        _buy(f"c{index}-{slot_index}", f"root/s{slot_index}", f"item{index}-{slot_index}", index + 1)
        for slot_index in range(4)
        for index in range(18)
    )
    slots = tuple(
        IncrementalSlot(f"root/s{slot_index}", tuple(f"c{index}-{slot_index}" for index in range(18)), required=False)
        for slot_index in range(4)
    )
    assert MAX_INCREMENTAL_COMPLETE_ASSIGNMENTS < 19**4
    with pytest.raises(IncrementalSolveError, match="bounded oracle") as bound_error:
        solve_incremental(
            IncrementalSolveRequest(
                root_item_id="weapon",
                root_ergonomics_milli=0,
                root_recoil_percentage_milli=0,
                recoil_weight_milli=0,
                baseline_instances=(),
                slots=slots,
                candidates=candidates_by_slot,
            )
        )
    assert bound_error.value.code == "search_bound_exceeded"


def test_optional_unavailable_and_inactive_conditional_slots_are_skipped() -> None:
    parent_off = _buy("parent-off", "root/mount", "mount-off", 1, ergo=10)
    parent_on = _buy("parent-on", "root/mount", "mount-on", 1)
    child = _buy("child", "root/mount/optic", "optic", 1, ergo=1)
    unavailable = replace(_buy("unavailable", "root/optional", "optional", 1), available=False)

    result = solve_incremental(
        IncrementalSolveRequest(
            root_item_id="weapon",
            root_ergonomics_milli=0,
            root_recoil_percentage_milli=0,
            recoil_weight_milli=0,
            baseline_instances=(),
            slots=(
                IncrementalSlot("root/mount", ("parent-off", "parent-on")),
                IncrementalSlot(
                    "root/mount/optic",
                    ("child",),
                    active_when_candidate_id="parent-on",
                    active_when_path="root/mount",
                ),
                IncrementalSlot("root/optional", ("unavailable",), required=False),
            ),
            candidates=(parent_off, parent_on, child, unavailable),
        )
    )

    assert result.status is IncrementalSolveStatus.OPTIMAL
    assert result.selected_candidate_ids == ("parent-off",)
    assert result.evaluated_complete_assignments == 2


def test_invalid_incremental_request_shapes_fail_with_stable_codes() -> None:
    buy = _buy("buy", "root/mod", "mod", 1)
    slot = IncrementalSlot("root/mod", ("buy",))
    base = IncrementalSolveRequest("weapon", 0, 0, 0, (), (slot,), (buy,))
    duplicate_baseline = _baseline("same", "root/old", "old", 0)
    cases = (
        (replace(base, recoil_weight_milli=-1), "recoil_weight_invalid"),
        (
            replace(base, baseline_instances=(duplicate_baseline, duplicate_baseline)),
            "baseline_identity_duplicate",
        ),
        (replace(base, candidates=(buy, buy)), "candidate_duplicate"),
        (replace(base, slots=(slot, slot)), "slot_duplicate"),
        (replace(base, slots=(IncrementalSlot("root/mod", ()),)), "slot_candidates_invalid"),
        (replace(base, slots=(IncrementalSlot("root/mod", ("missing",)),)), "slot_candidate_missing"),
        (replace(base, slots=(IncrementalSlot("root/other", ("buy",)),)), "candidate_path_mismatch"),
        (
            replace(base, slots=(replace(slot, required=cast(bool, 1)),)),
            "slot_required_invalid",
        ),
        (
            replace(
                base,
                route_capacities=(IncrementalRouteCapacity("route:buy", 1),) * 2,
            ),
            "route_capacity_duplicate",
        ),
        (
            replace(base, minimum_recoil_percentage_milli=1, maximum_recoil_percentage_milli=0),
            "attribute_bounds_invalid",
        ),
        (
            replace(base, candidates=(replace(buy, available=cast(bool, 1)),)),
            "candidate_availability_invalid",
        ),
        (
            replace(base, candidates=(replace(buy, procurement_source_kind=None),)),
            "procurement_source_invalid",
        ),
        (
            replace(base, candidates=(replace(buy, route_id=None),)),
            "route_missing",
        ),
        (
            replace(base, candidates=(replace(buy, conflicting_item_ids=("missing",)),)),
            "candidate_conflict_orphan",
        ),
    )

    with pytest.raises(IncrementalSolveError) as wrong_type:
        solve_incremental(cast(IncrementalSolveRequest, object()))
    assert wrong_type.value.code == "request_invalid"

    for request, expected_code in cases:
        with pytest.raises(IncrementalSolveError) as error:
            solve_incremental(request)
        assert error.value.code == expected_code
