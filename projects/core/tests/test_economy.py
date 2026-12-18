from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, cast

import pytest

from tarkov_optimizer_cli.economy import (
    MAX_RUB,
    BarterOffer,
    BarterRequirement,
    EconomyGraph,
    FleaQuote,
    PlayerProfile,
    RouteCandidate,
    TraderCashOffer,
    ceil_batches,
    resolve_acquisition,
    select_routes,
    validate_request_quantity,
    validate_rub,
)

GOLDEN_DIR = Path(__file__).parents[3] / "docs" / "development" / "golden"


def _golden(name: str) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads((GOLDEN_DIR / name).read_text(encoding="utf-8")))


def _candidate(
    kind: str,
    cost: int | None,
    complete: bool,
    *,
    available: bool = True,
    route_id: str | None = None,
    reason: str | None = None,
) -> RouteCandidate:
    return RouteCandidate(
        kind=kind,  # type: ignore[arg-type]
        route_id=route_id or f"{kind}:fixture",
        output_item_id="fixture-item",
        requested_count=1,
        output_count=1,
        transaction_count=1,
        produced_count=1,
        surplus_count=0,
        cost_rub=cost,
        complete=complete,
        available=available,
        missing_reasons=(reason,) if reason else (),
    )


def test_minimal_golden_keeps_identical_item_prices_isolated_by_mode() -> None:
    fixture = _golden("m2-catalog-economy-minimal.json")
    actual: dict[str, int | None] = {}

    for snapshot in fixture["economy"]:
        quote = snapshot["quotes"][0]
        graph = EconomyGraph(
            snapshot["mode"],
            flea_quotes=(
                FleaQuote(snapshot["mode"], quote["itemId"], f"flea:{snapshot['mode']}", quote["unitPriceRUB"]),
            ),
        )
        actual[snapshot["mode"]] = resolve_acquisition(graph, quote["itemId"], 1).best.cost_rub

    assert actual == fixture["expected"]["modePricesRUB"]


def test_route_selection_golden_cases() -> None:
    fixture = _golden("m2-route-selection.json")

    for case in fixture["cases"]:
        routes = tuple(
            _candidate(
                row["kind"],
                row["totalCostRUB"],
                row["complete"],
                available=row.get("available", True),
                reason=row.get("missingReason"),
            )
            for row in case["routes"]
        )
        result = select_routes(routes)
        assert result.best.kind == case["expected"]["selectedKind"], case["name"]
        assert result.best.cost_rub == case["expected"]["totalCostRUB"], case["name"]
        if "alternativeKinds" in case["expected"]:
            assert [candidate.kind for candidate in result.alternatives] == case["expected"]["alternativeKinds"]


def test_recursive_resolver_preserves_lowest_representative_of_each_route_kind() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(
            FleaQuote("pve", "target", "flea:target", 62_000),
            FleaQuote("pve", "input", "flea:input", 60_000),
        ),
        trader_cash_offers=(TraderCashOffer("pve", "target", "trader:target", "trader", 65_000),),
        barters=(BarterOffer("pve", "target", "barter:target", "trader", 1, (BarterRequirement("input", 1),)),),
    )

    result = resolve_acquisition(graph, "target", 1)

    assert result.best.kind == "barter"
    assert result.best.cost_rub == 60_000
    assert [route.kind for route in result.alternatives] == ["flea", "trader_cash"]


def test_global_disabled_policy_blocks_target_and_recursive_input() -> None:
    target_disabled = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "target", "flea:target", 10),),
        disabled_item_ids=frozenset({"target"}),
    )
    target_result = resolve_acquisition(target_disabled, "target", 1)
    assert target_result.best.cost_rub is None
    assert target_result.best.missing_reasons == ("globally_disabled",)

    input_disabled = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 10),),
        barters=(
            BarterOffer(
                "pve",
                "target",
                "barter:target",
                "trader",
                1,
                (BarterRequirement("input", 1),),
            ),
        ),
        disabled_item_ids=frozenset({"input"}),
    )
    input_result = resolve_acquisition(input_disabled, "target", 1)
    assert input_result.best.cost_rub is None
    assert "globally_disabled" in input_result.best.missing_reasons


