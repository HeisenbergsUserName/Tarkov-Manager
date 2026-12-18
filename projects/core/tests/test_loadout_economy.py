from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from tarkov_optimizer_cli.economy import (
    BarterOffer,
    BarterRequirement,
    EconomyGraph,
    FleaQuote,
    PlayerProfile,
    TraderCashOffer,
)
from tarkov_optimizer_cli.economy_evidence import (
    PublishedEconomyEvidence,
    PublishedFeeEvidence,
    PublishedTraderSellOffer,
)
from tarkov_optimizer_cli.economy_repository import ComputationContext, LoadedEconomy
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_economy import LoadoutEconomyProjection


def _context(*, mode: str = "pve", generation: str = "eco-1", profile: str | None = "profile-1") -> ComputationContext:
    return ComputationContext(6, mode, "catalog-1", generation, profile, "loadout-v1", ())  # type: ignore[arg-type]


def _evidence(
    *,
    mode: str = "pve",
    generation: str = "eco-1",
    catalog: str = "catalog-1",
    fees: tuple[PublishedFeeEvidence, ...] = (),
    sells: tuple[PublishedTraderSellOffer, ...] = (),
) -> PublishedEconomyEvidence:
    return PublishedEconomyEvidence(
        generation,
        catalog,
        mode,  # type: ignore[arg-type]
        "2026-09-28T00:00:00Z",
        fees,
        (),
        sells,
    )


def _profile(mode: str = "pve", *, trader_level: int = 1) -> PlayerProfile:
    return PlayerProfile(mode, trader_levels=(("mechanic", trader_level),))  # type: ignore[arg-type]


def _projection(
    graph: EconomyGraph,
    *,
    context: ComputationContext | None = None,
    profile: PlayerProfile | None = None,
    evidence: PublishedEconomyEvidence | None = None,
) -> LoadoutEconomyProjection:
    selected_context = context or _context(profile="profile-1" if profile is not None else None)
    return LoadoutEconomyProjection._from_parts_for_test(
        graph,
        selected_context,
        profile,
        evidence or _evidence(),
    )


def test_item_routes_preserve_player_and_theoretical_availability_and_capacity_identity() -> None:
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(
            TraderCashOffer(
                "pve",
                "part",
                "trader:limited",
                "mechanic",
                20_000,
                required_trader_level=3,
                buy_limit=1,
            ),
        ),
    )
    projected = _projection(graph, profile=_profile(trader_level=2)).project_item("part", 1)

    assert projected.player.best.cost_rub is None
    assert "trader_level_locked" in projected.player.best.missing_reasons
    assert projected.theoretical.best.cost_rub == 20_000
    assert projected.theoretical.best.available is True
    assert projected.capacity_identities == ("trader:limited",)
    assert projected.context_identity == _context().identity


def test_nested_routes_export_one_shared_capacity_identity_and_do_not_flatten_usage() -> None:
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(TraderCashOffer("pve", "limited", "trader:limited", "mechanic", 10, buy_limit=1),),
        barters=(
            BarterOffer("pve", "branch-a", "barter:a", "mechanic", 1, (BarterRequirement("limited", 1),)),
            BarterOffer("pve", "branch-b", "barter:b", "mechanic", 1, (BarterRequirement("limited", 1),)),
            BarterOffer(
                "pve",
                "root",
                "barter:root",
                "mechanic",
                1,
                (BarterRequirement("branch-a", 1), BarterRequirement("branch-b", 1)),
            ),
        ),
    )
    projected = _projection(graph).project_item("root", 1)
    diagnostic = next(route for route in projected.theoretical.diagnostics if route.route_id == "barter:root")

    assert diagnostic.cost_rub == 20
    assert diagnostic.available is False
    assert "shared_limit_exceeded" in diagnostic.missing_reasons
    assert diagnostic.capacity_usage == (("trader:limited", 2),)
    assert projected.capacity_identities == ("trader:limited",)


def test_missing_acquisition_price_stays_none_and_never_becomes_free() -> None:
    projected = _projection(EconomyGraph("pve")).project_item("unknown", 1)

    assert projected.player.best.cost_rub is None
    assert projected.theoretical.best.cost_rub is None
    assert projected.player.best.complete is False
    assert "route_unavailable" in projected.player.best.missing_reasons


def test_highest_legal_recovery_uses_real_offer_and_preserves_original_evidence() -> None:
    sells = (
        PublishedTraderSellOffer("low", "part", "prapor", 18_000, 180, "USD", True, None, None),
        PublishedTraderSellOffer("best", "part", "mechanic", 20_000, 140, "EUR", True, None, None),
        PublishedTraderSellOffer("illegal", "part", "fence", 99_000, 99_000, "RUB", False, None, "locked"),
        PublishedTraderSellOffer("missing", "part", "jaeger", None, None, "RUB", True, "missing", None),
    )
    recovery = _projection(EconomyGraph("pve"), evidence=_evidence(sells=sells)).project_recovery("part")

    assert recovery.unit_recovery_rub == 20_000
    assert recovery.selected_offer is sells[1]
    assert recovery.warnings == ()
    assert recovery.quote_available is True


