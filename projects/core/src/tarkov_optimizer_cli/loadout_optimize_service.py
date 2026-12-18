"""Application binding for from-zero production Loadout optimization."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from itertools import product
from types import MappingProxyType
from typing import cast

from tarkov_optimizer_cli.economy import EconomyGraph, RouteCandidate, RouteSelection
from tarkov_optimizer_cli.loadout_application import OperationBinding
from tarkov_optimizer_cli.loadout_economy import ItemRouteProjection
from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, ProgressSink, StopToken
from tarkov_optimizer_cli.loadout_model import (
    CapacityLimit,
    ItemAvailability,
    LoadoutModelMode,
    ModelProjectionError,
    ProcurementChoice,
    ProjectedItemProcurement,
    blocked_purchase_ids,
    procurement_from_route_selection,
    project_reachable_model,
    sight_items,
    without_sights,
)
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    CanonicalResult,
    FrozenJsonObject,
    JsonValue,
    LoadoutPortError,
    OperationModel,
    PortErrorCategory,
    RevalidationOutcome,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_procurement import ProcurementBatch, ProcurementNodeReference
from tarkov_optimizer_cli.loadout_requests import (
    LoadoutApplicationRequest,
    LoadoutCommand,
    OptimizeRequest,
    RootProcurementPolicy,
)
from tarkov_optimizer_cli.loadout_revalidation import (
    AttributeBound,
    BudgetBasis,
    FixedBatchProof,
    LoadoutRevalidationRequest,
    RevalidationDiagnostic,
    revalidate_fixed_loadout,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot, SnapshotCapabilityProfile
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_solver_integration import (
    ProductionApplicationSolverAdapter,
    ProductionOperationModel,
    ProductionSolveKind,
)
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints, ProductionSolverPort
from tarkov_optimizer_cli.loadout_tree import InstallationEdge, InstallationTree, build_installation_tree
from tarkov_optimizer_cli.loadout_validation import LoadoutCatalogProjection, validate_loadout_tree

_SUPPORTED_ATTRIBUTES = frozenset({"ergonomics", "recoil"})


@dataclass(frozen=True, slots=True)
class OptimizeOperationModel(ProductionOperationModel):
    """Production invocation plus the separately-owned root procurement decision."""

    root_procurement_policy: RootProcurementPolicy = RootProcurementPolicy.INCLUDE
    root_procurement: ProjectedItemProcurement | None = None
    root_known_unavailable: bool = False

    def __post_init__(self) -> None:
        super(OptimizeOperationModel, self).__post_init__()
        if not isinstance(self.root_procurement_policy, RootProcurementPolicy):
            raise ValueError("root_procurement_policy has the wrong type")
        if not isinstance(self.root_known_unavailable, bool):
            raise ValueError("root_known_unavailable must be a boolean")
        if self.root_procurement_policy is RootProcurementPolicy.OWNED:
            if self.root_procurement is not None or self.root_known_unavailable:
                raise ValueError("owned roots cannot carry procurement")
        elif not isinstance(self.root_procurement, ProjectedItemProcurement):
            raise ValueError("included roots require procurement")


@dataclass(frozen=True, slots=True)
class _MaterializedRouteBatch:
    batch_id: str
    item_id: str
    path: str
    supplied_instance_id: str
    source_id: str
    cost_rub: int | None
    capacity_usage: tuple[tuple[str, int], ...]
    proof_complete: bool
    projection: ItemRouteProjection


@dataclass(frozen=True, slots=True)
class _MaterializedOptimize:
    tree: InstallationTree
    batches: tuple[ProcurementBatch, ...]
    references: tuple[ProcurementNodeReference, ...]
    proofs: tuple[FixedBatchProof, ...]
    route_batches: tuple[_MaterializedRouteBatch, ...]
    storage: dict[str, object] | None
    summary: dict[str, object]


class OptimizeRequestValidator:
    """Validate only semantics that cannot be delegated to the typed DTOs."""

    def validate(self, request: LoadoutApplicationRequest) -> None:
        if not isinstance(request, OptimizeRequest):
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_optimize_request_required")
        if request.snapshot.capability_profile is not SnapshotCapabilityProfile.OPTIMIZATION:
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_optimize_capability_required")
        if request.specification.objective_version != "loadout-objective-v1":
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_objective_version_unsupported")
        if request.specification.constraints.allow_unpriced and request.output.requested:
            raise LoadoutPortError(
                PortErrorCategory.VALIDATION,
                "loadout_unpriced_persistence_unsupported",
            )
        for constraint in request.specification.constraints.attribute_constraints:
            if constraint.name not in _SUPPORTED_ATTRIBUTES:
                raise LoadoutPortError(
                    PortErrorCategory.VALIDATION,
                    "loadout_attribute_unsupported",
                    parameters=FrozenJsonObject.from_mapping({"attribute": constraint.name}),
                )


@dataclass(frozen=True, slots=True)
class PublicProcurementIndex:
    """Read-only public one-unit choices, built before any visitor request."""

    snapshot: FrozenLoadoutSnapshot
    rows: Mapping[str, ProjectedItemProcurement] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        snapshot = self.snapshot
        selector = snapshot.selector
        if (
            selector is None
            or selector.profile_id is not None
            or selector.profile_revision_id is not None
            or snapshot.economy.profile is not None
            or selector.parameters
            or snapshot.capability_profile is not SnapshotCapabilityProfile.OPTIMIZATION
        ):
            raise ValueError("public optimization snapshot required")
        keys = {
            child
            for item in snapshot.catalog.projection.items
            for slot in item.slots
            for child in slot.allowed_item_ids
        }
        rows, availability = _procurement_projection(snapshot, keys)
        if availability:
            raise ValueError("unexpected private availability in public projection")
        object.__setattr__(self, "rows", MappingProxyType({row.item_id: row for row in rows}))


class OptimizeModelBuilder:
    """Project a complete frozen reachable model and explicit route frontier."""

    def __init__(self, public: PublicProcurementIndex | None = None) -> None:
        self._public = public

    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
    ) -> OperationModel:
        if not isinstance(request, OptimizeRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_optimize_request_required")
        if snapshot.capability_profile is not SnapshotCapabilityProfile.OPTIMIZATION:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_optimize_snapshot_mismatch")
        specification = request.specification
        constraints = specification.constraints
        catalog = snapshot.catalog.projection
        if not constraints.allow_sights:
            catalog = without_sights(catalog)
        item_map = {row.item_id: row for row in catalog.items}
        excluded_from_categories = {
            row.item_id
            for row in catalog.items
            if set(row.filter_category_ids).intersection(constraints.excluded_category_ids)
        }
        excluded_items = tuple(sorted(set(constraints.excluded_item_ids) | excluded_from_categories))
        if set(constraints.required_item_ids).intersection(excluded_items):
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_required_excluded_conflict")
        try:
            catalog = _constrain_catalog(
                catalog, specification.root_item_id, constraints.required_item_ids, excluded_items
            )
            reachable = _reachable_item_ids(catalog, specification.root_item_id)
            required_rows = reachable - {specification.root_item_id}
            if self._public is None:
                procurement, availability = _procurement_projection(snapshot, required_rows)
            else:
                if self._public.snapshot is not snapshot or request.snapshot != snapshot.selector:
                    raise ValueError("public index snapshot mismatch")
                procurement = tuple(self._public.rows[key] for key in sorted(required_rows))
                availability = ()
            blocked_purchases = blocked_purchase_ids(snapshot.economy.graph)
            root_procurement = None
            root_known_unavailable = False
            if request.root_procurement_policy is RootProcurementPolicy.INCLUDE:
                projected_root = snapshot.economy.project_item(specification.root_item_id, 1)
                root_procurement = procurement_from_route_selection(
                    specification.root_item_id,
                    projected_root.player,
                    routes_complete=projected_root.player.optimality == "proven",
                )
                if not constraints.allow_unpriced and root_procurement.choices:
                    root_procurement = replace(
                        root_procurement, choices=tuple(c for c in root_procurement.choices if c.complete)
                    )
                    root_known_unavailable = root_procurement.routes_complete and not root_procurement.choices
                root_known_unavailable = (
                    root_known_unavailable
                    or (
                        specification.root_item_id in blocked_purchases
                        and root_procurement.routes_complete
                        and not root_procurement.choices
                    )
                    or (
                        snapshot.economy.profile is not None
                        and not _selection_available(projected_root.player)
                        and _selection_available(projected_root.theoretical)
                    )
                )
            production_model = project_reachable_model(
                catalog,
                specification.root_item_id,
                procurement,
                mode=LoadoutModelMode.FULL,
                item_graph=True,
                priced_only=not constraints.allow_unpriced,
                blocked_purchases=blocked_purchases,
                availability=availability,
                capacity_limits=_capacity_limits(snapshot.economy.graph),
            )
        except ModelProjectionError as error:
            category = (
                PortErrorCategory.VALIDATION
                if error.code in {"root_item_missing", "root_item_disabled", "root_not_weapon"}
                else PortErrorCategory.DATA_UNAVAILABLE
            )
            raise LoadoutPortError(category, f"loadout_{error.code}") from error

        root_categories = set(item_map[specification.root_item_id].filter_category_ids)
        candidate_items = {
            row.item_id for row in production_model.candidates if row.available and row.item_id not in excluded_items
        }
        category_groups = tuple(
            tuple(
                sorted(item_id for item_id in candidate_items if category_id in item_map[item_id].filter_category_ids)
            )
            for category_id in constraints.required_category_ids
            if category_id not in root_categories
        )
        minimum_ergonomics, maximum_ergonomics, minimum_recoil, maximum_recoil = _solver_attribute_constraints(request)
        production_constraints = ProductionSolveConstraints(
            budget_max_rub=constraints.budget_max_rub,
            minimum_ergonomics_milli=minimum_ergonomics,
            maximum_ergonomics_milli=maximum_ergonomics,
            minimum_recoil_percentage_milli=minimum_recoil,
            maximum_recoil_percentage_milli=maximum_recoil,
            required_item_ids=constraints.required_item_ids,
            excluded_item_ids=excluded_items,
            allow_unpriced=constraints.allow_unpriced,
            allow_joint_preset=False,
        )
        return OptimizeOperationModel(
            LoadoutCommand.OPTIMIZE,
            snapshot.context_identity,
            FrozenJsonObject.from_mapping(
                {
                    "requiredCategoryGroups": [list(group) for group in category_groups],
                    "projection": {
                        "candidateComplete": production_model.candidate_complete,
                        "procurementComplete": production_model.procurement_complete,
                        "reachableItemCount": len(reachable),
                    },
                    "rootProcurementPolicy": request.root_procurement_policy.value,
                }
            ),
            production_model,
            ProductionSolveKind.FULL,
            specification.recoil_weight_milli,
            production_constraints,
            None,
            request.root_procurement_policy,
            root_procurement,
            root_known_unavailable,
        )


class RequiredCategoryProductionSolverAdapter:
    """Enforce OR-within-category constraints by exact production-solver decomposition."""

    def __init__(self, solver: ProductionSolverPort) -> None:
        self._delegate = ProductionApplicationSolverAdapter(solver)
        self._native_groups = isinstance(solver, ProductionSolverAdapter)

    def solve(
        self,
        model: OperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        if not isinstance(model, OptimizeOperationModel):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_production_model_required")
        groups = _category_groups(model.payload.to_dict().get("requiredCategoryGroups"))
        if any(not group for group in groups):
            complete = (
                model.production_model.candidate_complete
                and model.production_model.procurement_complete
                and _root_frontier_complete(model)
            )
            return SolverOutcome(
                SolverStatus.INFEASIBLE if complete else SolverStatus.UNKNOWN,
                None,
                None,
                complete,
                model.production_model.candidate_complete,
                model.production_model.procurement_complete and _root_frontier_complete(model),
            )

        if self._native_groups:
            model = replace(model, constraints=replace(model.constraints, required_item_groups=groups))
            groups = ()

        root_choices = _root_choices(model)
        if not root_choices:
            return _root_unavailable_outcome(model)
        if not groups and root_choices == (None,):
            return _with_root_solution(
                model,
                None,
                self._delegate.solve(
                    model,
                    deadline=deadline,
                    stop_token=stop_token,
                    progress_sink=progress_sink,
                ),
            )

        outcomes: list[SolverOutcome] = []
        seen: set[tuple[tuple[str, ...], str | None]] = set()
        completed = True
        combinations = (
            _required_item_combinations(groups, model.constraints.required_item_ids)
            if groups
            else iter((model.constraints.required_item_ids,))
        )
        for required in combinations:
            for root_choice in root_choices:
                key = required, None if root_choice is None else root_choice.choice_id
                if key in seen:
                    continue
                seen.add(key)
                if stop_token.is_stop_requested() or deadline.is_expired():
                    completed = False
                    break
                invocation = _root_adjusted_invocation(model, required, root_choice)
                if invocation is None:
                    complete = (
                        model.production_model.candidate_complete
                        and model.production_model.procurement_complete
                        and _root_frontier_complete(model)
                    )
                    outcomes.append(
                        SolverOutcome(
                            SolverStatus.INFEASIBLE if complete else SolverStatus.UNKNOWN,
                            None,
                            None,
                            complete,
                            model.production_model.candidate_complete,
                            model.production_model.procurement_complete and _root_frontier_complete(model),
                            incomplete_reasons=() if complete else ("root_procurement_incomplete",),
                        )
                    )
                    continue
                outcome = self._delegate.solve(
                    invocation,
                    deadline=deadline,
                    stop_token=stop_token,
                    progress_sink=progress_sink,
                )
                outcome = _with_root_solution(model, root_choice, outcome)
                outcomes.append(outcome)
                if outcome.status is SolverStatus.CANCELLED:
                    return outcome
                if any(row.code == "search_cutoff_for_revalidation" for row in outcome.diagnostics):
                    completed = False
                    break
            if not completed:
                break
        return _combine_category_outcomes(outcomes, completed=completed)


@dataclass(frozen=True, slots=True, kw_only=True)
class _PriceBoundResult(CanonicalResult):
    """In-memory evidence scoped to the original request, snapshot and frozen solution.

    An edited result JSON or a status flag alone cannot attest to a solver check.
    """

    checked_request: OptimizeRequest
    checked_context: str
    checked_solution: FrozenJsonObject


class OptimizeCanonicalizer:
    """Build one canonical tree and unique procurement ledger from the solver candidate."""

    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        outcome: SolverOutcome,
    ) -> CanonicalResult:
        if not isinstance(request, OptimizeRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_optimize_request_required")
        proof = _proof_payload(outcome)
        if outcome.payload is None:
            return CanonicalResult(
                "from-zero-optimization",
                FrozenJsonObject.from_mapping({"feasible": False, "proof": proof, "storage": None}),
            )
        try:
            materialized = _materialize(request, snapshot, outcome.payload.to_dict())
        except (KeyError, TypeError, ValueError) as error:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_solution_projection_invalid") from error
        warnings = _string_tuple(outcome.payload.to_dict().get("warnings", []), "warnings")
        if materialized.storage is None and request.specification.constraints.budget_max_rub is not None:
            warnings = (*warnings, "unpriced_total_may_exceed_budget")
        canonical = CanonicalResult(
            "from-zero-optimization",
            FrozenJsonObject.from_mapping(
                {
                    "feasible": True,
                    "proof": proof,
                    "solution": outcome.payload.to_dict(),
                    "tree": materialized.summary,
                    "storage": materialized.storage,
                }
            ),
            warnings=warnings,
        )
        if (
            outcome.status is SolverStatus.OPTIMAL
            and outcome.procurement_complete
            and any(d.code == "price_gaps_proven_irrelevant" for d in outcome.diagnostics)
        ):
            return _PriceBoundResult(
                canonical.result_kind,
                canonical.payload,
                warnings=canonical.warnings,
                checked_request=request,
                checked_context=snapshot.context_identity,
                checked_solution=outcome.payload,
            )
        return canonical


class OptimizeRevalidator:
    """Independently rebuild and fully validate structure, routes, budget and attributes."""

    def __init__(self, public: PublicProcurementIndex | None = None) -> None:
        self._public = public

    def revalidate(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        result: CanonicalResult,
    ) -> RevalidationOutcome:
        if not isinstance(request, OptimizeRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_optimize_request_required")
        domain = result.payload.to_dict()
        if domain.get("feasible") is False:
            try:
                proof = _validated_proof(domain.get("proof"))
            except ValueError:
                proof = None
            valid = (
                set(domain) == {"feasible", "proof", "storage"}
                and domain.get("storage") is None
                and proof is not None
                and proof["status"] == SolverStatus.INFEASIBLE.value
                and proof["candidateComplete"] is True
                and proof["procurementComplete"] is True
            )
            diagnostics = () if valid else (ApplicationDiagnostic("loadout_infeasible_projection_invalid"),)
            return RevalidationOutcome(valid, snapshot.context_identity, diagnostics)
        solution = domain.get("solution")
        if not isinstance(solution, dict):
            return RevalidationOutcome(
                False,
                snapshot.context_identity,
                (ApplicationDiagnostic("loadout_solution_projection_missing"),),
            )
        try:
            materialized = _materialize(request, snapshot, solution)
            proof = _validated_proof(domain.get("proof"))
            rebuilt_model = OptimizeModelBuilder(self._public).build(request, snapshot)
            if not isinstance(rebuilt_model, OptimizeOperationModel):  # pragma: no cover - builder contract
                raise ValueError("rebuilt optimize model has the wrong type")
            extended_routes = request.root_procurement_policy is RootProcurementPolicy.INCLUDE or any(
                row.cost_rub is None for row in materialized.route_batches
            )
            if extended_routes:
                base_valid = True
                diagnostic_rows = list(_extended_revalidation_diagnostics(request, snapshot, materialized))
            else:
                revalidated = revalidate_fixed_loadout(
                    LoadoutRevalidationRequest(
                        materialized.tree,
                        snapshot.catalog.projection,
                        snapshot.economy,
                        snapshot.context,
                        snapshot.context,
                        BudgetBasis.FULL,
                        materialized.batches,
                        materialized.references,
                        materialized.proofs,
                        request.specification.constraints.budget_max_rub,
                        _attribute_bounds(request),
                    )
                )
                base_valid = revalidated.valid
                diagnostic_rows = list(_revalidation_diagnostics(revalidated.diagnostics))
        except (KeyError, TypeError, ValueError) as error:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_revalidation_projection_invalid") from error
        diagnostic_rows.extend(_constraint_diagnostics(request, snapshot.catalog.projection, materialized.tree))
        if domain.get("tree") != materialized.summary:
            diagnostic_rows.append(ApplicationDiagnostic("loadout_tree_projection_mismatch"))
        if domain.get("storage") != materialized.storage:
            diagnostic_rows.append(ApplicationDiagnostic("loadout_storage_projection_mismatch"))
        expected_candidate_complete = rebuilt_model.production_model.candidate_complete
        bounded = (
            isinstance(result, _PriceBoundResult)
            and result.checked_context == snapshot.context_identity
            and result.checked_request == request
            and result.checked_solution.to_dict() == solution
            and rebuilt_model.production_model.only_price_gaps
            and proof["status"] == SolverStatus.OPTIMAL.value
            and proof["bestBoundMicro"] == solution.get("scoreMicro")
            and solution.get("unpricedBatchCount") == 0
            and all(row.cost_rub is not None for row in materialized.route_batches)
        )
        expected_procurement_complete = _root_frontier_complete(rebuilt_model) and (
            rebuilt_model.production_model.procurement_complete or bounded
        )
        if proof["candidateComplete"] != expected_candidate_complete:
            diagnostic_rows.append(ApplicationDiagnostic("loadout_candidate_proof_projection_mismatch"))
        if proof["procurementComplete"] != expected_procurement_complete:
            diagnostic_rows.append(ApplicationDiagnostic("loadout_proof_projection_mismatch"))
        if proof["status"] not in {SolverStatus.OPTIMAL.value, SolverStatus.FEASIBLE.value}:
            diagnostic_rows.append(ApplicationDiagnostic("loadout_solution_proof_status_mismatch"))
        if proof["status"] == SolverStatus.FEASIBLE.value and proof["allStagesOptimal"] is True:
            diagnostic_rows.append(ApplicationDiagnostic("loadout_solution_proof_status_mismatch"))
        ordered = tuple(sorted(set(diagnostic_rows), key=lambda row: (row.code, repr(row.parameters.items))))
        return RevalidationOutcome(base_valid and not ordered, snapshot.context_identity, ordered)


def build_optimize_operation_binding(
    solver: ProductionSolverPort, *, public: PublicProcurementIndex | None = None
) -> OperationBinding:
    """Return the T20 optimize fragment consumed by the T23 composition root."""
    return OperationBinding(
        OptimizeRequestValidator(),
        OptimizeModelBuilder(public),
        RequiredCategoryProductionSolverAdapter(solver),
        OptimizeCanonicalizer(),
        OptimizeRevalidator(public),
    )


def _constrain_catalog(
    catalog: LoadoutCatalogProjection,
    root_item_id: str,
    required_item_ids: tuple[str, ...],
    excluded_item_ids: tuple[str, ...],
) -> LoadoutCatalogProjection:
    """Remove placements the hard item constraints already rule out."""
    required = set(required_item_ids) - {root_item_id}
    excluded = set(excluded_item_ids)
    if not required and not excluded:
        return catalog

    required_locations: Counter[str] = Counter()
    if required:
        reachable = _reachable_item_ids(catalog, root_item_id)
        required_locations.update(
            child_id
            for item in catalog.items
            if item.item_id in reachable
            for slot in item.slots
            for child_id in slot.allowed_item_ids
            if child_id in required and child_id not in slot.excluded_item_ids
        )

    items = []
    for item in catalog.items:
        slots = []
        for slot in item.slots:
            allowed = tuple(child_id for child_id in slot.allowed_item_ids if child_id not in excluded)
            if item.item_id == root_item_id:
                # A required part that occurs only in this root slot displaces its
                # siblings. Count nested alternatives before narrowing the slot.
                forced = tuple(
                    child_id
                    for child_id in allowed
                    if required_locations[child_id] == 1 and child_id not in slot.excluded_item_ids
                )
                if len(forced) == 1:
                    allowed = forced
            slots.append(slot if allowed == slot.allowed_item_ids else replace(slot, allowed_item_ids=allowed))
        projected_slots = tuple(slots)
        items.append(item if projected_slots == item.slots else replace(item, slots=projected_slots))
    return replace(catalog, items=tuple(items))


def _reachable_item_ids(catalog: LoadoutCatalogProjection, root_item_id: str) -> set[str]:
    item_map = {row.item_id: row for row in catalog.items}
    if root_item_id not in item_map:
        raise ModelProjectionError("root_item_missing", "root item is absent")
    reachable: set[str] = set()
    pending = [root_item_id]
    while pending:
        item_id = pending.pop()
        if item_id in reachable:
            continue
        reachable.add(item_id)
        item = item_map[item_id]
        for slot in item.slots:
            excluded = set(slot.excluded_item_ids)
            pending.extend(
                child_id
                for child_id in reversed(slot.allowed_item_ids)
                if child_id not in excluded and child_id in item_map
            )
    return reachable


def _procurement_projection(
    snapshot: FrozenLoadoutSnapshot,
    item_ids: set[str],
) -> tuple[tuple[ProjectedItemProcurement, ...], tuple[ItemAvailability, ...]]:
    procurement: list[ProjectedItemProcurement] = []
    availability: list[ItemAvailability] = []
    for item_id in sorted(item_ids):
        projected = snapshot.economy.project_item(item_id, 1)
        procurement.append(
            procurement_from_route_selection(
                item_id,
                projected.player,
                routes_complete=projected.player.optimality == "proven",
            )
        )
        if snapshot.economy.profile is not None:
            player_available = _selection_available(projected.player)
            theoretical_available = _selection_available(projected.theoretical)
            if not player_available and theoretical_available:
                reasons = sorted(
                    {reason for route in _selection_routes(projected.player) for reason in route.missing_reasons}
                )
                availability.append(ItemAvailability(item_id, False, reasons[0] if reasons else "profile_unavailable"))
    return tuple(procurement), tuple(availability)


def _capacity_limits(graph: EconomyGraph) -> tuple[CapacityLimit, ...]:
    limits: dict[str, int] = {}
    for row in graph.trader_cash_offers:
        if row.buy_limit is not None:
            limits[row.route_id] = row.buy_limit
    for barter in graph.barters:
        if barter.buy_limit is not None:
            limits[barter.route_id] = barter.buy_limit
    return tuple(CapacityLimit(capacity_id, maximum) for capacity_id, maximum in sorted(limits.items()))


def _selection_routes(selection: RouteSelection) -> tuple[RouteCandidate, ...]:
    return (selection.best, *selection.alternatives, *selection.diagnostics)


def _selection_available(selection: RouteSelection) -> bool:
    return any(route.available for route in _selection_routes(selection))


def _solver_attribute_constraints(request: OptimizeRequest) -> tuple[int | None, int | None, int | None, int | None]:
    minimum_ergonomics = maximum_ergonomics = minimum_recoil = maximum_recoil = None
    for row in request.specification.constraints.attribute_constraints:
        if row.name == "ergonomics":
            minimum_ergonomics = row.minimum_milli
            maximum_ergonomics = row.maximum_milli
        elif row.name == "recoil":
            minimum_recoil = row.minimum_milli
            maximum_recoil = row.maximum_milli
    return minimum_ergonomics, maximum_ergonomics, minimum_recoil, maximum_recoil


def _root_frontier_complete(model: OptimizeOperationModel) -> bool:
    if model.root_procurement_policy is RootProcurementPolicy.OWNED:
        return True
    projection = model.root_procurement
    if projection is None:  # pragma: no cover - guarded by OptimizeOperationModel
        return False
    return model.root_known_unavailable or (
        bool(projection.choices)
        and projection.routes_complete
        and all(choice.complete for choice in projection.choices)
    )


def _root_choices(model: OptimizeOperationModel) -> tuple[ProcurementChoice | None, ...]:
    if model.root_procurement_policy is RootProcurementPolicy.OWNED:
        return (None,)
    projection = model.root_procurement
    if projection is None:  # pragma: no cover - guarded by OptimizeOperationModel
        return ()
    return tuple(choice for choice in projection.choices if choice.complete or model.constraints.allow_unpriced)


def _root_unavailable_outcome(model: OptimizeOperationModel) -> SolverOutcome:
    frontier_complete = _root_frontier_complete(model)
    candidate_complete = model.production_model.candidate_complete
    procurement_complete = model.production_model.procurement_complete and frontier_complete
    proof_complete = candidate_complete and procurement_complete
    return SolverOutcome(
        SolverStatus.INFEASIBLE if proof_complete else SolverStatus.UNKNOWN,
        None,
        None,
        proof_complete,
        candidate_complete,
        procurement_complete,
        incomplete_reasons=() if proof_complete else ("root_procurement_incomplete",),
    )


def _root_adjusted_invocation(
    model: OptimizeOperationModel,
    required_item_ids: tuple[str, ...],
    choice: ProcurementChoice | None,
) -> OptimizeOperationModel | None:
    budget = model.constraints.budget_max_rub
    remaining_budget = budget
    capacity_limits = {row.capacity_id: row.maximum_units for row in model.production_model.capacity_limits}
    if choice is not None:
        if choice.batch_cost_rub is not None and budget is not None:
            if choice.batch_cost_rub > budget:
                return None
            remaining_budget = budget - choice.batch_cost_rub
        for usage in choice.capacity_usage:
            if usage.capacity_id not in capacity_limits:
                raise LoadoutPortError(
                    PortErrorCategory.DATA_UNAVAILABLE,
                    "loadout_root_capacity_limit_missing",
                    parameters=FrozenJsonObject.from_mapping({"capacityId": usage.capacity_id}),
                )
            remaining = capacity_limits[usage.capacity_id] - usage.units
            if remaining < 0:
                return None
            capacity_limits[usage.capacity_id] = remaining
    production_model = replace(
        model.production_model,
        capacity_limits=tuple(CapacityLimit(key, value) for key, value in sorted(capacity_limits.items())),
    )
    constraints = replace(
        model.constraints,
        budget_max_rub=remaining_budget,
        required_item_ids=required_item_ids,
    )
    return replace(model, production_model=production_model, constraints=constraints)


def _with_root_solution(
    model: OptimizeOperationModel,
    choice: ProcurementChoice | None,
    outcome: SolverOutcome,
) -> SolverOutcome:
    payload = None
    if outcome.payload is not None:
        values = outcome.payload.to_dict()
        values["rootProcurementPolicy"] = model.root_procurement_policy.value
        values["rootProcurementBatchId"] = None
        values["rootSuppliedInstanceId"] = None
        if choice is not None:
            batches = _sequence(values.get("procurementBatches"), "procurementBatches")
            if any(row.get("batchId") == choice.batch_id for row in batches):
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_root_batch_duplicate")
            augmented_batches: list[dict[str, object]] = [
                *[dict(row) for row in batches],
                {
                    "batchId": choice.batch_id,
                    "sourceKind": choice.source_kind.value,
                    "sourceId": choice.source_id,
                    "costRUB": choice.batch_cost_rub,
                    "capacityUsage": [
                        {"capacityId": row.capacity_id, "units": row.units} for row in choice.capacity_usage
                    ],
                    "complete": choice.complete,
                    "missingPriceReason": choice.missing_price_reason,
                },
            ]
            values["procurementBatches"] = cast(
                JsonValue,
                sorted(augmented_batches, key=lambda row: cast(str, row["batchId"])),
            )
            values["rootProcurementBatchId"] = choice.batch_id
            values["rootSuppliedInstanceId"] = choice.supplied_instance_id
            known_purchase = _integer(values.get("knownPurchaseCostRUB"), "knownPurchaseCostRUB")
            known_net = _integer(values.get("knownNetCostRUB"), "knownNetCostRUB")
            unpriced = _integer(values.get("unpricedBatchCount"), "unpricedBatchCount")
            if choice.batch_cost_rub is None:
                values["purchaseCostRUB"] = None
                values["netCostRUB"] = None
                values["unpricedBatchCount"] = unpriced + 1
                warnings = set(_string_tuple(values.get("warnings"), "warnings"))
                warnings.add(f"unpriced_batch:{choice.batch_id}")
                values["warnings"] = cast(JsonValue, sorted(warnings))
            else:
                purchase = _optional_integer(values.get("purchaseCostRUB"), "purchaseCostRUB")
                net = _optional_integer(values.get("netCostRUB"), "netCostRUB")
                values["purchaseCostRUB"] = None if purchase is None else purchase + choice.batch_cost_rub
                values["netCostRUB"] = None if net is None else net + choice.batch_cost_rub
                values["knownPurchaseCostRUB"] = known_purchase + choice.batch_cost_rub
                values["knownNetCostRUB"] = known_net + choice.batch_cost_rub
        payload = FrozenJsonObject.from_mapping(values)

    root_complete = _root_frontier_complete(model) and (choice is None or choice.complete)
    procurement_complete = outcome.procurement_complete and root_complete
    all_stages_optimal = outcome.all_stages_optimal and root_complete
    status = outcome.status
    if payload is None and status is SolverStatus.INFEASIBLE and outcome.candidate_complete and procurement_complete:
        all_stages_optimal = True
    if not root_complete:
        if payload is not None and status is SolverStatus.OPTIMAL:
            status = SolverStatus.FEASIBLE
        elif payload is None and status is SolverStatus.INFEASIBLE:
            status = SolverStatus.UNKNOWN
    incomplete = set(outcome.incomplete_reasons)
    if not root_complete:
        incomplete.add("root_procurement_incomplete")
    if choice is not None and not choice.complete:
        incomplete.add("root_price_unavailable")
    return replace(
        outcome,
        status=status,
        payload=payload,
        best_bound=outcome.best_bound if root_complete else None,
        all_stages_optimal=all_stages_optimal,
        procurement_complete=procurement_complete,
        incomplete_reasons=tuple(sorted(incomplete)),
    )


def _category_groups(value: object) -> tuple[tuple[str, ...], ...]:
    if not isinstance(value, list):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_required_categories_invalid")
    groups: list[tuple[str, ...]] = []
    for group in value:
        if not isinstance(group, list) or not all(isinstance(row, str) for row in group):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_required_categories_invalid")
        groups.append(tuple(group))
    return tuple(groups)


def _required_item_combinations(
    groups: tuple[tuple[str, ...], ...],
    fixed: tuple[str, ...],
) -> Iterator[tuple[str, ...]]:
    for selected in product(*groups):
        yield tuple(sorted(set(fixed) | set(selected)))


def _combine_category_outcomes(outcomes: list[SolverOutcome], *, completed: bool) -> SolverOutcome:
    if not outcomes:
        return SolverOutcome(SolverStatus.UNKNOWN, None, None, False, False, False)
    candidates = [row for row in outcomes if row.payload is not None]
    best = min(candidates, key=lambda row: _solution_rank(cast(FrozenJsonObject, row.payload))) if candidates else None
    candidate_complete = completed and all(row.candidate_complete for row in outcomes)
    procurement_complete = completed and all(row.procurement_complete for row in outcomes)
    proof_complete = completed and all(
        row.status in (SolverStatus.OPTIMAL, SolverStatus.INFEASIBLE) and row.all_stages_optimal for row in outcomes
    )
    diagnostics = tuple(
        sorted(
            {row for outcome in outcomes for row in outcome.diagnostics},
            key=lambda row: (row.code, repr(row.parameters.items)),
        )
    )
    incomplete = tuple(sorted({reason for outcome in outcomes for reason in outcome.incomplete_reasons}))
    bounds = [row.best_bound for row in outcomes if row.best_bound is not None]
    # A partial collection of upper bounds cannot certify the other branches.
    best_bound = (
        max(bounds)
        if bounds
        and completed
        and all(row.best_bound is not None or row.status is SolverStatus.INFEASIBLE for row in outcomes)
        else None
    )
    if best is not None:
        status = (
            SolverStatus.OPTIMAL
            if proof_complete and candidate_complete and procurement_complete
            else SolverStatus.FEASIBLE
        )
        return SolverOutcome(
            status,
            best.payload,
            best_bound,
            status is SolverStatus.OPTIMAL,
            candidate_complete,
            procurement_complete,
            incomplete_reasons=incomplete,
            diagnostics=diagnostics,
        )
    if proof_complete and candidate_complete and procurement_complete:
        return SolverOutcome(
            SolverStatus.INFEASIBLE,
            None,
            best_bound,
            True,
            True,
            True,
            diagnostics=diagnostics,
        )
    return SolverOutcome(
        SolverStatus.UNKNOWN,
        None,
        best_bound,
        False,
        candidate_complete,
        procurement_complete,
        incomplete_reasons=incomplete,
        diagnostics=diagnostics,
    )


def _solution_rank(payload: FrozenJsonObject) -> tuple[object, ...]:
    value = payload.to_dict()
    score = _integer(value.get("scoreMicro"), "scoreMicro")
    unpriced = _integer(value.get("unpricedBatchCount"), "unpricedBatchCount")
    net = value.get("netCostRUB")
    cost = _integer(net, "netCostRUB") if net is not None else 9_223_372_036_854_775_807
    solution_id = _text(value.get("solutionId"), "solutionId")
    return -score, unpriced, cost, solution_id


def _materialize(
    request: OptimizeRequest,
    snapshot: FrozenLoadoutSnapshot,
    solution: Mapping[str, object],
) -> _MaterializedOptimize:
    specification = request.specification
    item_map = {row.item_id: row for row in snapshot.catalog.projection.items}
    root = item_map[specification.root_item_id]
    solution_id = _text(solution.get("solutionId"), "solutionId")
    if _string_tuple(solution.get("retainedBaselineInstanceIds"), "retainedBaselineInstanceIds"):
        raise ValueError("ordinary optimize cannot retain baseline instances")
    if _string_tuple(solution.get("removedBaselineInstanceIds"), "removedBaselineInstanceIds"):
        raise ValueError("ordinary optimize cannot remove baseline instances")
    if _integer(solution.get("removedRecoveryNetRUB"), "removedRecoveryNetRUB") != 0:
        raise ValueError("ordinary optimize cannot claim removed-item recovery")
    selections = tuple(sorted(_sequence(solution.get("selections"), "selections"), key=lambda row: _path_key(row)))
    edges: list[InstallationEdge] = []
    for row in selections:
        path = _text(row.get("path"), "path")
        item_id = _text(row.get("itemId"), "itemId")
        item = item_map[item_id]
        parent_path, separator, slot_id = path.rpartition("/")
        if not separator or not parent_path or not slot_id:
            raise ValueError("selection path is invalid")
        edges.append(
            InstallationEdge(
                parent_path,
                path,
                slot_id,
                item_id,
                0,
                item.attributes,
            )
        )
    tree = build_installation_tree(
        specification.root_item_id,
        tuple(edges),
        root_ref="root",
        root_attributes=root.attributes,
    )
    instance_by_item = {row.item_id: row for row in tree.instances}
    instance_by_path = {row.path: row for row in tree.instances}
    if len(instance_by_item) != len(tree.instances):
        raise ValueError("final tree item IDs must be unique")
    selected_attachment_ids = tuple(sorted(set(instance_by_item) - {specification.root_item_id}))
    if _string_tuple(solution.get("selectedItemIds"), "selectedItemIds") != selected_attachment_ids:
        raise ValueError("selected item IDs do not match the final tree")

    policy = _text(solution.get("rootProcurementPolicy"), "rootProcurementPolicy")
    if policy != request.root_procurement_policy.value:
        raise ValueError("root procurement policy does not match the request")
    root_batch_id: str | None
    root_supply_id: str | None
    if request.root_procurement_policy is RootProcurementPolicy.INCLUDE:
        root_batch_id = _text(solution.get("rootProcurementBatchId"), "rootProcurementBatchId")
        root_supply_id = _text(solution.get("rootSuppliedInstanceId"), "rootSuppliedInstanceId")
    else:
        if solution.get("rootProcurementBatchId") is not None or solution.get("rootSuppliedInstanceId") is not None:
            raise ValueError("owned roots cannot carry procurement references")
        root_batch_id = root_supply_id = None

    batches: list[ProcurementBatch] = []
    references: list[ProcurementNodeReference] = []
    proofs: list[FixedBatchProof] = []
    route_batches: list[_MaterializedRouteBatch] = []
    batch_evidence: dict[str, dict[str, object]] = {}
    batch_rows = tuple(sorted(_sequence(solution.get("procurementBatches"), "procurementBatches"), key=_batch_key))
    if len({_batch_key(row) for row in batch_rows}) != len(batch_rows):
        raise ValueError("procurement batch IDs must be unique")
    for batch_row in batch_rows:
        batch_id = _text(batch_row.get("batchId"), "batchId")
        source_kind = _text(batch_row.get("sourceKind"), "sourceKind")
        if source_kind != "route":
            raise ValueError("ordinary optimize cannot consume non-route procurement")
        source_id = _text(batch_row.get("sourceId"), "sourceId")
        if batch_id != f"route-batch:{source_id}":
            raise ValueError("route batch identity does not match its source")
        supplied_row: Mapping[str, object] | None = None
        if batch_id == root_batch_id:
            item_id = specification.root_item_id
            path = instance_by_item[item_id].path
            supplied_instance_id = cast(str, root_supply_id)
        else:
            supplied = tuple(row for row in selections if row.get("procurementBatchId") == batch_id)
            item_ids = {_text(row.get("itemId"), "itemId") for row in supplied}
            if len(item_ids) != 1 or len(supplied) != 1:
                raise ValueError("route batch must supply exactly one item identity")
            supplied_row = supplied[0]
            item_id = next(iter(item_ids))
            _text(supplied_row.get("path"), "path")
            path = instance_by_item[item_id].path
            supplied_instance_id = _text(supplied_row.get("suppliedInstanceId"), "suppliedInstanceId")
        projection = snapshot.economy.project_item(item_id, 1)
        route = _selected_route(projection.player, source_id)
        expected_supply_id = f"route-instance:{item_id}:{source_id}"
        if supplied_instance_id != expected_supply_id:
            raise ValueError("route supplied-instance identity does not match its source")
        if supplied_row is not None and supplied_row.get("procurementChoiceId") != f"route-choice:{source_id}":
            raise ValueError("route choice identity does not match its source")
        cost = _optional_integer(batch_row.get("costRUB"), "costRUB")
        if route.cost_rub != cost:
            raise ValueError("solver and frozen route costs differ")
        if not route.available:
            raise ValueError("selected route is unavailable")
        if _boolean(batch_row.get("complete"), "complete") != route.complete:
            raise ValueError("solver and frozen route completeness differ")
        expected_missing_reason = (
            None if route.complete else ",".join(route.missing_reasons or ("route_price_missing",))
        )
        if _optional_text(batch_row.get("missingPriceReason"), "missingPriceReason") != expected_missing_reason:
            raise ValueError("solver and frozen missing-price reason differ")
        if cost is None and not specification.constraints.allow_unpriced:
            raise ValueError("unpriced procurement is not permitted by the request")
        usage = _capacity_usage(batch_row.get("capacityUsage"))
        if usage != route.capacity_usage:
            raise ValueError("solver and frozen route capacity differ")
        proof_complete = projection.player.optimality == "proven" and route.complete and route.available
        route_batches.append(
            _MaterializedRouteBatch(
                batch_id,
                item_id,
                path,
                supplied_instance_id,
                source_id,
                cost,
                usage,
                proof_complete,
                projection,
            )
        )
        if cost is not None:
            batch = ProcurementBatch(batch_id, "route", item_id, cost, 0, cost, ())
            batches.append(batch)
            proofs.append(
                FixedBatchProof(
                    batch_id,
                    snapshot.context_identity,
                    proof_complete,
                    usage,
                    proof_complete,
                    projection,
                    source_id,
                )
            )
        batch_evidence[batch_id] = {
            "routeId": source_id,
            "contextIdentity": snapshot.context_identity,
            "capacityUsage": [{"capacityId": key, "units": value} for key, value in usage],
            "complete": proof_complete,
        }
        references.append(
            ProcurementNodeReference(
                path,
                item_id,
                supplied_instance_id,
                batch_id,
            )
        )
    expected_reference_count = len(selections) + (root_batch_id is not None)
    if len(references) != expected_reference_count:
        raise ValueError("every optimized item requiring procurement needs one reference")
    if root_batch_id is not None and not any(row.batch_id == root_batch_id for row in route_batches):
        raise ValueError("included root procurement batch is missing")
    root_paths = {row.path for row in tree.instances if row.parent_path is None}
    expected_paths = set(instance_by_path) if root_batch_id is not None else set(instance_by_path) - root_paths
    if {row.path for row in references} != expected_paths:
        raise ValueError("procurement references do not cover the expected tree nodes")

    known_cost = sum(row.cost_rub for row in route_batches if row.cost_rub is not None)
    unpriced_count = sum(row.cost_rub is None for row in route_batches)
    actual_cost = None if unpriced_count else known_cost
    if _optional_integer(solution.get("netCostRUB"), "netCostRUB") != actual_cost:
        raise ValueError("solver net cost does not match the unique batch ledger")
    if _optional_integer(solution.get("purchaseCostRUB"), "purchaseCostRUB") != actual_cost:
        raise ValueError("solver purchase cost does not match the unique batch ledger")
    if _integer(solution.get("knownNetCostRUB"), "knownNetCostRUB") != known_cost:
        raise ValueError("solver known net cost does not match the unique batch ledger")
    if _integer(solution.get("knownPurchaseCostRUB"), "knownPurchaseCostRUB") != known_cost:
        raise ValueError("solver known purchase cost does not match the unique batch ledger")
    if _integer(solution.get("unpricedBatchCount"), "unpricedBatchCount") != unpriced_count:
        raise ValueError("solver unpriced batch count does not match the unique batch ledger")
    expected_warnings = {f"unpriced_batch:{row.batch_id}" for row in route_batches if row.cost_rub is None}
    if not expected_warnings <= set(_string_tuple(solution.get("warnings"), "warnings")):
        raise ValueError("solver unpriced warnings do not match the unique batch ledger")

    attributes = dict(tree.attributes.values)
    ergonomics = attributes.get("ergonomics", 0)
    recoil = attributes.get("recoil", 0)
    if _integer(solution.get("ergonomicsMilli"), "ergonomicsMilli") != ergonomics:
        raise ValueError("solver ergonomics do not match the final tree")
    if _integer(solution.get("recoilPercentageMilli"), "recoilPercentageMilli") != recoil:
        raise ValueError("solver recoil does not match the final tree")
    expected_score = ergonomics * 1000 - recoil * specification.recoil_weight_milli
    if _integer(solution.get("scoreMicro"), "scoreMicro") != expected_score:
        raise ValueError("solver score does not match the final tree")
    if _integer(solution.get("scoreScale"), "scoreScale") != 1_000_000:
        raise ValueError("solver score scale is invalid")

    reference_by_path = {row.path: row for row in references}
    nodes = [
        {
            "instanceId": row.instance_id,
            "itemId": row.item_id,
            "pathKey": row.path,
            "occurrence": row.occurrence,
            "parentInstanceId": None
            if row.parent_path is None
            else next(parent.instance_id for parent in tree.instances if parent.path == row.parent_path),
            "slotId": row.slot_id,
            "procurementBatchId": None
            if row.path not in reference_by_path
            else reference_by_path[row.path].procurement_batch_id,
        }
        for row in tree.instances
    ]
    storage_batches = [
        {
            "batchId": row.batch_id,
            "sourceKind": row.source_kind,
            "quantity": 1,
            "grossCostRUB": row.purchase_cost_rub,
            "recoveryRUB": row.eligible_recovery_rub,
            "evidence": batch_evidence[row.batch_id],
        }
        for row in sorted(batches, key=lambda value: value.batch_id)
    ]
    storage: dict[str, object] | None = None
    if actual_cost is not None:
        storage = {
            "source": "optimize",
            "solutionId": solution_id,
            "structureId": tree.solution_id,
            "budgetMaxRUB": specification.constraints.budget_max_rub,
            "actualCostRUB": actual_cost,
            "completeTree": True,
            "allowViolationSave": False,
            "rootProcurementPolicy": request.root_procurement_policy.value,
            "procurementBatches": storage_batches,
            "nodes": sorted(nodes, key=lambda row: (cast(str, row["pathKey"]), cast(str, row["instanceId"]))),
        }
    summary = {
        "rootItemId": tree.root_item_id,
        "solutionId": tree.solution_id,
        "items": [
            {"path": row.path, "itemId": row.item_id, "slotId": row.slot_id}
            for row in sorted(tree.instances, key=lambda value: value.path)
        ],
        "attributes": {name: value for name, value in tree.attributes.values},
        "attributeScale": tree.attributes.scale,
        "actualCostRUB": actual_cost,
        "knownActualCostRUB": known_cost,
        "unpricedBatchCount": unpriced_count,
        "rootProcurementPolicy": request.root_procurement_policy.value,
    }
    if actual_cost is None:
        summary["display"] = {"nodes": nodes, "procurementBatches": storage_batches}
    return _MaterializedOptimize(
        tree,
        tuple(sorted(batches, key=lambda row: row.batch_id)),
        tuple(sorted(references, key=lambda row: row.path)),
        tuple(sorted(proofs, key=lambda row: row.batch_id)),
        tuple(sorted(route_batches, key=lambda row: row.batch_id)),
        storage,
        summary,
    )


def _proof_payload(outcome: SolverOutcome) -> dict[str, object]:
    return {
        "status": outcome.status.value,
        "bestBoundMicro": outcome.best_bound,
        "allStagesOptimal": outcome.all_stages_optimal,
        "candidateComplete": outcome.candidate_complete,
        "procurementComplete": outcome.procurement_complete,
    }


def _validated_proof(value: object) -> dict[str, bool | int | str | None]:
    expected = {
        "status",
        "bestBoundMicro",
        "allStagesOptimal",
        "candidateComplete",
        "procurementComplete",
    }
    if not isinstance(value, Mapping) or set(value) != expected:
        raise ValueError("proof projection is invalid")
    status = value.get("status")
    bound = value.get("bestBoundMicro")
    flags = (value.get("allStagesOptimal"), value.get("candidateComplete"), value.get("procurementComplete"))
    if status not in {row.value for row in SolverStatus}:
        raise ValueError("proof status is invalid")
    if bound is not None and (isinstance(bound, bool) or not isinstance(bound, int)):
        raise ValueError("proof bound is invalid")
    if not all(isinstance(row, bool) for row in flags):
        raise ValueError("proof completeness flags are invalid")
    if status == SolverStatus.OPTIMAL.value and not all(cast(bool, row) for row in flags):
        raise ValueError("optimal proof is incomplete")
    return {
        "status": cast(str, status),
        "bestBoundMicro": bound,
        "allStagesOptimal": cast(bool, flags[0]),
        "candidateComplete": cast(bool, flags[1]),
        "procurementComplete": cast(bool, flags[2]),
    }


def _attribute_bounds(request: OptimizeRequest) -> tuple[AttributeBound, ...]:
    return tuple(
        AttributeBound(row.name, row.minimum_milli, row.maximum_milli)
        for row in request.specification.constraints.attribute_constraints
    )


def _constraint_diagnostics(
    request: OptimizeRequest,
    catalog: LoadoutCatalogProjection,
    tree: InstallationTree,
) -> tuple[ApplicationDiagnostic, ...]:
    constraints = request.specification.constraints
    selected = {row.item_id for row in tree.instances}
    item_map = {row.item_id: row for row in catalog.items}
    categories = {category for item_id in selected for category in item_map[item_id].filter_category_ids}
    diagnostics: list[ApplicationDiagnostic] = []
    if not constraints.allow_sights and selected.intersection(sight_items(catalog)):
        diagnostics.append(ApplicationDiagnostic("excluded_sight_selected"))
    if not set(constraints.required_item_ids) <= selected:
        diagnostics.append(ApplicationDiagnostic("required_item_missing"))
    if set(constraints.excluded_item_ids) & selected:
        diagnostics.append(ApplicationDiagnostic("excluded_item_selected"))
    if not set(constraints.required_category_ids) <= categories:
        diagnostics.append(ApplicationDiagnostic("required_category_missing"))
    if set(constraints.excluded_category_ids) & categories:
        diagnostics.append(ApplicationDiagnostic("excluded_category_selected"))
    return tuple(diagnostics)


def _extended_revalidation_diagnostics(
    request: OptimizeRequest,
    snapshot: FrozenLoadoutSnapshot,
    materialized: _MaterializedOptimize,
) -> tuple[ApplicationDiagnostic, ...]:
    diagnostics: list[ApplicationDiagnostic] = []
    for row in validate_loadout_tree(materialized.tree, snapshot.catalog.projection).diagnostics:
        diagnostics.append(
            ApplicationDiagnostic(
                row.code,
                FrozenJsonObject.from_mapping(
                    {
                        "paths": list(row.paths),
                        "itemIds": list(row.item_ids),
                        "relatedIds": [*row.slot_ids, *row.related_ids],
                    }
                ),
            )
        )

    route_paths = tuple(row.path for row in materialized.route_batches)
    if len(set(route_paths)) != len(route_paths):
        diagnostics.append(ApplicationDiagnostic("procurement_node_duplicate"))
    supply_keys = tuple((row.batch_id, row.supplied_instance_id) for row in materialized.route_batches)
    if len(set(supply_keys)) != len(supply_keys):
        diagnostics.append(ApplicationDiagnostic("supplied_instance_reused"))
    if any(row.projection.context_identity != snapshot.context_identity for row in materialized.route_batches):
        diagnostics.append(ApplicationDiagnostic("route_context_mismatch"))

    capacity_totals: dict[str, int] = {}
    for batch in materialized.route_batches:
        for capacity_id, units in batch.capacity_usage:
            capacity_totals[capacity_id] = capacity_totals.get(capacity_id, 0) + units
    limits = {row.capacity_id: row.maximum_units for row in _capacity_limits(snapshot.economy.graph)}
    for capacity_id, used in sorted(capacity_totals.items()):
        limit = limits.get(capacity_id)
        if limit is None:
            diagnostics.append(ApplicationDiagnostic("route_capacity_limit_missing"))
        elif used > limit:
            diagnostics.append(ApplicationDiagnostic("route_capacity_exceeded"))

    known_cost = sum(row.cost_rub for row in materialized.route_batches if row.cost_rub is not None)
    any_unpriced = any(row.cost_rub is None for row in materialized.route_batches)
    budget = request.specification.constraints.budget_max_rub
    if budget is not None:
        if any_unpriced and not request.specification.constraints.allow_unpriced:
            diagnostics.append(ApplicationDiagnostic("budget_price_unknown"))
        elif known_cost > budget:
            diagnostics.append(ApplicationDiagnostic("budget_exceeded"))

    attributes = dict(materialized.tree.attributes.values)
    for bound in request.specification.constraints.attribute_constraints:
        value = attributes.get(bound.name)
        if value is None:
            diagnostics.append(ApplicationDiagnostic("attribute_fact_missing"))
        elif bound.minimum_milli is not None and value < bound.minimum_milli:
            diagnostics.append(ApplicationDiagnostic("attribute_below_minimum"))
        elif bound.maximum_milli is not None and value > bound.maximum_milli:
            diagnostics.append(ApplicationDiagnostic("attribute_above_maximum"))
    return tuple(diagnostics)


def _revalidation_diagnostics(values: tuple[RevalidationDiagnostic, ...]) -> tuple[ApplicationDiagnostic, ...]:
    result: list[ApplicationDiagnostic] = []
    for value in values:
        result.append(
            ApplicationDiagnostic(
                value.code,
                FrozenJsonObject.from_mapping(
                    {
                        "paths": list(value.paths),
                        "itemIds": list(value.item_ids),
                        "relatedIds": list(value.related_ids),
                    }
                ),
            )
        )
    return tuple(result)


def _selected_route(selection: RouteSelection, route_id: str) -> RouteCandidate:
    matches = [row for row in _selection_routes(selection) if row.route_id == route_id]
    if len(matches) != 1:
        raise ValueError("selected route is absent from the frozen route frontier")
    return matches[0]


def _capacity_usage(value: object) -> tuple[tuple[str, int], ...]:
    rows = _sequence(value, "capacityUsage")
    usage = tuple(
        sorted(
            (
                _text(row.get("capacityId"), "capacityId"),
                _integer(row.get("units"), "units"),
            )
            for row in rows
        )
    )
    if len({key for key, _ in usage}) != len(usage):
        raise ValueError("capacity usage IDs must be unique")
    return usage


def _sequence(value: object, field: str) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")
    result: list[Mapping[str, object]] = []
    for row in value:
        if not isinstance(row, Mapping) or not all(isinstance(key, str) for key in row):
            raise ValueError(f"{field} rows must be objects")
        result.append(cast(Mapping[str, object], row))
    return tuple(result)


def _path_key(value: Mapping[str, object]) -> tuple[int, str]:
    path = _text(value.get("path"), "path")
    return path.count("/"), path


def _batch_key(value: Mapping[str, object]) -> str:
    return _text(value.get("batchId"), "batchId")


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be a trimmed nonempty string")
    return value


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be a boolean")
    return value


def _optional_integer(value: object, field: str) -> int | None:
    return None if value is None else _integer(value, field)


def _optional_text(value: object, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _string_tuple(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(row, str) for row in value):
        raise ValueError(f"{field} must be a string list")
    return tuple(cast(list[str], value))


__all__ = [
    "OptimizeCanonicalizer",
    "OptimizeModelBuilder",
    "OptimizeOperationModel",
    "OptimizeRequestValidator",
    "OptimizeRevalidator",
    "RequiredCategoryProductionSolverAdapter",
    "build_optimize_operation_binding",
]