def test_barter_batch_rounding_uses_indivisible_transactions() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 10_000),),
        barters=(
            BarterOffer(
                "pve",
                "target",
                "barter:target",
                "trader",
                2,
                (BarterRequirement("input", 3),),
            ),
        ),
    )

    result = resolve_acquisition(graph, "target", 3)

    assert ceil_batches(3, 2) == 2
    assert result.best.transaction_count == 2
    assert result.best.produced_count == 4
    assert result.best.surplus_count == 1
    assert result.best.inputs[0].requested_count == 6
    assert result.best.cost_rub == 60_000


def test_missing_leaf_golden_is_not_zero_or_eligible() -> None:
    case = _golden("m2-route-boundaries.json")["cases"][0]
    requirements = case["routes"][0]["requirements"]
    graph = EconomyGraph(
        case["mode"],
        flea_quotes=tuple(
            FleaQuote(
                case["mode"],
                requirement["itemId"],
                f"flea:{requirement['itemId']}",
                requirement["unitPriceRUB"],
                requirement.get("missingReason"),
            )
            for requirement in requirements
        ),
        barters=(
            BarterOffer(
                case["mode"],
                case["request"]["itemId"],
                "barter:parent",
                "trader",
                1,
                tuple(BarterRequirement(requirement["itemId"], 1) for requirement in requirements),
            ),
        ),
    )

    result = resolve_acquisition(graph, case["request"]["itemId"], case["request"]["quantity"])

    assert result.best.complete is case["expected"]["complete"]
    assert result.best.cost_rub is case["expected"]["totalCostRUB"]
    barter = next(candidate for candidate in result.diagnostics if candidate.kind == "barter")
    assert "quote_unavailable" in barter.missing_reasons
    assert barter.eligible_for_minimum is case["expected"]["eligibleForMinimum"]


def test_cycle_golden_is_bounded_and_preserves_exact_path() -> None:
    case = _golden("m2-route-boundaries.json")["cases"][1]
    graph = EconomyGraph(
        case["mode"],
        barters=tuple(
            BarterOffer(
                case["mode"],
                row["itemId"],
                f"barter:{row['itemId']}",
                "trader",
                row["outputQuantity"],
                tuple(BarterRequirement(req["itemId"], req["quantity"]) for req in row["requirements"]),
            )
            for row in case["barters"]
        ),
    )

    result = resolve_acquisition(graph, case["request"]["itemId"], case["request"]["quantity"], max_depth=3)
    barter = next(candidate for candidate in result.diagnostics if candidate.kind == "barter")

    assert result.best.cost_rub is None
    assert "cycle_detected" in result.best.missing_reasons
    assert list(barter.cycle_path) == case["expected"]["cyclePath"]


def test_cycle_diagnostic_does_not_hide_independent_cash_exit() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "a", "flea:a", 50),),
        barters=(
            BarterOffer("pve", "a", "barter:a", "trader", 1, (BarterRequirement("b", 1),)),
            BarterOffer("pve", "b", "barter:b", "trader", 1, (BarterRequirement("a", 1),)),
        ),
    )

    result = resolve_acquisition(graph, "a", 1, max_depth=2)

    assert result.best.kind == "flea"
    assert result.best.cost_rub == 50
    assert any("cycle_detected" in candidate.missing_reasons for candidate in result.diagnostics)


def _shared_limit_graph(*, include_flea: bool = False) -> EconomyGraph:
    flea = (FleaQuote("pve", "limited", "flea:limited", 20),) if include_flea else ()
    return EconomyGraph(
        "pve",
        flea_quotes=flea,
        trader_cash_offers=(TraderCashOffer("pve", "limited", "trader:limited", "trader", 10, buy_limit=1),),
        barters=(
            BarterOffer("pve", "branch-a", "barter:branch-a", "trader", 1, (BarterRequirement("limited", 1),)),
            BarterOffer("pve", "branch-b", "barter:branch-b", "trader", 1, (BarterRequirement("limited", 1),)),
            BarterOffer(
                "pve",
                "root",
                "barter:root",
                "trader",
                1,
                (BarterRequirement("branch-a", 1), BarterRequirement("branch-b", 1)),
            ),
        ),
    )