def test_missing_recovery_contributes_zero_with_warning_but_does_not_create_a_quote() -> None:
    recovery = _projection(EconomyGraph("pve")).project_recovery("missing-part")

    assert recovery.unit_recovery_rub == 0
    assert recovery.selected_offer is None
    assert recovery.quote_available is False
    assert [(warning.code, warning.item_id, warning.budget_contribution_rub) for warning in recovery.warnings] == [
        ("missing_recovery_quote", "missing-part", 0)
    ]


def test_zero_recovery_quote_is_preserved_as_evidence_and_warned_as_abnormal() -> None:
    zero = PublishedTraderSellOffer("zero", "part", "fence", 0, 0, "RUB", True, None, None)
    recovery = _projection(EconomyGraph("pve"), evidence=_evidence(sells=(zero,))).project_recovery("part")

    assert recovery.selected_offer is zero
    assert recovery.unit_recovery_rub == 0
    assert recovery.quote_available is True
    assert [warning.code for warning in recovery.warnings] == ["zero_recovery_quote"]


def test_fee_projection_returns_only_matching_published_evidence_without_recalculation() -> None:
    exact = PublishedFeeEvidence("fee-exact", "part", 2, False, 10_000, 30_000, 1_234, None, 1)
    missing = PublishedFeeEvidence("fee-missing", "part", 2, True, 10_000, 60_000, None, "missing", 1)
    other_count = PublishedFeeEvidence("fee-one", "part", 1, False, 10_000, 30_000, 700, None, 1)
    other_item = PublishedFeeEvidence("fee-other", "other", 2, False, 1, 1, 1, None, 1)
    projection = _projection(EconomyGraph("pve"), evidence=_evidence(fees=(other_item, missing, other_count, exact)))

    assert projection.project_fee_evidence("part", count=2) == (exact, missing)
    assert projection.project_fee_evidence("part", count=3) == ()


@pytest.mark.parametrize(
    ("context", "graph", "profile", "evidence", "code"),
    [
        (_context(mode="pvp"), EconomyGraph("pve"), _profile("pvp"), _evidence(mode="pvp"), "economy_mode_mismatch"),
        (_context(), EconomyGraph("pve"), _profile(), _evidence(mode="pvp"), "economy_mode_mismatch"),
        (_context(), EconomyGraph("pve"), _profile(), _evidence(generation="eco-2"), "economy_generation_mismatch"),
        (_context(), EconomyGraph("pve"), _profile(), _evidence(catalog="catalog-2"), "economy_catalog_mismatch"),
        (_context(), EconomyGraph("pve"), _profile("pvp"), _evidence(), "profile_mode_mismatch"),
        (_context(profile="profile-1"), EconomyGraph("pve"), None, _evidence(), "profile_context_mismatch"),
        (_context(profile=None), EconomyGraph("pve"), _profile(), _evidence(), "profile_context_mismatch"),
    ],
)
def test_projection_fails_closed_on_mode_generation_catalog_and_profile_context_mismatch(
    context: ComputationContext,
    graph: EconomyGraph,
    profile: PlayerProfile | None,
    evidence: PublishedEconomyEvidence,
    code: str,
) -> None:
    with pytest.raises(AppError) as caught:
        LoadoutEconomyProjection._from_parts_for_test(graph, context, profile, evidence)
    assert caught.value.code == code


def test_projection_and_results_are_frozen_and_source_inputs_are_unchanged() -> None:
    graph = EconomyGraph("pve", flea_quotes=(FleaQuote("pve", "part", "flea:part", 25_000),))
    projection = _projection(graph)
    before = graph.flea_quotes
    item = projection.project_item("part", 1)

    with pytest.raises(FrozenInstanceError):
        item.context_identity = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        projection.context = replace(projection.context, economy_generation="changed")  # type: ignore[misc]
    assert graph.flea_quotes == before


def test_repository_bound_loaded_economy_is_the_preferred_projection_entry_point() -> None:
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(TraderCashOffer("pve", "part", "trader:part", "mechanic", 123),),
    )
    context = _context(profile=None)
    loaded = LoadedEconomy(graph, context, None, "2026-09-28T00:00:00Z")

    projection = LoadoutEconomyProjection.from_loaded(loaded, _evidence())

    assert projection.graph is graph
    assert projection.context is context
    assert projection.profile is None
    assert projection.project_item("part", 1).theoretical.best.cost_rub == 123


def test_repository_bound_entry_point_still_rejects_mismatched_evidence() -> None:
    loaded = LoadedEconomy(EconomyGraph("pve"), _context(profile=None), None, "2026-09-28T00:00:00Z")

    with pytest.raises(AppError) as caught:
        LoadoutEconomyProjection.from_loaded(loaded, _evidence(generation="eco-other"))

    assert caught.value.code == "economy_generation_mismatch"
