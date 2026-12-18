"""Read-only Economy/Profile projection for Loadout domains.

The projection validates one pinned computation context and delegates route,
availability, capacity, recovery, and fee semantics to existing public Economy
DTOs.  It does not query storage or invent missing monetary values.
"""

from __future__ import annotations

from dataclasses import dataclass

from .economy import (
    HARD_MAX_DEPTH,
    AvailabilityMode,
    EconomyGraph,
    PlayerProfile,
    RouteCandidate,
    RouteSelection,
    SourcePolicy,
    resolve_acquisition,
    validate_request_quantity,
)
from .economy_evidence import (
    PublishedEconomyEvidence,
    PublishedFeeEvidence,
    PublishedTraderSellOffer,
)
from .economy_repository import ComputationContext, LoadedEconomy
from .economy_sell import TraderSellOffer, calculate_trader_profit
from .errors import validation_error


@dataclass(frozen=True, slots=True)
class ProjectionWarning:
    code: str
    item_id: str
    budget_contribution_rub: int


@dataclass(frozen=True, slots=True)
class ItemRouteProjection:
    item_id: str
    quantity: int
    context_identity: str
    player: RouteSelection
    theoretical: RouteSelection
    capacity_identities: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RecoveryProjection:
    item_id: str
    unit_recovery_rub: int
    quote_available: bool
    selected_offer: PublishedTraderSellOffer | None
    warnings: tuple[ProjectionWarning, ...]