def test_default_depth_allows_only_the_initial_barter() -> None:
    graph = _shared_limit_graph(include_flea=True)
    assert resolve_acquisition(graph, "branch-a", 1).best.cost_rub == 10
    assert resolve_acquisition(graph, "root", 1).best.cost_rub is None
    assert resolve_acquisition(graph, "root", 1, max_depth=2).best.cost_rub == 30
    with pytest.raises(ValueError, match="max_depth"):
        resolve_acquisition(graph, "root", 1, max_depth=4)


def test_shared_buy_limit_golden_combines_sibling_capacity_usage() -> None:
    result = resolve_acquisition(_shared_limit_graph(), "root", 1, max_depth=2)

    assert result.best.complete is False
    assert result.best.cost_rub is None
    assert "shared_limit_exceeded" in result.best.missing_reasons
    root = next(candidate for candidate in result.diagnostics if candidate.route_id == "barter:root")
    assert dict(root.capacity_usage) == {"trader:limited": 2}


def test_frontier_keeps_costlier_unlimited_plan_for_shared_capacity_feasibility() -> None:
    result = resolve_acquisition(_shared_limit_graph(include_flea=True), "root", 1, max_depth=2)

    assert result.best.cost_rub == 30
    assert dict(result.best.capacity_usage) == {"trader:limited": 1}
    assert sorted(child.cost_rub for child in result.best.inputs if child.cost_rub is not None) == [10, 20]


def test_mixed_policy_uses_limited_trader_quantity_then_flea_remainder() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "item", "flea:item", 100),),
        trader_cash_offers=(TraderCashOffer("pve", "item", "trader:item", "trader", 50, buy_limit=2),),
    )

    selection = resolve_acquisition(graph, "item", 5, source_policy="mixed")

    assert selection.best.kind == "mixed"
    assert selection.best.cost_rub == 400
    assert selection.best.capacity_usage == (("trader:item", 2),)
    assert [(child.kind, child.requested_count) for child in selection.best.inputs] == [
        ("trader_cash", 2),
        ("flea", 3),
    ]


def test_candidate_cap_preserves_feasible_result_but_marks_optimality_not_proven() -> None:
    quotes = tuple(FleaQuote("pve", "item", f"flea:{index:02d}", 100 + index) for index in range(13))

    selection = resolve_acquisition(EconomyGraph("pve", flea_quotes=quotes), "item", 1)

    assert selection.best.cost_rub == 100
    assert selection.optimality == "not_proven"
    assert len(selection.alternatives) <= 8


def test_mixed_policy_combines_multiple_limited_cash_offers() -> None:
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(
            TraderCashOffer("pve", "item", "trader:cheap", "trader-a", 10, buy_limit=1),
            TraderCashOffer("pve", "item", "trader:second", "trader-b", 20, buy_limit=1),
        ),
    )

    selection = resolve_acquisition(graph, "item", 2)

    assert selection.best.kind == "mixed"
    assert selection.best.cost_rub == 30
    assert selection.best.capacity_usage == (("trader:cheap", 1), ("trader:second", 1))
    assert [child.route_id for child in selection.best.inputs] == ["trader:cheap", "trader:second"]


def test_mixed_policy_combines_barter_then_flea_without_reusing_limits() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(
            FleaQuote("pve", "input", "flea:input", 5),
            FleaQuote("pve", "item", "flea:item", 20),
        ),
        barters=(
            BarterOffer(
                "pve",
                "item",
                "barter:item",
                "trader",
                1,
                (BarterRequirement("input", 1),),
                buy_limit=1,
            ),
        ),
    )

    selection = resolve_acquisition(graph, "item", 2)

    assert selection.best.kind == "mixed"
    assert selection.best.cost_rub == 25
    assert selection.best.capacity_usage == (("barter:item", 1),)
    assert [child.kind for child in selection.best.inputs] == ["barter", "flea"]


