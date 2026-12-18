from __future__ import annotations

from dataclasses import replace

import pytest
from oracle_loadout_solver import (
    MAX_INT64,
    FromZeroRequest,
    LoadoutSolveError,
    RouteCapacity,
    SolverCandidate,
    SolverSlot,
    SolveStatus,
    solve_from_zero,
)


def _golden_request(*, budget: int | None = None) -> FromZeroRequest:
    return FromZeroRequest(
        "gun-root",
        50_000,
        0,
        3_000,
        (
            SolverSlot("root/optic", ("optic-basic", "optic-precision")),
            SolverSlot("root/muzzle", ("muzzle-brake", "suppressor-body")),
            SolverSlot(
                "root/muzzle/mount",
                ("suppressor-mount",),
                active_when_item_id="suppressor-body",
            ),
        ),
        (
            SolverCandidate("optic-basic", 30_000, -1_000, -1_000, "route-optic-basic"),
            SolverCandidate(
                "optic-precision",
                50_000,
                -2_000,
                -3_000,
                "route-shared",
                conflicting_item_ids=("suppressor-body",),
            ),
            SolverCandidate("muzzle-brake", 40_000, -2_000, -4_000, "route-brake"),
            SolverCandidate("suppressor-body", 60_000, -3_000, -5_000, "route-suppressor"),
            SolverCandidate("suppressor-mount", 10_000, -1_000, -1_000, "route-shared"),
        ),
        (RouteCapacity("route-shared", 1),),
        budget_max_rub=budget,
    )


def test_hand_calculated_small_graph_has_unique_optimal_tree() -> None:
    result = solve_from_zero(_golden_request())

    assert result.status is SolveStatus.OPTIMAL
    assert result.selected_item_ids == ("muzzle-brake", "optic-precision")
    assert result.complete_cost_rub == 90_000
    assert result.ergonomics_milli == 46_000
    assert result.recoil_percentage_milli == -7_000
    assert result.score_milli == 67_000
    assert result.optimal is True


def test_budget_boundary_is_hard_and_reoptimizes() -> None:
    exact = solve_from_zero(_golden_request(budget=90_000))
    one_less = solve_from_zero(_golden_request(budget=89_999))

    assert exact.selected_item_ids == ("muzzle-brake", "optic-precision")
    assert one_less.selected_item_ids == ("muzzle-brake", "optic-basic")
    assert one_less.complete_cost_rub == 70_000
    assert one_less.score_milli == 62_000


def test_required_child_conflict_and_shared_capacity_are_hard_constraints() -> None:
    request = _golden_request()
    without_mount_capacity = replace(request, route_capacities=(RouteCapacity("route-shared", 0),))
    disabled_brake = replace(request, disabled_item_ids=frozenset({"muzzle-brake"}))

    first = solve_from_zero(without_mount_capacity)
    second = solve_from_zero(disabled_brake)

    assert "optic-precision" not in first.selected_item_ids
    assert second.selected_item_ids == ("optic-basic", "suppressor-body", "suppressor-mount")
    assert second.complete_cost_rub == 100_000


def test_unavailable_candidates_and_final_attribute_bounds_can_make_request_infeasible() -> None:
    request = _golden_request()
    candidates = tuple(replace(candidate, available=False) for candidate in request.candidates)
    unavailable = solve_from_zero(replace(request, candidates=candidates))
    impossible_ergo = solve_from_zero(replace(request, minimum_ergonomics_milli=60_000))

    assert unavailable.status is SolveStatus.INFEASIBLE
    assert impossible_ergo.status is SolveStatus.INFEASIBLE
    assert unavailable.complete_cost_rub is None
    assert unavailable.optimal is True


def test_optional_slot_may_be_empty_and_ties_use_cost_then_stable_structure() -> None:
    request = FromZeroRequest(
        "gun",
        0,
        0,
        0,
        (SolverSlot("root/optional", ("z", "a"), required=False),),
        (
            SolverCandidate("z", 20, 1_000, 0, "z"),
            SolverCandidate("a", 10, 1_000, 0, "a"),
        ),
    )
    cheaper = solve_from_zero(request)
    stable = solve_from_zero(
        replace(
            request,
            candidates=(replace(request.candidates[0], cost_rub=10), request.candidates[1]),
        )
    )

    assert cheaper.selected_item_ids == ("a",)
    assert stable.selected_item_ids == ("a",)


def test_input_order_does_not_change_solution() -> None:
    original = _golden_request()
    reversed_request = replace(
        original,
        slots=tuple(reversed(original.slots)),
        candidates=tuple(reversed(original.candidates)),
        route_capacities=tuple(reversed(original.route_capacities)),
    )
    assert solve_from_zero(original) == solve_from_zero(reversed_request)


def test_conditional_child_slot_is_bound_to_its_parent_path_not_any_selected_item() -> None:
    request = FromZeroRequest(
        "gun",
        0,
        0,
        0,
        (
            SolverSlot("root/rail-left", ("adapter",), required=False),
            SolverSlot("root/rail-right", ("adapter",)),
            SolverSlot(
                "root/rail-left/mount",
                ("child",),
                active_when_item_id="adapter",
                active_when_path="root/rail-left",
            ),
        ),
        (
            SolverCandidate("adapter", 0, 0, 0, "adapter"),
            SolverCandidate("child", 0, 1000, 0, "child"),
        ),
    )

    result = solve_from_zero(request)

    assert result.status is SolveStatus.OPTIMAL
    assert result.selections == (("root/rail-right", "adapter"),)
    assert "child" not in result.selected_item_ids


@pytest.mark.parametrize(
    ("projected", "code"),
    [
        (replace(_golden_request(), recoil_weight_milli=-1), "recoil_weight_invalid"),
        (
            replace(_golden_request(), candidates=(*_golden_request().candidates, _golden_request().candidates[0])),
            "candidate_duplicate",
        ),
        (
            replace(_golden_request(), slots=(SolverSlot("root/x", ("missing",)),)),
            "slot_candidate_missing",
        ),
        (
            replace(
                _golden_request(),
                route_capacities=(RouteCapacity("same", 1), RouteCapacity("same", 2)),
            ),
            "route_capacity_duplicate",
        ),
        (
            replace(
                _golden_request(),
                slots=(
                    *_golden_request().slots,
                    SolverSlot(
                        "root/orphan/child",
                        ("optic-basic",),
                        active_when_item_id="optic-basic",
                        active_when_path="root/orphan",
                    ),
                ),
            ),
            "slot_parent_path_missing",
        ),
    ],
)
def test_invalid_projected_models_fail_closed(projected: FromZeroRequest, code: str) -> None:
    with pytest.raises(LoadoutSolveError) as error:
        solve_from_zero(projected)
    assert error.value.code == code


def test_score_scaling_and_integer_overflow_fail_explicitly() -> None:
    indivisible = replace(_golden_request(), root_recoil_percentage_milli=1, recoil_weight_milli=1)
    overflow = FromZeroRequest(
        "gun",
        MAX_INT64,
        0,
        0,
        (SolverSlot("root/x", ("x",)),),
        (SolverCandidate("x", 0, 1, 0, "route"),),
    )

    with pytest.raises(LoadoutSolveError) as scale:
        solve_from_zero(indivisible)
    assert scale.value.code == "score_scale_invalid"
    with pytest.raises(LoadoutSolveError) as boundary:
        solve_from_zero(overflow)
    assert boundary.value.code == "attribute_overflow"