@dataclass(frozen=True, slots=True)
class LoadoutEconomyProjection:
    """A frozen, scope-checked view over one published Economy generation."""

    graph: EconomyGraph
    context: ComputationContext
    profile: PlayerProfile | None
    evidence: PublishedEconomyEvidence

    @classmethod
    def from_loaded(
        cls,
        loaded: LoadedEconomy,
        evidence: PublishedEconomyEvidence,
    ) -> LoadoutEconomyProjection:
        """Build from the repository's atomically bound graph/context/profile view.

        Application code should prefer this entry point so a graph cannot be
        accidentally paired with a context loaded from another generation.
        ``create`` remains available for independently constructed domain
        fixtures and still performs the same fail-closed checks.
        """
        return cls._from_parts_for_test(loaded.graph, loaded.context, loaded.profile, evidence)

    @classmethod
    def _from_parts_for_test(
        cls,
        graph: EconomyGraph,
        context: ComputationContext,
        profile: PlayerProfile | None,
        evidence: PublishedEconomyEvidence,
    ) -> LoadoutEconomyProjection:
        """Construct fixture parts explicitly; production code must use ``from_loaded``."""
        if graph.mode != context.mode:
            raise validation_error(
                "economy_mode_mismatch",
                "The Economy graph mode does not match the pinned computation context.",
                graphMode=graph.mode,
                contextMode=context.mode,
            )
        if evidence.mode != context.mode:
            raise validation_error(
                "economy_mode_mismatch",
                "The Economy evidence mode does not match the pinned computation context.",
                evidenceMode=evidence.mode,
                contextMode=context.mode,
            )
        if evidence.generation_id != context.economy_generation:
            raise validation_error(
                "economy_generation_mismatch",
                "The Economy evidence generation does not match the pinned computation context.",
                evidenceGeneration=evidence.generation_id,
                contextGeneration=context.economy_generation,
            )
        if evidence.catalog_revision_id != context.catalog_revision:
            raise validation_error(
                "economy_catalog_mismatch",
                "The Economy evidence Catalog revision does not match the pinned computation context.",
                evidenceCatalogRevision=evidence.catalog_revision_id,
                contextCatalogRevision=context.catalog_revision,
            )
        if (context.profile_revision is None) != (profile is None):
            raise validation_error(
                "profile_context_mismatch",
                "The pinned profile revision and projected PlayerProfile must either both exist or both be absent.",
                profileRevision=context.profile_revision,
                profileProvided=profile is not None,
            )
        if profile is not None and profile.mode != context.mode:
            raise validation_error(
                "profile_mode_mismatch",
                "The PlayerProfile mode does not match the pinned computation context.",
                profileMode=profile.mode,
                contextMode=context.mode,
            )
        return cls(graph, context, profile, evidence)

    def project_item(
        self,
        item_id: str,
        quantity: object,
        *,
        source_policy: SourcePolicy = "mixed",
        max_depth: int = 3,
        max_alternatives: int = 8,
    ) -> ItemRouteProjection:
        """Return both player-constrained and theoretical route candidates."""
        requested = validate_request_quantity(quantity)
        player = self._resolve(
            item_id,
            requested,
            source_policy=source_policy,
            availability_mode="player",
            max_depth=max_depth,
            max_alternatives=max_alternatives,
        )
        theoretical = self._resolve(
            item_id,
            requested,
            source_policy=source_policy,
            availability_mode="ignore_unlocks",
            max_depth=max_depth,
            max_alternatives=max_alternatives,
        )
        capacities = tuple(sorted(_capacity_identities(player, theoretical)))
        return ItemRouteProjection(
            item_id,
            requested,
            self.context.identity,
            player,
            theoretical,
            capacities,
        )

    def _resolve(
        self,
        item_id: str,
        quantity: int,
        *,
        source_policy: SourcePolicy,
        availability_mode: AvailabilityMode,
        max_depth: int,
        max_alternatives: int,
    ) -> RouteSelection:
        return resolve_acquisition(
            self.graph,
            item_id,
            quantity,
            source_policy=source_policy,
            availability_mode=availability_mode,
            player_profile=self.profile,
            max_depth=max_depth,
            max_alternatives=max_alternatives,
        )

    def project_recovery(self, item_id: str) -> RecoveryProjection:
        """Select the highest legal trader recovery, or conservatively contribute zero."""
        published = tuple(offer for offer in self.evidence.trader_sell_offers if offer.item_id == item_id)
        sale_offers = tuple(
            TraderSellOffer(
                offer.offer_id,
                offer.trader_id,
                offer.price_rub,
                offer.original_price,
                offer.currency,
                legal=offer.legal and offer.unavailable_reason is None,
                missing_reason=offer.missing_reason,
            )
            for offer in published
        )
        selected = calculate_trader_profit(sale_offers, quantity=1, acquisition_cost_rub=0).selected_offer
        if selected is None:
            warning = ProjectionWarning("missing_recovery_quote", item_id, 0)
            return RecoveryProjection(item_id, 0, False, None, (warning,))
        selected_published = next(offer for offer in published if offer.offer_id == selected.offer_id)
        value = selected.price_rub
        if value is None:  # calculate_trader_profit never selects an unpriced offer.
            raise RuntimeError("selected recovery quote unexpectedly has no price")
        warnings = (ProjectionWarning("zero_recovery_quote", item_id, 0),) if value == 0 else ()
        return RecoveryProjection(item_id, value, True, selected_published, warnings)

    def project_fee_evidence(self, item_id: str, *, count: object) -> tuple[PublishedFeeEvidence, ...]:
        """Return matching published fee rows verbatim; absence remains an empty tuple."""
        quantity = validate_request_quantity(count)
        return tuple(
            sorted(
                (fee for fee in self.evidence.fees if fee.item_id == item_id and fee.count == quantity),
                key=lambda fee: fee.fee_id,
            )
        )


def _capacity_identities(*selections: RouteSelection) -> set[str]:
    identities: set[str] = set()
    for selection in selections:
        routes = (selection.best, *selection.alternatives, *selection.diagnostics)
        for route in routes:
            _collect_route_capacity_ids(route, identities)
    return identities


def _collect_route_capacity_ids(route: RouteCandidate, identities: set[str]) -> None:
    identities.update(capacity_id for capacity_id, _ in route.capacity_usage)
    for child in route.inputs:
        _collect_route_capacity_ids(child, identities)


__all__ = [
    "HARD_MAX_DEPTH",
    "ItemRouteProjection",
    "LoadoutEconomyProjection",
    "ProjectionWarning",
    "RecoveryProjection",
]