def test_mixed_policy_enumerates_partial_multi_output_barter_batches() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(
            FleaQuote("pve", "input", "flea:input", 10),
            FleaQuote("pve", "item", "flea:item", 4),
        ),
        barters=(
            BarterOffer(
                "pve",
                "item",
                "barter:item",
                "trader",
                3,
                (BarterRequirement("input", 1),),
            ),
        ),
    )

    selection = resolve_acquisition(graph, "item", 5, source_policy="mixed")

    assert selection.best.kind == "mixed"
    assert selection.best.cost_rub == 18
    assert [(child.kind, child.transaction_count, child.produced_count) for child in selection.best.inputs] == [
        ("barter", 1, 3),
        ("flea", 2, 2),
    ]


def test_mixed_policy_combines_barter_then_unlimited_cash() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 5),),
        trader_cash_offers=(TraderCashOffer("pve", "item", "trader:item", "trader-b", 20),),
        barters=(
            BarterOffer(
                "pve",
                "item",
                "barter:item",
                "trader-a",
                1,
                (BarterRequirement("input", 1),),
                buy_limit=1,
            ),
        ),
    )

    selection = resolve_acquisition(graph, "item", 2)

    assert selection.best.kind == "mixed"
    assert selection.best.cost_rub == 25
    assert [child.kind for child in selection.best.inputs] == ["barter", "trader_cash"]


def test_mixed_policy_combines_limited_cash_then_barter() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 30),),
        trader_cash_offers=(TraderCashOffer("pve", "item", "trader:item", "trader-a", 10, buy_limit=1),),
        barters=(
            BarterOffer(
                "pve",
                "item",
                "barter:item",
                "trader-b",
                1,
                (BarterRequirement("input", 1),),
            ),
        ),
    )

    selection = resolve_acquisition(graph, "item", 2)

    assert selection.best.kind == "mixed"
    assert selection.best.cost_rub == 40
    assert [child.kind for child in selection.best.inputs] == ["trader_cash", "barter"]


def test_profile_and_mode_isolation_golden() -> None:
    case = _golden("m2-route-boundaries.json")["cases"][3]
    results: dict[str, tuple[bool, int | None, tuple[str, ...]]] = {}
    for mode, profile_data in case["profiles"].items():
        offer = TraderCashOffer(
            mode,
            case["itemId"],
            f"trader:{mode}",
            "trader",
            case["route"]["unitPriceRUB"],
            required_trader_level=case["route"]["requiredTraderLevel"],
        )
        profile = PlayerProfile(mode, trader_levels=(("trader", profile_data["traderLevel"]),))
        route = resolve_acquisition(
            EconomyGraph(mode, trader_cash_offers=(offer,)), case["itemId"], 1, player_profile=profile
        )
        candidate = route.best if route.best.kind != "unavailable" else route.diagnostics[0]
        results[mode] = (candidate.available, route.best.cost_rub, candidate.missing_reasons)

    assert results["pve"][:2] == (True, 5_000)
    assert results["pvp"][0] is False
    assert results["pvp"][1] is None
    assert "trader_level_locked" in results["pvp"][2]


def test_ignore_unlocks_bypasses_player_level_task_and_edition_only() -> None:
    offer = TraderCashOffer(
        "pve",
        "item",
        "trader:item",
        "trader",
        100,
        required_trader_level=4,
        task_unlock_id="task",
        allowed_editions=("edge",),
    )
    profile = PlayerProfile(
        "pve",
        trader_levels=(("trader", 1),),
        incomplete_task_ids=frozenset(("task",)),
        edition="standard",
    )
    graph = EconomyGraph("pve", trader_cash_offers=(offer,))

    player = resolve_acquisition(graph, "item", 1, player_profile=profile)
    theoretical = resolve_acquisition(
        graph,
        "item",
        1,
        player_profile=profile,
        availability_mode="ignore_unlocks",
    )

    assert set(player.best.missing_reasons) == {"edition_locked", "task_locked", "trader_level_locked"}
    assert theoretical.best.cost_rub == 100


def test_empty_profile_is_intentionally_theoretical_and_no_flea_always_blocks() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "item", "flea:item", 10, min_player_level=15, no_flea=True),),
        trader_cash_offers=(TraderCashOffer("pve", "item", "trader:item", "trader", 20, required_trader_level=4),),
    )

    result = resolve_acquisition(graph, "item", 1, availability_mode="ignore_unlocks")

    assert result.best.kind == "trader_cash"
    assert any("no_flea" in route.missing_reasons for route in result.diagnostics)


def test_trader_policy_propagates_to_recursive_inputs() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 10),),
        barters=(BarterOffer("pve", "target", "barter:target", "trader", 1, (BarterRequirement("input", 1),)),),
    )

    mixed = resolve_acquisition(graph, "target", 1)
    trader_only = resolve_acquisition(graph, "target", 1, source_policy="trader")

    assert mixed.best.cost_rub == 10
    assert trader_only.best.cost_rub is None
    assert "route_unavailable" in trader_only.best.missing_reasons


def test_equal_cost_ties_use_route_kind_then_stable_route_id() -> None:
    candidates = (
        _candidate("flea", 100, True, route_id="a-flea"),
        _candidate("trader_cash", 100, True, route_id="z-trader"),
        _candidate("trader_cash", 100, True, route_id="a-trader"),
    )

    result = select_routes(candidates)

    assert result.best.route_id == "a-trader"
    assert [candidate.route_id for candidate in result.alternatives] == ["z-trader", "a-flea"]


def test_duplicate_barter_inputs_are_merged_before_recursion() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 10),),
        barters=(
            BarterOffer(
                "pve",
                "target",
                "barter:target",
                "trader",
                2,
                (BarterRequirement("input", 1), BarterRequirement("input", 1)),
            ),
        ),
    )

    result = resolve_acquisition(graph, "target", 3)

    assert len(result.best.inputs) == 1
    assert result.best.inputs[0].requested_count == 4
    assert result.best.cost_rub == 40


@pytest.mark.parametrize("value", [-1, MAX_RUB + 1, True, 1.5, "10", None])
def test_rub_validation_rejects_non_exact_or_out_of_range_values(value: object) -> None:
    with pytest.raises(ValueError):
        validate_rub(value)


@pytest.mark.parametrize("value", [0, 10_001, True, 1.0, "1", None])
def test_request_quantity_validation_rejects_invalid_boundaries(value: object) -> None:
    with pytest.raises(ValueError):
        validate_request_quantity(value)


def test_zero_rub_is_valid_but_missing_price_requires_a_reason() -> None:
    assert validate_rub(0) == 0
    assert FleaQuote("pve", "item", "flea:item", 0).unit_price_rub == 0
    with pytest.raises(ValueError, match="requires a missing_reason"):
        FleaQuote("pve", "item", "flea:item", None)
    with pytest.raises(ValueError, match="mutually exclusive"):
        FleaQuote("pve", "item", "flea:item", 1, "unexpected")


def test_cash_limit_shortfall_is_not_selected_as_a_complete_available_route() -> None:
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(TraderCashOffer("pve", "item", "trader:item", "trader", 10, buy_limit=1),),
    )

    result = resolve_acquisition(graph, "item", 2)

    assert result.best.cost_rub is None
    assert "capacity_insufficient" in result.best.missing_reasons
    assert result.diagnostics[0].cost_rub == 20


def test_amount_multiplication_fails_closed_on_int64_overflow() -> None:
    graph = EconomyGraph("pve", flea_quotes=(FleaQuote("pve", "item", "flea:item", MAX_RUB),))

    with pytest.raises(ValueError, match="signed 64-bit"):
        resolve_acquisition(graph, "item", 2)


def test_graph_and_profile_reject_cross_mode_reuse() -> None:
    with pytest.raises(ValueError, match="cross-mode"):
        EconomyGraph("pve", flea_quotes=(FleaQuote("pvp", "item", "flea:item", 1),))

    graph = EconomyGraph("pve", flea_quotes=(FleaQuote("pve", "item", "flea:item", 1),))
    with pytest.raises(ValueError, match="profile mode"):
        resolve_acquisition(graph, "item", 1, player_profile=PlayerProfile("pvp"))


def test_domain_dtos_are_frozen_and_copy_mutable_sequences() -> None:
    quotes = [FleaQuote("pve", "item", "flea:item", 1)]
    graph = EconomyGraph("pve", flea_quotes=quotes)  # type: ignore[arg-type]
    quotes.clear()

    assert len(graph.flea_quotes) == 1
    with pytest.raises(FrozenInstanceError):
        graph.mode = "pvp"  # type: ignore[misc]


def test_invalid_enums_ids_depth_and_empty_selection_fail_explicitly() -> None:
    graph = EconomyGraph("pve")
    with pytest.raises(ValueError, match="source_policy"):
        resolve_acquisition(graph, "item", 1, source_policy="cash")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="availability_mode"):
        resolve_acquisition(graph, "item", 1, availability_mode="unknown")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_depth"):
        resolve_acquisition(graph, "item", 1, max_depth=6)
    with pytest.raises(ValueError, match="trimmed"):
        resolve_acquisition(graph, " item ", 1)
    with pytest.raises(ValueError, match="required"):
        select_routes(())


def test_depth_limit_is_diagnostic_while_cash_at_boundary_still_works() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 5),),
        barters=(BarterOffer("pve", "target", "barter:target", "trader", 1, (BarterRequirement("input", 1),)),),
    )

    result = resolve_acquisition(graph, "target", 1, max_depth=0)

    assert result.best.cost_rub is None
    assert "depth_limit_reached" in result.best.missing_reasons


def test_player_flea_availability_applies_permission_and_level() -> None:
    graph = EconomyGraph("pve", flea_quotes=(FleaQuote("pve", "item", "flea:item", 10, min_player_level=15),))
    profile = PlayerProfile("pve", level=14, allow_flea=False)

    result = resolve_acquisition(graph, "item", 1, player_profile=profile)

    assert set(result.best.missing_reasons) == {"flea_disabled", "flea_level_locked"}


def test_missing_trader_quote_remains_missing_without_becoming_locked() -> None:
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(TraderCashOffer("pve", "item", "trader:item", "trader", None, "quote_unavailable"),),
    )

    result = resolve_acquisition(graph, "item", 1)

    assert result.best.cost_rub is None
    assert result.diagnostics[0].available is True
    assert result.diagnostics[0].missing_reasons == ("quote_unavailable",)


def test_barter_own_limit_and_capacity_usage_are_enforced() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 10),),
        barters=(
            BarterOffer(
                "pve",
                "target",
                "barter:target",
                "trader",
                1,
                (BarterRequirement("input", 1),),
                buy_limit=1,
            ),
        ),
    )

    one = resolve_acquisition(graph, "target", 1)
    two = resolve_acquisition(graph, "target", 2)

    assert dict(one.best.capacity_usage) == {"barter:target": 1}
    assert "capacity_insufficient" in two.best.missing_reasons


def test_cheaper_candidate_dominates_costlier_candidate_with_equal_capacity() -> None:
    graph = EconomyGraph(
        "pve",
        flea_quotes=(
            FleaQuote("pve", "item", "flea:cheap", 10),
            FleaQuote("pve", "item", "flea:costly", 20),
        ),
    )

    result = resolve_acquisition(graph, "item", 1)

    assert result.best.route_id == "flea:cheap"
    assert result.alternatives == ()


def test_select_routes_can_infer_unavailable_identity_from_diagnostics() -> None:
    diagnostic = _candidate("flea", None, False, reason="quote_unavailable")

    result = select_routes((diagnostic,))

    assert result.best.output_item_id == "fixture-item"
    assert result.best.requested_count == 1


@pytest.mark.parametrize(
    ("factory", "message"),
    [
        (lambda: PlayerProfile("unknown"), "game mode"),  # type: ignore[arg-type]
        (lambda: PlayerProfile("pve", level=-1), "profile.level"),
        (lambda: PlayerProfile("pve", trader_levels=(("t", 1), ("t", 2))), "duplicate trader"),
        (lambda: PlayerProfile("pve", trader_levels=(("", 1),)), "profile.trader_id"),
        (lambda: PlayerProfile("pve", incomplete_task_ids=frozenset((" ",))), "incomplete_task_id"),
        (lambda: PlayerProfile("pve", allow_flea=1), "allow_flea"),  # type: ignore[arg-type]
        (lambda: PlayerProfile("pve", edition=" "), "profile.edition"),
        (lambda: FleaQuote("pve", "item", "flea:item", 1, no_flea=1), "no_flea"),  # type: ignore[arg-type]
        (
            lambda: TraderCashOffer("pve", "item", "trader:item", "trader", 1, allowed_editions=("edge", "edge")),
            "allowed_editions",
        ),
        (
            lambda: BarterOffer("pve", "item", "barter:item", "trader", 1, ()),
            "requirements",
        ),
        (
            lambda: BarterOffer(
                "pve",
                "item",
                "barter:item",
                "trader",
                1,
                (BarterRequirement("input", 1),),
                allowed_editions=("edge", "edge"),
            ),
            "allowed_editions",
        ),
    ],
)
def test_domain_input_dtos_fail_closed(factory: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        factory()


def test_barter_optional_unlock_fields_are_validated_and_canonicalized() -> None:
    offer = BarterOffer(
        "pve",
        "item",
        "barter:item",
        "trader",
        1,
        (BarterRequirement("input", 1),),
        required_trader_level=2,
        task_unlock_id="task",
        allowed_editions=("standard", "edge"),
        buy_limit=2,
    )

    assert offer.allowed_editions == ("edge", "standard")


@pytest.mark.parametrize(
    "candidate",
    [
        lambda: _candidate("unknown", 1, True),
        lambda: RouteCandidate("flea", "route", "item", 1, 1, 1, 1, 0, 1, 1, True),  # type: ignore[arg-type]
        lambda: RouteCandidate(
            "flea", "route", "item", 1, 1, 1, 1, 0, 1, True, True, capacity_usage=(("cap", 1), ("cap", 1))
        ),
        lambda: _candidate("flea", None, True),
    ],
)
def test_route_candidate_invariants_reject_ambiguous_states(candidate: Any) -> None:
    with pytest.raises(ValueError):
        candidate()


def test_route_type_maps_cash_offer_and_graph_rejects_duplicate_route_ids() -> None:
    cash = _candidate("trader_cash", 1, True)
    assert cash.route_type == "trader"
    assert _candidate("flea", 1, True).route_type == "flea"

    with pytest.raises(ValueError, match="unique"):
        EconomyGraph(
            "pve",
            flea_quotes=(FleaQuote("pve", "a", "same", 1), FleaQuote("pve", "b", "same", 2)),
        )


def test_barter_cost_sum_and_quantity_arithmetic_overflow_fail_closed() -> None:
    money_overflow = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "a", "flea:a", MAX_RUB), FleaQuote("pve", "b", "flea:b", 1)),
        barters=(
            BarterOffer(
                "pve",
                "target",
                "barter:target",
                "trader",
                1,
                (BarterRequirement("a", 1), BarterRequirement("b", 1)),
            ),
        ),
    )
    with pytest.raises(ValueError, match="signed 64-bit"):
        resolve_acquisition(money_overflow, "target", 1)

    multiply_overflow = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 1),),
        barters=(
            BarterOffer(
                "pve",
                "target",
                "barter:target",
                "trader",
                1,
                (BarterRequirement("input", 2_147_483_647),),
            ),
        ),
    )
    with pytest.raises(ValueError, match="signed 32-bit"):
        resolve_acquisition(multiply_overflow, "target", 2)

    sum_overflow = EconomyGraph(
        "pve",
        flea_quotes=(FleaQuote("pve", "input", "flea:input", 1),),
        barters=(
            BarterOffer(
                "pve",
                "target",
                "barter:target",
                "trader",
                1,
                (BarterRequirement("input", 2_147_483_647), BarterRequirement("input", 1)),
            ),
        ),
    )
    with pytest.raises(ValueError, match="signed 32-bit"):
        resolve_acquisition(sum_overflow, "target", 1)


def test_select_routes_validates_alternative_limit() -> None:
    with pytest.raises(ValueError, match="max_alternatives"):
        select_routes((_candidate("flea", 1, True),), max_alternatives=0)
