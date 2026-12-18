from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

import tarkov_optimizer_cli.loadout_optimize_service as optimize_service
from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy import BarterOffer, BarterRequirement, EconomyGraph, FleaQuote, TraderCashOffer
from tarkov_optimizer_cli.economy_evidence import PublishedEconomyEvidence
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError, data_error
from tarkov_optimizer_cli.head_taxonomy_provider import VersionedHeadTaxonomy
from tarkov_optimizer_cli.loadout_application import (
    HeadApplicationResult,
    LoadoutApplicationError,
    LoadoutApplicationResult,
    LoadoutApplicationService,
    OperationBinding,
)
from tarkov_optimizer_cli.loadout_catalog_repository import LoadedLoadoutCatalog
from tarkov_optimizer_cli.loadout_economy import LoadoutEconomyProjection
from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    ExecutionControl,
    MonotonicDeadline,
    NullProgressSink,
    StopToken,
)
from tarkov_optimizer_cli.loadout_head import HeadTaxonomy
from tarkov_optimizer_cli.loadout_head_command import (
    dispatch_loadout_head_command,
    head_request_from_namespace,
    register_loadout_head_command,
    render_head_result,
)
from tarkov_optimizer_cli.loadout_head_service import HeadOperationModel, build_head_operation_binding
from tarkov_optimizer_cli.loadout_optimize_command import (
    dispatch_loadout_optimize_command,
    optimize_request_from_namespace,
    register_loadout_optimize_command,
    render_optimize_result,
)
from tarkov_optimizer_cli.loadout_optimize_service import (
    OptimizeCanonicalizer,
    OptimizeRevalidator,
    build_optimize_operation_binding,
)
from tarkov_optimizer_cli.loadout_ports import (
    CanonicalResult,
    DeliveryCandidate,
    DeliveryReceipt,
    FrozenJsonObject,
    LoadoutPortError,
    OperationModel,
    PersistenceReceipt,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_production import materialize_solver_solution
from tarkov_optimizer_cli.loadout_requests import (
    AttributeConstraint,
    ExportFormat,
    ExportRequest,
    HeadRequest,
    LoadoutCommand,
    LoadoutConstraints,
    OptimizeRequest,
    OptimizeSpec,
    OutputOptions,
    PresetSpec,
    RootProcurementPolicy,
    SaveRequest,
)
from tarkov_optimizer_cli.loadout_result_integration import LoadoutResultDeliveryAdapter
from tarkov_optimizer_cli.loadout_revalidation import BudgetBasis, LoadoutRevalidationRequest, revalidate_fixed_loadout
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshot,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveResult, ProductionSolverPort
from tarkov_optimizer_cli.loadout_validation import (
    CatalogConflictExtension,
    CatalogConflictRule,
    LoadoutCatalogProjection,
)
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION
from tarkov_optimizer_cli.result_facade import LoadoutResultFacade


def _domain(result: LoadoutApplicationResult) -> dict[str, Any]:
    return cast(dict[str, Any], result.domain.to_dict())


def _namespace(args: argparse.Namespace, **updates: object) -> argparse.Namespace:
    values = vars(args).copy()
    values.update(updates)
    return argparse.Namespace(**values)


class _SnapshotPort:
    def __init__(self, snapshots: dict[SnapshotCapabilityProfile, FrozenLoadoutSnapshot]) -> None:
        self.snapshots = snapshots
        self.freeze_calls = 0
        self.assert_calls = 0
        self.drift = False

    def freeze(self, selector: SnapshotSelector) -> FrozenLoadoutSnapshot:
        self.freeze_calls += 1
        return self.snapshots[selector.capability_profile]

    def assert_current(self, snapshot: FrozenLoadoutSnapshot) -> None:
        self.assert_calls += 1
        if self.drift:
            raise data_error("loadout_snapshot_drift", "snapshot drift")
        assert snapshot is self.snapshots[snapshot.capability_profile]


class _TaxonomyProvider:
    def __init__(self, taxonomy: VersionedHeadTaxonomy, *, error: AppError | None = None) -> None:
        self.taxonomy = taxonomy
        self.error = error
        self.calls = 0

    def load(
        self,
        context: ComputationContext,
        *,
        require_active: bool = True,
    ) -> VersionedHeadTaxonomy:
        del context, require_active
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.taxonomy


class _RecordingDelivery:
    def __init__(self) -> None:
        self.candidates: list[DeliveryCandidate] = []

    def deliver(self, candidate: DeliveryCandidate, output: OutputOptions) -> DeliveryReceipt:
        self.candidates.append(candidate)
        assert output.save is not None
        return DeliveryReceipt(PersistenceReceipt(True, True, "a" * 64), ())


class _FeasibleSolver:
    def __init__(self) -> None:
        self._delegate = ProductionSolverAdapter()

    def _feasible(self, result: ProductionSolveResult) -> ProductionSolveResult:
        assert result.solution is not None
        return replace(result, status=result.status.FEASIBLE, all_stages_optimal=False, diagnostics=("time_limit",))

    def solve_full(self, *args: object, **kwargs: object) -> ProductionSolveResult:
        return self._feasible(self._delegate.solve_full(*args, **kwargs))  # type: ignore[arg-type]

    def solve_incremental(self, *args: object, **kwargs: object) -> ProductionSolveResult:
        return self._delegate.solve_incremental(*args, **kwargs)  # type: ignore[arg-type]

    def solve_sensitivity_point(self, *args: object, **kwargs: object) -> ProductionSolveResult:
        return self._delegate.solve_sensitivity_point(*args, **kwargs)  # type: ignore[arg-type]


class _CorruptCanonicalizer:
    def __init__(self) -> None:
        self._delegate = OptimizeCanonicalizer()

    def build(self, *args: object, **kwargs: object) -> CanonicalResult:
        result = self._delegate.build(*args, **kwargs)  # type: ignore[arg-type]
        payload = result.payload.to_dict()
        storage = payload["storage"]
        assert isinstance(storage, dict)
        storage["actualCostRUB"] = 1
        return replace(result, payload=FrozenJsonObject.from_mapping(payload))


def _context() -> ComputationContext:
    return ComputationContext(SCHEMA_VERSION, "pve", "catalog-t20", "economy-t20", None, "loadout-v1", ())


def _catalog(
    items: tuple[CatalogItemDTO, ...],
    *,
    attributes_complete: bool,
    conflict_rules: tuple[CatalogConflictRule, ...] = (),
) -> LoadoutCatalogProjection:
    return LoadoutCatalogProjection.from_catalog_items(
        "catalog-t20",
        items,
        disabled_item_ids=(),
        conflict_extension=CatalogConflictExtension(
            "catalog-t20",
            conflict_rules,
            category_conflicts_complete=True,
            slot_conflicts_complete=True,
        ),
        loadout_attributes_complete=attributes_complete,
        attribute_source_id="catalog-t20:attributes",
    )


def _snapshot(
    projection: LoadoutCatalogProjection,
    graph: EconomyGraph,
    capability: SnapshotCapabilityProfile,
) -> FrozenLoadoutSnapshot:
    context = _context()
    evidence = PublishedEconomyEvidence(
        context.economy_generation,
        context.catalog_revision,
        "pve",
        "2026-09-29T00:00:00+00:00",
        (),
        (),
        (),
    )
    economy = LoadoutEconomyProjection._from_parts_for_test(graph, context, None, evidence)
    selector = SnapshotSelector("pve", capability)
    return FrozenLoadoutSnapshot(
        context,
        LoadedLoadoutCatalog(projection, 0),
        economy,
        evidence.source_fetched_at,
        capability,
        selector,
    )


def _head_items() -> tuple[CatalogItemDTO, ...]:
    return (
        CatalogItemDTO(
            "helmet-alpha",
            1,
            1,
            1,
            (),
            category_ids=("role-helmet", "role-headset-blocking"),
            slots=(CatalogSlotDTO("face_shield", False, ("face-shield-alpha",)),),
        ),
        CatalogItemDTO(
            "face-shield-alpha",
            1,
            1,
            1,
            (),
            category_ids=("role-attachment", "role-eye"),
            slots=(CatalogSlotDTO("shield_attachment", False, ("shield-insert-alpha",)),),
        ),
        CatalogItemDTO(
            "shield-insert-alpha",
            1,
            1,
            1,
            (),
            category_ids=("role-attachment",),
        ),
        CatalogItemDTO("headset-pro", 1, 1, 1, (), category_ids=("role-headset",)),
    )


def _versioned_taxonomy() -> VersionedHeadTaxonomy:
    context = _context()
    taxonomy = HeadTaxonomy(
        frozenset(("role-helmet",)),
        frozenset(("role-attachment",)),
        frozenset(("role-headset",)),
        frozenset(("role-face",)),
        frozenset(("role-night",)),
        frozenset(("role-thermal",)),
        frozenset(("role-eye",)),
        frozenset(("role-headset-blocking",)),
    )
    return VersionedHeadTaxonomy(context.identity, context.catalog_revision, "1" * 64, "head-v1", "2" * 64, taxonomy)


def _optimize_items(*, reverse: bool = False) -> tuple[CatalogItemDTO, ...]:
    items = (
        CatalogItemDTO(
            "gun-root",
            1,
            1,
            1,
            (),
            item_types=("gun",),
            slots=(
                CatalogSlotDTO("optic", True, ("optic-basic", "optic-precision")),
                CatalogSlotDTO("muzzle", True, ("muzzle-brake",)),
            ),
            scaled_attributes=(("ergonomics", 50_000), ("recoil", 0)),
        ),
        CatalogItemDTO(
            "optic-basic",
            1,
            1,
            1,
            (),
            category_ids=("optic",),
            scaled_attributes=(("ergonomics", -1_000), ("recoil", -1_000)),
        ),
        CatalogItemDTO(
            "optic-precision",
            1,
            1,
            1,
            (),
            category_ids=("optic", "precision"),
            scaled_attributes=(("ergonomics", -2_000), ("recoil", -3_000)),
        ),
        CatalogItemDTO(
            "muzzle-brake",
            1,
            1,
            1,
            (),
            category_ids=("muzzle",),
            scaled_attributes=(("ergonomics", -2_000), ("recoil", -4_000)),
        ),
    )
    return tuple(reversed(items)) if reverse else items


def _optimize_graph(
    *,
    missing_precision: bool = False,
    unpriced_precision: bool = False,
    root_price: int | None = None,
) -> EconomyGraph:
    prices = {
        "optic-basic": 30_000,
        "optic-precision": 50_000,
        "muzzle-brake": 40_000,
    }
    offers = tuple(
        TraderCashOffer("pve", item_id, f"route-{item_id}", "mechanic", price)
        for item_id, price in prices.items()
        if not (missing_precision and item_id == "optic-precision")
    )
    root_offers = (
        () if root_price is None else (TraderCashOffer("pve", "gun-root", "route-gun-root", "mechanic", root_price),)
    )
    flea_quotes = (
        (FleaQuote("pve", "optic-precision", "flea-optic-precision", None, "market_price_missing"),)
        if unpriced_precision
        else ()
    )
    return EconomyGraph("pve", flea_quotes=flea_quotes, trader_cash_offers=(*offers, *root_offers))


def _shared_capacity_snapshot() -> FrozenLoadoutSnapshot:
    items = (
        CatalogItemDTO(
            "capacity-root",
            1,
            1,
            1,
            (),
            item_types=("gun",),
            slots=(
                CatalogSlotDTO("branch-a-slot", True, ("branch-a",)),
                CatalogSlotDTO("branch-b-slot", True, ("branch-b",)),
            ),
            scaled_attributes=(("ergonomics", 0), ("recoil", 0)),
        ),
        CatalogItemDTO("branch-a", 1, 1, 1, (), scaled_attributes=(("ergonomics", 0), ("recoil", 0))),
        CatalogItemDTO("branch-b", 1, 1, 1, (), scaled_attributes=(("ergonomics", 0), ("recoil", 0))),
        CatalogItemDTO("limited-token", 1, 1, 1, ()),
    )
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(TraderCashOffer("pve", "limited-token", "route-limited", "mechanic", 10, buy_limit=1),),
        barters=(
            BarterOffer(
                "pve",
                "branch-a",
                "barter-a",
                "mechanic",
                1,
                (BarterRequirement("limited-token", 1),),
            ),
            BarterOffer(
                "pve",
                "branch-b",
                "barter-b",
                "mechanic",
                1,
                (BarterRequirement("limited-token", 1),),
            ),
        ),
    )
    return _snapshot(_catalog(items, attributes_complete=True), graph, SnapshotCapabilityProfile.OPTIMIZATION)


def _kernel(
    snapshot_port: _SnapshotPort,
    bindings: dict[LoadoutCommand, OperationBinding],
    delivery: object | None = None,
) -> LoadoutApplicationService:
    fallback = next(iter(bindings.values()))
    complete = {command: bindings.get(command, fallback) for command in LoadoutCommand}
    complete[LoadoutCommand.SENSITIVITY] = replace(complete[LoadoutCommand.SENSITIVITY], supports_partial=True)
    return LoadoutApplicationService(
        snapshot_port,
        complete,
        delivery if delivery is not None else _RecordingDelivery(),  # type: ignore[arg-type]
    )


def _head_service(*, taxonomy_error: AppError | None = None) -> tuple[LoadoutApplicationService, _TaxonomyProvider]:
    snapshot = _snapshot(
        _catalog(_head_items(), attributes_complete=False), EconomyGraph("pve"), SnapshotCapabilityProfile.HEAD
    )
    snapshots = _SnapshotPort({SnapshotCapabilityProfile.HEAD: snapshot})
    provider = _TaxonomyProvider(_versioned_taxonomy(), error=taxonomy_error)
    return _kernel(snapshots, {LoadoutCommand.HEAD: build_head_operation_binding(provider)}), provider


def _optimize_service(
    *,
    budget: int | None = 90_000,
    reverse: bool = False,
    missing_precision: bool = False,
    unpriced_precision: bool = False,
    root_price: int | None = None,
    solver: ProductionSolverPort | None = None,
    delivery: object | None = None,
) -> tuple[LoadoutApplicationService, _SnapshotPort, OptimizeRequest]:
    snapshot = _snapshot(
        _catalog(_optimize_items(reverse=reverse), attributes_complete=True),
        _optimize_graph(
            missing_precision=missing_precision or unpriced_precision,
            unpriced_precision=unpriced_precision,
            root_price=root_price,
        ),
        SnapshotCapabilityProfile.OPTIMIZATION,
    )
    snapshots = _SnapshotPort({SnapshotCapabilityProfile.OPTIMIZATION: snapshot})
    request = OptimizeRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
        OptimizeSpec("gun-root", LoadoutConstraints(budget_max_rub=budget)),
        root_procurement_policy=RootProcurementPolicy.OWNED,
    )
    binding = build_optimize_operation_binding(solver or ProductionSolverAdapter())
    return _kernel(snapshots, {LoadoutCommand.OPTIMIZE: binding}, delivery), snapshots, request


@pytest.mark.parametrize(
    ("field", "option"),
    [
        ("required_item_ids", "--require-item"),
        ("excluded_item_ids", "--exclude-item"),
        ("required_category_ids", "--require-category"),
        ("excluded_category_ids", "--exclude-category"),
    ],
)
def test_reject_out_of_scope_before_solve(field: str, option: str) -> None:
    service, _, request = _optimize_service()
    constraints = replace(request.specification.constraints, **{field: cast(Any, ("outside",))})
    spec = replace(request.specification, constraints=constraints)
    with pytest.raises(LoadoutApplicationError) as exc:
        service.optimize(replace(request, specification=spec), ExecutionControl.start())
    assert exc.value.exit_code == 2
    assert exc.value.code == "loadout_filter_out_of_scope"
    assert exc.value.parameters.to_dict()["invalidIds"] == ["outside"]
    assert option in exc.value.command_message("")


def test_preset_and_sensitivity_report_their_own_filter_flags() -> None:
    from tarkov_optimizer_cli.loadout_application import validate_loadout_filters
    from tarkov_optimizer_cli.loadout_requests import PresetRequest, SensitivityRequest

    _, snapshots, request = _optimize_service()
    snapshot = snapshots.freeze(request.snapshot)
    spec = PresetSpec("gun-root", "preset", LoadoutConstraints(excluded_category_ids=("outside",)))
    for candidate, option in (
        (PresetRequest(request.snapshot, spec), "--exclude-category"),
        (SensitivityRequest(request.snapshot, spec), "--excluded-category"),
    ):
        with pytest.raises(LoadoutApplicationError) as exc:
            validate_loadout_filters(candidate, snapshot)
        assert exc.value.parameters.to_dict()["option"] == option


def test_scope_traverses_nested_slots_and_ignores_unconnected_types() -> None:
    from tarkov_optimizer_cli.loadout_validation import loadout_filter_scope

    base = CatalogItemDTO("base", 1, 1, 1, ())
    items = (
        replace(
            base,
            item_types=("weapon",),
            slots=(CatalogSlotDTO("s", False, ("a", "skip", "conflict", "missing"), ("skip",)),),
        ),
        replace(base, item_id="a", slots=(CatalogSlotDTO("next", False, ("leaf", "base")),)),
        replace(base, item_id="leaf", category_ids=("valid",), item_types=("ammo",)),
        replace(base, item_id="skip", category_ids=("invalid",)),
        replace(base, item_id="conflict", conflicting_item_ids=("base",)),
        replace(base, item_id="unlinked", item_types=("mods",), category_ids=("invalid",)),
        replace(base, item_id="slotless", item_types=("gun",)),
    )
    blocked = replace(items[0], item_id="other-root", conflicting_slot_ids=("s",))
    assert loadout_filter_scope((blocked, *items[1:])).item_ids == {"other-root"}
    scope = loadout_filter_scope(reversed(items))
    assert scope.item_ids == {"a", "base", "leaf"}
    assert scope.filter_item_ids == {"a", "leaf"}
    assert scope.category_ids == {"valid"}


def test_sensitivity_keeps_proof_in_priced_scope() -> None:
    from tarkov_optimizer_cli.loadout_production import project_production_model

    _, snapshots, request = _optimize_service(unpriced_precision=True)
    snapshot = snapshots.freeze(request.snapshot)
    model = project_production_model(
        snapshot, "gun-root", request.specification.constraints, allow_joint_preset=True
    ).model
    assert model.procurement_complete
    assert "optic-precision" not in {row.item_id for row in model.candidates}
    assert "optic-basic" in {row.item_id for row in model.candidates}


def test_public_index_is_read_only_and_does_not_reuse_request_constraints() -> None:
    _, snapshots, request = _optimize_service(unpriced_precision=True)
    snapshot = snapshots.freeze(request.snapshot)
    index = optimize_service.PublicProcurementIndex(snapshot)
    with pytest.raises(TypeError):
        cast(Any, index.rows)["new"] = object()
    cold = optimize_service.OptimizeModelBuilder()
    warm = optimize_service.OptimizeModelBuilder(index)
    first = warm.build(request, snapshot)
    assert first == cold.build(request, snapshot)
    for constraints in (
        LoadoutConstraints(budget_max_rub=123, excluded_item_ids=("optic-precision",)),
        LoadoutConstraints(allow_unpriced=True, required_category_ids=("precision",)),
        LoadoutConstraints(allow_sights=True, required_item_ids=("optic-basic",)),
    ):
        other = replace(request, specification=replace(request.specification, constraints=constraints))
        updated = warm.build(other, snapshot)
        assert updated == cold.build(other, snapshot)
        assert updated != first
        assert warm.build(request, snapshot) == first


@pytest.mark.parametrize("amount", [69_999, 70_000, 90_000, None])
def test_public_index_initial_solve_matches_full_rebuild_and_checks_generation(
    amount: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    ordinary, snapshots, request = _optimize_service(budget=amount)
    expected = ordinary.optimize(request, ExecutionControl.start())
    snapshot = snapshots.freeze(request.snapshot)
    index = optimize_service.PublicProcurementIndex(snapshot)
    binding = build_optimize_operation_binding(ProductionSolverAdapter(), public=index)
    delivery = _RecordingDelivery()
    cached = _kernel(snapshots, {LoadoutCommand.OPTIMIZE: binding}, delivery)

    def unexpected(*args: object) -> None:
        raise AssertionError("request attempted to reproject public one-unit rows")

    monkeypatch.setattr(optimize_service, "_procurement_projection", unexpected)
    result = cached.optimize(request, ExecutionControl.start())
    assert result.status is expected.status
    assert result.domain == expected.domain
    assert result.context_identity == expected.context_identity
    assert snapshots.assert_calls == 2
    snapshots.drift = True
    with pytest.raises(LoadoutApplicationError) as error:
        cached.optimize(request, ExecutionControl.start())
    assert error.value.code == "loadout_snapshot_drift"
    assert not delivery.candidates


def test_public_index_refuses_private_or_mismatched_context() -> None:
    _, snapshots, request = _optimize_service()
    snapshot = snapshots.freeze(request.snapshot)
    for selector in (
        None,
        replace(request.snapshot, profile_id="private"),
        replace(request.snapshot, profile_revision_id="private"),
        replace(request.snapshot, parameters=(("custom", 1),)),
    ):
        with pytest.raises(ValueError, match="public optimization"):
            optimize_service.PublicProcurementIndex(replace(snapshot, selector=selector))
    builder = optimize_service.OptimizeModelBuilder(optimize_service.PublicProcurementIndex(snapshot))
    with pytest.raises(ValueError, match="snapshot mismatch"):
        builder.build(replace(request, snapshot=replace(request.snapshot, mode="pvp")), snapshot)
    with pytest.raises(ValueError, match="snapshot mismatch"):
        builder.build(request, replace(snapshot))


def test_public_index_unpriced_preview_revalidates_frozen_batch_and_budget() -> None:
    service, snapshots, original = _optimize_service(budget=None, unpriced_precision=True)
    constraints = LoadoutConstraints(required_category_ids=("precision",), allow_unpriced=True)
    request = replace(original, specification=replace(original.specification, constraints=constraints))
    snapshot = snapshots.freeze(request.snapshot)
    index = optimize_service.PublicProcurementIndex(snapshot)
    model = optimize_service.OptimizeModelBuilder(index).build(request, snapshot)
    assert model == optimize_service.OptimizeModelBuilder().build(request, snapshot)
    result = service.optimize(request, ExecutionControl.start())
    solution = _domain(result)["solution"]
    spec = PresetSpec(request.specification.root_item_id, "sample", constraints)
    preview = materialize_solver_solution(spec, snapshot, solution, baseline=None)
    assert preview.summary["actualCostRUB"] is None
    assert preview.summary["knownActualCostRUB"] == 40_000
    assert len(preview.unpriced_routes) == 1
    batch_id, item_id = preview.unpriced_routes[0]
    assert item_id == "optic-precision"
    assert any(r.procurement_batch_id == batch_id for r in preview.references)
    check = LoadoutRevalidationRequest(
        preview.tree,
        snapshot.catalog.projection,
        snapshot.economy,
        snapshot.context,
        snapshot.context,
        BudgetBasis.FULL,
        preview.batches,
        preview.references,
        preview.proofs,
        40_000,
        unpriced_routes=preview.unpriced_routes,
    )
    validated = revalidate_fixed_loadout(check)
    assert validated.valid and validated.budget_cost_rub is None
    assert not validated.may_claim_current_valid
    low = revalidate_fixed_loadout(replace(check, budget_max_rub=39_999))
    assert "budget_exceeded" in {r.code for r in low.diagnostics}
    wrong_item = revalidate_fixed_loadout(replace(check, unpriced_routes=((batch_id, "other"),)))
    assert {"route_batch_scope_mismatch", "unpriced_route_invalid"} <= {r.code for r in wrong_item.diagnostics}
    duplicated = revalidate_fixed_loadout(replace(check, unpriced_routes=preview.unpriced_routes * 2))
    assert "procurement_batch_duplicate" in {r.code for r in duplicated.diagnostics}
    with pytest.raises(ValueError, match="invalid unpriced purchase"):
        materialize_solver_solution(replace(spec, constraints=LoadoutConstraints()), snapshot, solution, baseline=None)
    for field in ("knownPurchaseCostRUB", "knownNetCostRUB", "unpricedBatchCount"):
        with pytest.raises(ValueError, match="ledger mismatch"):
            materialize_solver_solution(spec, snapshot, {**solution, field: 10}, baseline=None)
    fake = [
        {**b, "missingPriceReason": "invented"} if b["batchId"] == batch_id else b
        for b in solution["procurementBatches"]
    ]
    with pytest.raises(ValueError, match="differs from frozen evidence"):
        materialize_solver_solution(spec, snapshot, {**solution, "procurementBatches": fake}, baseline=None)


def test_head_service_uses_signed_taxonomy_and_matches_approved_golden() -> None:
    service, provider = _head_service()
    request = HeadRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD),
        "helmet-alpha",
        ("shield-insert-alpha", "face-shield-alpha"),
    )

    result = service.head(request, ExecutionControl.start())
    domain = _domain(result)

    assert domain["compatible"] is True
    assert domain["resolvedItemIds"] == ["face-shield-alpha", "helmet-alpha", "shield-insert-alpha"]
    assert domain["attachmentChain"] == [
        {
            "depth": 1,
            "itemId": "face-shield-alpha",
            "parentItemId": "helmet-alpha",
            "slotId": "face_shield",
        },
        {
            "depth": 2,
            "itemId": "shield-insert-alpha",
            "parentItemId": "face-shield-alpha",
            "slotId": "shield_attachment",
        },
    ]
    assert domain["taxonomy"]["taxonomyContentSha256"] == "2" * 64
    assert provider.calls == 2


def test_head_rejections_are_successful_deterministic_read_only_results() -> None:
    service, _provider = _head_service()
    selector = SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD)
    left = service.head(HeadRequest(selector, "helmet-alpha", ("headset-pro",)), ExecutionControl.start())
    right = service.head(
        HeadRequest(selector, "helmet-alpha", tuple(reversed(("headset-pro",)))), ExecutionControl.start()
    )

    assert left.domain == right.domain
    left_domain = _domain(left)
    assert left_domain["compatible"] is False
    assert [row["code"] for row in left_domain["rejections"]] == ["headset_blocked"]
    assert left.persistence.requested is False


def test_head_catalog_category_and_slot_conflicts_are_enforced_deterministically() -> None:
    rules = (
        CatalogConflictRule("helmet-alpha", conflicting_category_ids=("role-eye",)),
        CatalogConflictRule("shield-insert-alpha", conflicting_slot_ids=("face_shield",)),
    )
    snapshot = _snapshot(
        _catalog(_head_items(), attributes_complete=False, conflict_rules=rules),
        EconomyGraph("pve"),
        SnapshotCapabilityProfile.HEAD,
    )
    provider = _TaxonomyProvider(_versioned_taxonomy())
    service = _kernel(
        _SnapshotPort({SnapshotCapabilityProfile.HEAD: snapshot}),
        {LoadoutCommand.HEAD: build_head_operation_binding(provider)},
    )
    selector = SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD)

    left = service.head(
        HeadRequest(selector, "helmet-alpha", ("face-shield-alpha", "shield-insert-alpha")),
        ExecutionControl.start(),
    )
    right = service.head(
        HeadRequest(selector, "helmet-alpha", ("shield-insert-alpha", "face-shield-alpha")),
        ExecutionControl.start(),
    )

    assert left.domain == right.domain
    domain = _domain(left)
    assert domain["compatible"] is False
    assert {row["code"] for row in domain["rejections"]} >= {"category_conflict", "slot_conflict"}


def test_head_taxonomy_incomplete_save_and_cancel_fail_before_publication() -> None:
    error = data_error("head_taxonomy_incomplete", "taxonomy incomplete")
    service, _provider = _head_service(taxonomy_error=error)
    request = HeadRequest(SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD), "helmet-alpha")
    with pytest.raises(LoadoutApplicationError) as missing:
        service.head(request, ExecutionControl.start())
    assert (missing.value.code, missing.value.exit_code) == ("head_taxonomy_incomplete", 3)

    normal, provider = _head_service()
    control = ExecutionControl.start()
    control.stop_token.request_stop(CancellationReason.EXPLICIT)
    with pytest.raises(LoadoutApplicationError) as cancelled:
        normal.head(request, control)
    assert cancelled.value.code == "loadout_cancelled"
    assert provider.calls == 0

    persisted = replace(request, output=OutputOptions(SaveRequest("not-allowed")))
    with pytest.raises(LoadoutApplicationError) as rejected:
        normal.head(persisted, ExecutionControl.start())
    assert rejected.value.code == "loadout_head_persistence_unsupported"

    clock_calls = 0

    def expired_clock() -> float:
        nonlocal clock_calls
        clock_calls += 1
        return 0.0 if clock_calls == 1 else 11.0

    with pytest.raises(LoadoutApplicationError) as deadline:
        normal.head(request, ExecutionControl.start(10, clock=expired_clock))
    assert deadline.value.code == "loadout_deadline_exceeded"
    assert provider.calls == 0


def test_optimize_golden_budget_exact_minus_one_and_deterministic_tie() -> None:
    service, _snapshot_port, request = _optimize_service()
    exact = service.optimize(request, ExecutionControl.start())
    exact_domain = _domain(exact)
    exact_items = [row["itemId"] for row in exact_domain["tree"]["items"]]
    assert exact.status.value == "OPTIMAL"
    assert exact_items == ["gun-root", "muzzle-brake", "optic-precision"]
    assert exact_domain["tree"]["actualCostRUB"] == 90_000

    minus_service, _minus_snapshot, minus_request = _optimize_service(budget=89_999)
    minus = minus_service.optimize(minus_request, ExecutionControl.start())
    minus_domain = _domain(minus)
    minus_items = [row["itemId"] for row in minus_domain["tree"]["items"]]
    assert minus_items == ["gun-root", "muzzle-brake", "optic-basic"]
    assert minus_domain["tree"]["actualCostRUB"] == 70_000

    reversed_service, _reversed_snapshot, reversed_request = _optimize_service(reverse=True)
    reversed_result = reversed_service.optimize(reversed_request, ExecutionControl.start())
    assert _domain(reversed_result)["tree"] == exact_domain["tree"]


def test_optimize_allow_unpriced_returns_honest_feasible_and_rejects_persistence() -> None:
    service, snapshot_port, request = _optimize_service(
        budget=None,
        unpriced_precision=True,
    )
    request = replace(
        request,
        specification=replace(
            request.specification,
            constraints=replace(
                request.specification.constraints,
                required_category_ids=("precision",),
                allow_unpriced=True,
            ),
        ),
    )

    result = service.optimize(request, ExecutionControl.start())
    domain = _domain(result)

    assert result.status is SolverStatus.FEASIBLE
    assert "procurement_incomplete" in result.incomplete_reasons
    assert domain["tree"]["actualCostRUB"] is None
    assert domain["tree"]["knownActualCostRUB"] == 40_000
    assert domain["tree"]["unpricedBatchCount"] == 1
    assert domain["storage"] is None
    assert domain["solution"]["netCostRUB"] is None
    assert domain["solution"]["knownNetCostRUB"] == 40_000
    assert domain["solution"]["unpricedBatchCount"] == 1
    assert any(value.startswith("unpriced_batch:") for value in result.warnings)

    frozen_before_rejection = snapshot_port.freeze_calls
    persisted = replace(
        request,
        output=OutputOptions(
            SaveRequest("unpriced-not-storable"),
            (ExportRequest(ExportFormat.JSON, "unpriced-must-not-export.json"),),
        ),
    )
    with pytest.raises(LoadoutApplicationError) as rejected:
        service.optimize(persisted, ExecutionControl.start())
    assert rejected.value.code == "loadout_unpriced_persistence_unsupported"
    assert snapshot_port.freeze_calls == frozen_before_rejection


def test_unpriced_policy_filters_before_solving_and_caps_only_known_cost() -> None:
    service, _, request = _optimize_service(budget=40000, unpriced_precision=True)

    def solve(allow: bool, amount: int) -> LoadoutApplicationResult:
        constraints = replace(
            request.specification.constraints,
            budget_max_rub=amount,
            allow_unpriced=allow,
            required_category_ids=("precision",),
        )
        return service.optimize(
            replace(request, specification=replace(request.specification, constraints=constraints)),
            ExecutionControl.start(),
        )

    assert solve(False, 40000).status is SolverStatus.INFEASIBLE
    result = solve(True, 40000)
    assert result.status is SolverStatus.FEASIBLE
    assert "unpriced_total_may_exceed_budget" in result.warnings
    d = _domain(result)
    assert d["storage"] is None and d["tree"]["actualCostRUB"] is None
    assert d["tree"]["knownActualCostRUB"] == 40000
    assert len(d["tree"]["display"]["nodes"]) == len(d["tree"]["items"])
    with pytest.raises(LoadoutApplicationError) as under:
        solve(True, 39999)
    assert under.value.code == "loadout_solver_unknown"


def test_explicit_ownership_and_purchase_change_budget_and_echo() -> None:
    service, _snapshot_port, request = _optimize_service(budget=90_000, root_price=100_000)
    owned = service.optimize(request, ExecutionControl.start())
    owned_domain = _domain(owned)
    assert owned_domain["tree"]["actualCostRUB"] == 90_000
    assert owned_domain["tree"]["rootProcurementPolicy"] == "owned"
    owned_operation = cast(dict[str, object], owned.request.to_dict()["operation"])
    assert owned_operation["rootProcurementPolicy"] == "owned"
    assert all(row["sourceId"] != "route-gun-root" for row in owned_domain["solution"]["procurementBatches"])

    unavailable_service, _unavailable_snapshot, unavailable_request = _optimize_service(budget=None)
    with pytest.raises(LoadoutApplicationError) as unavailable_root:
        unavailable_service.optimize(
            replace(unavailable_request, root_procurement_policy=RootProcurementPolicy.INCLUDE),
            ExecutionControl.start(),
        )
    assert unavailable_root.value.code == "loadout_solver_unknown"

    include_request = replace(
        request,
        specification=replace(
            request.specification,
            constraints=replace(request.specification.constraints, budget_max_rub=190_000),
        ),
        root_procurement_policy=RootProcurementPolicy.INCLUDE,
    )
    included = service.optimize(include_request, ExecutionControl.start())
    included_domain = _domain(included)
    assert included_domain["tree"]["actualCostRUB"] == 190_000
    assert included_domain["tree"]["rootProcurementPolicy"] == "include"
    included_operation = cast(dict[str, object], included.request.to_dict()["operation"])
    assert included_operation["rootProcurementPolicy"] == "include"
    root_batch_id = included_domain["solution"]["rootProcurementBatchId"]
    assert root_batch_id is not None
    assert (
        next(
            row["costRUB"]
            for row in included_domain["solution"]["procurementBatches"]
            if row["batchId"] == root_batch_id
        )
        == 100_000
    )
    assert (
        next(
            row["procurementBatchId"] for row in included_domain["storage"]["nodes"] if row["parentInstanceId"] is None
        )
        == root_batch_id
    )

    minus_one = replace(
        include_request,
        specification=replace(
            include_request.specification,
            constraints=replace(include_request.specification.constraints, budget_max_rub=189_999),
        ),
    )
    cheaper = service.optimize(minus_one, ExecutionControl.start())
    assert _domain(cheaper)["tree"]["actualCostRUB"] == 170_000


def test_optimize_include_root_consumes_shared_procurement_capacity() -> None:
    items = (
        CatalogItemDTO(
            "root-shared",
            1,
            1,
            1,
            (),
            item_types=("gun",),
            slots=(CatalogSlotDTO("required-part", True, ("part-shared",)),),
            scaled_attributes=(("ergonomics", 0), ("recoil", 0)),
        ),
        CatalogItemDTO(
            "part-shared",
            1,
            1,
            1,
            (),
            scaled_attributes=(("ergonomics", 0), ("recoil", 0)),
        ),
        CatalogItemDTO("shared-token", 1, 1, 1, ()),
    )
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(TraderCashOffer("pve", "shared-token", "route-shared-token", "mechanic", 10, buy_limit=1),),
        barters=(
            BarterOffer(
                "pve",
                "root-shared",
                "barter-root-shared",
                "mechanic",
                1,
                (BarterRequirement("shared-token", 1),),
            ),
            BarterOffer(
                "pve",
                "part-shared",
                "barter-part-shared",
                "mechanic",
                1,
                (BarterRequirement("shared-token", 1),),
            ),
        ),
    )
    snapshot = _snapshot(_catalog(items, attributes_complete=True), graph, SnapshotCapabilityProfile.OPTIMIZATION)
    service = _kernel(
        _SnapshotPort({SnapshotCapabilityProfile.OPTIMIZATION: snapshot}),
        {LoadoutCommand.OPTIMIZE: build_optimize_operation_binding(ProductionSolverAdapter())},
    )
    owned_request = OptimizeRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
        OptimizeSpec("root-shared"),
        root_procurement_policy=RootProcurementPolicy.OWNED,
    )
    assert service.optimize(owned_request, ExecutionControl.start()).status is SolverStatus.OPTIMAL

    included_request = replace(owned_request, root_procurement_policy=RootProcurementPolicy.INCLUDE)
    included = service.optimize(included_request, ExecutionControl.start())
    assert included.status is SolverStatus.INFEASIBLE
    assert _domain(included)["feasible"] is False


def test_price_check_is_bound_to_the_exact_frozen_request_and_solution() -> None:
    service, snapshots, request = _optimize_service(unpriced_precision=True)
    request = replace(
        request,
        specification=replace(
            request.specification,
            recoil_weight_milli=0,
            constraints=replace(request.specification.constraints, allow_unpriced=True),
        ),
    )
    result = service.optimize(request, ExecutionControl.start())
    assert result.status is SolverStatus.OPTIMAL
    assert "price_gaps_proven_irrelevant" in {d.code for d in result.diagnostics}
    assert not result.incomplete_reasons
    # A copied JSON proof flag cannot substitute for the run's bound check.
    snapshot = snapshots.freeze(request.snapshot)
    check = OptimizeRevalidator().revalidate(request, snapshot, CanonicalResult("optimize", result.domain))
    assert not check.valid
    assert "loadout_proof_projection_mismatch" in {d.code for d in check.diagnostics}


def test_optimize_required_category_missing_route_and_nonoptimal_honesty() -> None:
    service, _snapshot_port, request = _optimize_service()
    required = replace(
        request,
        specification=replace(
            request.specification,
            constraints=replace(request.specification.constraints, required_category_ids=("precision",)),
        ),
    )
    selected = service.optimize(required, ExecutionControl.start())
    assert "optic-precision" in _domain(selected)["solution"]["selectedItemIds"]

    missing_service, _missing_snapshot, missing_request = _optimize_service(missing_precision=True)
    missing_required = replace(
        missing_request,
        specification=replace(
            missing_request.specification,
            constraints=replace(missing_request.specification.constraints, required_category_ids=("precision",)),
        ),
    )
    with pytest.raises(LoadoutApplicationError) as missing_route:
        missing_service.optimize(missing_required, ExecutionControl.start())
    assert (missing_route.value.code, missing_route.value.exit_code) == ("loadout_solver_unknown", 4)
    parameters = missing_route.value.parameters.to_dict()
    assert parameters["procurementComplete"] is False
    assert "procurement_choice_missing:optic-precision" in cast(list[str], parameters["diagnosticCodes"])

    feasible_service, _feasible_snapshot, feasible_request = _optimize_service(solver=_FeasibleSolver())
    feasible = feasible_service.optimize(feasible_request, ExecutionControl.start())
    assert feasible.status.value == "FEASIBLE"
    assert "optimality_not_proven" in feasible.incomplete_reasons
    assert feasible.persistence.saved is False


@pytest.mark.parametrize(
    ("required_item_ids", "excluded_item_ids"),
    [(("optic-basic",), ()), ((), ("optic-precision",))],
)
def test_optimize_prunes_impossible_unpriced_optic_before_proving_budget(
    required_item_ids: tuple[str, ...], excluded_item_ids: tuple[str, ...]
) -> None:
    service, _, request = _optimize_service(missing_precision=True)
    constraints = replace(
        request.specification.constraints,
        budget_max_rub=70_000,
        required_item_ids=required_item_ids,
        excluded_item_ids=excluded_item_ids,
    )
    constrained = replace(request, specification=replace(request.specification, constraints=constraints))
    exact = service.optimize(constrained, ExecutionControl.start())
    assert exact.status is SolverStatus.OPTIMAL
    assert _domain(exact)["tree"]["actualCostRUB"] == 70_000
    below = replace(
        constrained,
        specification=replace(constrained.specification, constraints=replace(constraints, budget_max_rub=69_999)),
    )
    infeasible = service.optimize(below, ExecutionControl.start())
    assert infeasible.status is SolverStatus.INFEASIBLE
    assert _domain(infeasible)["feasible"] is False


def test_optimize_keeps_root_alternatives_when_required_part_has_nested_placement() -> None:
    root, *parts = _optimize_items()
    mount = CatalogItemDTO(
        "side-mount",
        1,
        1,
        1,
        (),
        slots=(CatalogSlotDTO("secondary-optic", False, ("optic-basic",)),),
    )
    root = replace(root, slots=(*root.slots, CatalogSlotDTO("side", False, ("side-mount",))))
    graph = _optimize_graph()
    graph = replace(
        graph,
        trader_cash_offers=(
            *graph.trader_cash_offers,
            TraderCashOffer("pve", "side-mount", "route-mount", "mechanic", 1),
        ),
    )
    snapshot = _snapshot(
        _catalog((root, *parts, mount), attributes_complete=True), graph, SnapshotCapabilityProfile.OPTIMIZATION
    )
    service = _kernel(
        _SnapshotPort({SnapshotCapabilityProfile.OPTIMIZATION: snapshot}),
        {LoadoutCommand.OPTIMIZE: build_optimize_operation_binding(ProductionSolverAdapter())},
    )
    request = OptimizeRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
        OptimizeSpec("gun-root", LoadoutConstraints(budget_max_rub=120_001, required_item_ids=("optic-basic",))),
        root_procurement_policy=RootProcurementPolicy.OWNED,
    )
    result = service.optimize(request, ExecutionControl.start())
    assert result.status is SolverStatus.OPTIMAL
    assert set(_domain(result)["solution"]["selectedItemIds"]) == {
        "muzzle-brake",
        "optic-basic",
        "optic-precision",
        "side-mount",
    }


def test_optimize_production_solver_enforces_cross_branch_route_capacity() -> None:
    snapshot = _shared_capacity_snapshot()
    snapshots = _SnapshotPort({SnapshotCapabilityProfile.OPTIMIZATION: snapshot})
    service = _kernel(
        snapshots,
        {LoadoutCommand.OPTIMIZE: build_optimize_operation_binding(ProductionSolverAdapter())},
    )
    request = OptimizeRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
        OptimizeSpec("capacity-root", LoadoutConstraints(budget_max_rub=100)),
        root_procurement_policy=RootProcurementPolicy.OWNED,
    )

    result = service.optimize(request, ExecutionControl.start())

    assert result.status.value == "INFEASIBLE"
    assert _domain(result)["feasible"] is False
    proof = _domain(result)["proof"]
    assert proof["status"] == "INFEASIBLE"
    assert proof["candidateComplete"] is True
    assert proof["procurementComplete"] is True


def test_optimize_snapshot_drift_cancel_and_revalidation_block_delivery() -> None:
    delivery = _RecordingDelivery()
    service, snapshot_port, request = _optimize_service(delivery=delivery)
    snapshot_port.drift = True
    with pytest.raises(LoadoutApplicationError) as drift:
        service.optimize(request, ExecutionControl.start())
    assert drift.value.code == "loadout_snapshot_drift"
    assert not delivery.candidates

    service, _snapshot_port, request = _optimize_service(delivery=delivery)
    control = ExecutionControl.start()
    control.stop_token.request_stop(CancellationReason.EXPLICIT)
    with pytest.raises(LoadoutApplicationError) as cancelled:
        service.optimize(request, control)
    assert cancelled.value.code == "loadout_cancelled"
    assert not delivery.candidates

    binding = build_optimize_operation_binding(ProductionSolverAdapter())
    corrupt = replace(binding, canonical=_CorruptCanonicalizer())
    snapshot = _snapshot(
        _catalog(_optimize_items(), attributes_complete=True),
        _optimize_graph(),
        SnapshotCapabilityProfile.OPTIMIZATION,
    )
    corrupt_service = _kernel(
        _SnapshotPort({SnapshotCapabilityProfile.OPTIMIZATION: snapshot}),
        {LoadoutCommand.OPTIMIZE: corrupt},
        delivery,
    )
    with pytest.raises(LoadoutApplicationError) as failed:
        corrupt_service.optimize(request, ExecutionControl.start())
    assert failed.value.code == "loadout_revalidation_failed"
    assert not delivery.candidates


def _result_database(path: Path) -> DatabaseManager:
    manager = DatabaseManager(path)
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active) "
            "VALUES ('catalog-t20','legacy','content','numeric',1,'fixture','2026-09-29',1)"
        )
        for item in _optimize_items():
            digest = hashlib.sha256(item.item_id.encode()).hexdigest()
            connection.execute(
                "INSERT INTO catalog_items(revision_id,item_id,content_sha256,source_path,raw_json,width,height,"
                "stack_max_size) VALUES (?,?,?,?,?,?,?,?)",
                ("catalog-t20", item.item_id, digest, f"{item.item_id}.json", "{}", 1, 1, 1),
            )
        connection.execute(
            "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
            "source_fetched_at,source_label,published_at,active) "
            "VALUES ('economy-t20','catalog-t20','pve','eco','2026-09-29','fixture','2026-09-29',1)"
        )
        connection.commit()
    return manager


def test_optimize_explicit_save_and_export_use_atomic_t13_delivery(tmp_path: Path) -> None:
    manager = _result_database(tmp_path / "t20.sqlite3")
    target = tmp_path / "optimized.json"
    delivery = LoadoutResultDeliveryAdapter(LoadoutResultFacade.from_database(manager))
    service, _snapshot_port, request = _optimize_service(delivery=delivery)
    request = replace(
        request,
        output=OutputOptions(
            SaveRequest("t20-save-export"),
            (ExportRequest(ExportFormat.JSON, str(target)),),
        ),
    )

    result = service.optimize(request, ExecutionControl.start())

    assert result.persistence.saved is True
    assert result.persistence.result_id is not None
    assert [row.format for row in result.exports] == [ExportFormat.JSON]
    assert target.exists()
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert exported["summary"]["resultId"] == result.persistence.result_id

    included_target = tmp_path / "optimized-with-root.json"
    included_service, _included_snapshot, included_request = _optimize_service(
        budget=190_000,
        root_price=100_000,
        delivery=delivery,
    )
    included_request = replace(
        included_request,
        root_procurement_policy=RootProcurementPolicy.INCLUDE,
        output=OutputOptions(
            SaveRequest("t20-save-export-root"),
            (ExportRequest(ExportFormat.JSON, str(included_target)),),
        ),
    )
    included = included_service.optimize(included_request, ExecutionControl.start())
    assert included.persistence.saved is True
    assert _domain(included)["tree"]["actualCostRUB"] == 190_000
    assert included_target.exists()


def test_command_fragments_parse_dispatch_and_render_one_frozen_result() -> None:
    head_parser = argparse.ArgumentParser()
    register_loadout_head_command(head_parser.add_subparsers(dest="loadout_command", required=True))
    head_args = head_parser.parse_args(
        ["head", "helmet-alpha", "--mode", "pve", "--item", "face-shield-alpha", "--item", "shield-insert-alpha"]
    )
    head_service, _provider = _head_service()
    head_payload = dispatch_loadout_head_command(head_args, head_service)
    assert head_payload["command"] == "head"
    head_result = head_service.head(
        HeadRequest(
            SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD),
            "helmet-alpha",
            ("face-shield-alpha", "shield-insert-alpha"),
        ),
        ExecutionControl.start(),
    )
    assert isinstance(head_result, HeadApplicationResult)
    assert json.loads(render_head_result(head_result, "json")) == head_result.to_dict()
    assert "compatible: yes" in render_head_result(head_result, "human")

    optimize_parser = argparse.ArgumentParser()
    register_loadout_optimize_command(optimize_parser.add_subparsers(dest="loadout_command", required=True))
    optimize_args = optimize_parser.parse_args(
        [
            "optimize",
            "gun-root",
            "--mode",
            "pve",
            "--root-owned",
            "--budget",
            "90000",
            "--require-category",
            "precision",
        ]
    )
    optimize_service, _snapshot_port, _request = _optimize_service()
    optimize_payload = dispatch_loadout_optimize_command(optimize_args, optimize_service)
    assert optimize_payload["command"] == "optimize"
    optimize_result = optimize_service.optimize(
        OptimizeRequest(
            SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
            OptimizeSpec(
                "gun-root",
                LoadoutConstraints(budget_max_rub=90_000, required_category_ids=("precision",)),
            ),
            root_procurement_policy=RootProcurementPolicy.OWNED,
        ),
        ExecutionControl.start(),
    )
    assert isinstance(optimize_result, LoadoutApplicationResult)
    assert json.loads(render_optimize_result(optimize_result, "json")) == optimize_result.to_dict()
    assert "actualCostRUB: 90000" in render_optimize_result(optimize_result, "human")


def test_command_fragments_are_strict_and_parse_explicit_root_procurement() -> None:
    head_parser = argparse.ArgumentParser()
    register_loadout_head_command(head_parser.add_subparsers(dest="loadout_command", required=True))
    with pytest.raises(SystemExit):
        head_parser.parse_args(["head", "helmet-alpha", "--mo", "pve"])

    optimize_parser = argparse.ArgumentParser()
    register_loadout_optimize_command(optimize_parser.add_subparsers(dest="loadout_command", required=True))
    for abbreviated in ("--bud", "--recoil-weight", "--rules-v"):
        with pytest.raises(SystemExit):
            optimize_parser.parse_args(["optimize", "gun-root", "--mode", "pve", abbreviated, "1"])

    base = ["optimize", "gun-root", "--mode", "pve"]
    with pytest.raises(SystemExit):
        optimize_parser.parse_args([*base, "--include-root"])
    owned = optimize_parser.parse_args([*base, "--root-owned", "--time-limit", "80"])
    assert owned.time_limit_seconds == 80
    assert optimize_request_from_namespace(owned).root_procurement_policy is RootProcurementPolicy.OWNED
    args = optimize_parser.parse_args(base)
    assert args.time_limit_seconds == 40 and args.root_owned is False
    request = optimize_request_from_namespace(args)
    assert request.root_procurement_policy is RootProcurementPolicy.INCLUDE
    operation = cast(dict[str, object], request.to_dict()["operation"])
    assert operation["rootProcurementPolicy"] == "include"


def test_command_fragments_map_invalid_arguments_and_application_errors(tmp_path: Path) -> None:
    head_parser = argparse.ArgumentParser()
    register_loadout_head_command(head_parser.add_subparsers(dest="loadout_command", required=True))
    head_args = head_parser.parse_args(["head", "helmet-alpha", "--mode", "pve"])
    head_service, _provider = _head_service()

    with pytest.raises(AppError) as invalid_head:
        head_request_from_namespace(_namespace(head_args, helmet_id=""))
    assert invalid_head.value.code == "loadout_head_arguments_invalid"
    with pytest.raises(AppError) as head_timeout:
        dispatch_loadout_head_command(_namespace(head_args, time_limit_seconds=0.01), head_service)
    assert head_timeout.value.code == "loadout_head_arguments_invalid"
    failing_head, _failing_provider = _head_service(
        taxonomy_error=data_error("head_taxonomy_incomplete", "taxonomy incomplete")
    )
    with pytest.raises(AppError) as head_application:
        dispatch_loadout_head_command(head_args, failing_head)
    assert (head_application.value.code, head_application.value.exit_code) == ("head_taxonomy_incomplete", 3)

    valid_head = head_service.head(
        HeadRequest(SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD), "helmet-alpha"),
        ExecutionControl.start(),
    )
    with pytest.raises(ValueError, match="human or json"):
        render_head_result(valid_head, "xml")

    optimize_parser = argparse.ArgumentParser()
    register_loadout_optimize_command(optimize_parser.add_subparsers(dest="loadout_command", required=True))
    invalid_rows = (
        ["optimize", "gun-root", "--mode", "pve", "--min-attribute", "broken"],
        ["optimize", "gun-root", "--mode", "pve", "--min-attribute", "recoil=nope"],
        [
            "optimize",
            "gun-root",
            "--mode",
            "pve",
            "--min-attribute",
            "recoil=1",
            "--min-attribute",
            "recoil=2",
        ],
    )
    for argv in invalid_rows:
        with pytest.raises(AppError) as invalid_optimize:
            optimize_request_from_namespace(optimize_parser.parse_args(argv))
        assert invalid_optimize.value.code == "loadout_optimize_arguments_invalid"

    for flag in ("--save", "--export-json", "--export-markdown"):
        with pytest.raises(SystemExit):
            optimize_parser.parse_args(["optimize", "gun-root", "--mode", "pve", flag, "removed"])

    optimize_service, _snapshot_port, _request = _optimize_service()
    base_args = optimize_parser.parse_args(["optimize", "gun-root", "--mode", "pve"])
    with pytest.raises(AppError) as optimize_timeout:
        dispatch_loadout_optimize_command(_namespace(base_args, time_limit_seconds=0.01), optimize_service)
    assert optimize_timeout.value.code == "loadout_optimize_arguments_invalid"

    missing_service, _missing_snapshot, _missing_request = _optimize_service(missing_precision=True)
    missing_args = optimize_parser.parse_args(
        ["optimize", "gun-root", "--mode", "pve", "--root-owned", "--require-category", "precision"]
    )
    with pytest.raises(AppError) as optimize_application:
        dispatch_loadout_optimize_command(missing_args, missing_service)
    assert (optimize_application.value.code, optimize_application.value.exit_code) == ("loadout_solver_unknown", 4)

    infeasible_service, _infeasible_snapshot, infeasible_request = _optimize_service(budget=1)
    infeasible = infeasible_service.optimize(infeasible_request, ExecutionControl.start())
    assert "solutionId: -" in render_optimize_result(infeasible, "human")
    with pytest.raises(ValueError, match="human or json"):
        render_optimize_result(infeasible, "xml")


def test_head_binding_defensive_contracts_are_fail_closed() -> None:
    snapshot = _snapshot(
        _catalog(_head_items(), attributes_complete=False), EconomyGraph("pve"), SnapshotCapabilityProfile.HEAD
    )
    optimize_snapshot = _snapshot(
        _catalog(_optimize_items(), attributes_complete=True),
        _optimize_graph(),
        SnapshotCapabilityProfile.OPTIMIZATION,
    )
    provider = _TaxonomyProvider(_versioned_taxonomy())
    binding = build_head_operation_binding(provider)
    request = HeadRequest(SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD), "helmet-alpha")
    optimize_request = OptimizeRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
        OptimizeSpec("gun-root"),
    )

    with pytest.raises(LoadoutPortError, match="loadout_head_request_required"):
        binding.validator.validate(optimize_request)
    wrong_capability = HeadRequest(SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD), "helmet-alpha")
    object.__setattr__(
        wrong_capability,
        "snapshot",
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
    )
    with pytest.raises(LoadoutPortError, match="loadout_head_capability_required"):
        binding.validator.validate(wrong_capability)
    with pytest.raises(LoadoutPortError, match="loadout_head_request_required"):
        binding.model.build(optimize_request, snapshot)
    with pytest.raises(LoadoutPortError, match="loadout_head_snapshot_mismatch"):
        binding.model.build(request, optimize_snapshot)

    mismatched = _TaxonomyProvider(replace(_versioned_taxonomy(), catalog_revision="other"))
    with pytest.raises(LoadoutPortError, match="head_taxonomy_context_mismatch"):
        build_head_operation_binding(mismatched).model.build(request, snapshot)

    taxonomy = _versioned_taxonomy()
    payload = FrozenJsonObject.from_mapping({"operation": request.to_dict()["operation"]})
    with pytest.raises(ValueError, match="head command"):
        HeadOperationModel(LoadoutCommand.OPTIMIZE, snapshot.context_identity, payload, (), taxonomy)
    with pytest.raises(ValueError, match="head items"):
        HeadOperationModel(
            LoadoutCommand.HEAD,
            snapshot.context_identity,
            payload,
            cast(tuple[CatalogItemDTO, ...], []),
            taxonomy,
        )
    with pytest.raises(ValueError, match="head taxonomy"):
        HeadOperationModel(
            LoadoutCommand.HEAD,
            snapshot.context_identity,
            payload,
            (),
            cast(VersionedHeadTaxonomy, object()),
        )
    with pytest.raises(ValueError, match="frozen context"):
        HeadOperationModel(
            LoadoutCommand.HEAD,
            "different-context",
            payload,
            (),
            taxonomy,
        )

    model = binding.model.build(request, snapshot)
    deadline = MonotonicDeadline.start()
    sink = NullProgressSink()
    with pytest.raises(LoadoutPortError, match="loadout_head_model_required"):
        binding.solver.solve(
            OperationModel(LoadoutCommand.HEAD, snapshot.context_identity, FrozenJsonObject()),
            deadline=deadline,
            stop_token=StopToken(),
            progress_sink=sink,
        )
    stopped = StopToken()
    stopped.request_stop(CancellationReason.EXPLICIT)
    assert (
        binding.solver.solve(model, deadline=deadline, stop_token=stopped, progress_sink=sink).status
        is SolverStatus.CANCELLED
    )
    expired = MonotonicDeadline(0.0, 10.0, 10, lambda: 11.0)
    assert (
        binding.solver.solve(model, deadline=expired, stop_token=StopToken(), progress_sink=sink).status
        is SolverStatus.UNKNOWN
    )
    for malformed in (
        FrozenJsonObject(),
        FrozenJsonObject.from_mapping({"operation": []}),
        FrozenJsonObject.from_mapping({"operation": {"helmetId": 1, "selectedItemIds": []}}),
    ):
        bad_model = replace(cast(HeadOperationModel, model), payload=malformed)
        with pytest.raises(LoadoutPortError):
            binding.solver.solve(
                bad_model,
                deadline=deadline,
                stop_token=StopToken(),
                progress_sink=sink,
            )

    terminal = SolverOutcome(SolverStatus.INFEASIBLE, None, None, True, True, True)
    with pytest.raises(LoadoutPortError, match="loadout_head_outcome_missing"):
        binding.canonical.build(request, snapshot, terminal)
    with pytest.raises(LoadoutPortError, match="loadout_head_outcome_missing"):
        binding.canonical.build(optimize_request, snapshot, terminal)
    with pytest.raises(LoadoutPortError, match="loadout_head_request_required"):
        binding.revalidator.revalidate(optimize_request, snapshot, CanonicalResult("head", FrozenJsonObject()))
    mismatch = binding.revalidator.revalidate(request, snapshot, CanonicalResult("head", FrozenJsonObject()))
    assert mismatch.valid is False
    assert [row.code for row in mismatch.diagnostics] == ["head_revalidation_mismatch"]


def test_optimize_binding_validation_and_projection_errors_are_structured() -> None:
    binding = build_optimize_operation_binding(ProductionSolverAdapter())
    service, snapshots, request = _optimize_service()
    snapshot = snapshots.snapshots[SnapshotCapabilityProfile.OPTIMIZATION]
    head_request = HeadRequest(SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD), "helmet-alpha")
    with pytest.raises(LoadoutPortError, match="loadout_optimize_request_required"):
        binding.validator.validate(head_request)
    wrong_capability = OptimizeRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
        request.specification,
    )
    object.__setattr__(wrong_capability, "snapshot", SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD))
    with pytest.raises(LoadoutPortError, match="loadout_optimize_capability_required"):
        binding.validator.validate(wrong_capability)
    unsupported_objective = replace(
        request,
        specification=replace(request.specification, objective_version="future-objective"),
    )
    with pytest.raises(LoadoutPortError, match="loadout_objective_version_unsupported"):
        binding.validator.validate(unsupported_objective)
    constrained = replace(
        request,
        specification=replace(
            request.specification,
            constraints=replace(
                request.specification.constraints, attribute_constraints=(AttributeConstraint("weight", 1, None),)
            ),
        ),
    )
    with pytest.raises(LoadoutPortError, match="loadout_attribute_unsupported"):
        binding.validator.validate(constrained)

    with pytest.raises(LoadoutPortError, match="loadout_optimize_request_required"):
        binding.model.build(head_request, snapshot)
    head_snapshot = _snapshot(
        _catalog(_head_items(), attributes_complete=False), EconomyGraph("pve"), SnapshotCapabilityProfile.HEAD
    )
    with pytest.raises(LoadoutPortError, match="loadout_optimize_snapshot_mismatch"):
        binding.model.build(request, head_snapshot)
    missing_root = replace(request, specification=replace(request.specification, root_item_id="missing-root"))
    with pytest.raises(LoadoutApplicationError) as missing:
        service.optimize(missing_root, ExecutionControl.start())
    assert missing.value.code == "loadout_root_item_missing"
    conflict_constraints = LoadoutConstraints(budget_max_rub=90_000)
    object.__setattr__(conflict_constraints, "required_item_ids", ("optic-basic",))
    object.__setattr__(conflict_constraints, "excluded_item_ids", ("optic-basic",))
    conflict = replace(
        request,
        specification=replace(request.specification, constraints=conflict_constraints),
    )
    with pytest.raises(LoadoutApplicationError) as required_excluded:
        service.optimize(conflict, ExecutionControl.start())
    assert required_excluded.value.code == "loadout_required_excluded_conflict"


def test_optimize_solver_canonical_and_revalidation_defenses() -> None:
    binding = build_optimize_operation_binding(ProductionSolverAdapter())
    service, snapshots, request = _optimize_service()
    snapshot = snapshots.snapshots[SnapshotCapabilityProfile.OPTIMIZATION]
    deadline = MonotonicDeadline.start()
    sink = NullProgressSink()
    with pytest.raises(LoadoutPortError, match="loadout_production_model_required"):
        binding.solver.solve(
            OperationModel(LoadoutCommand.OPTIMIZE, snapshot.context_identity, FrozenJsonObject()),
            deadline=deadline,
            stop_token=StopToken(),
            progress_sink=sink,
        )

    category_request = replace(
        request,
        specification=replace(
            request.specification,
            constraints=replace(request.specification.constraints, required_category_ids=("precision",)),
        ),
    )
    category_model = binding.model.build(category_request, snapshot)
    stopped = StopToken()
    stopped.request_stop(CancellationReason.EXPLICIT)
    stopped_outcome = binding.solver.solve(
        category_model,
        deadline=deadline,
        stop_token=stopped,
        progress_sink=sink,
    )
    assert stopped_outcome.status is SolverStatus.CANCELLED

    absent_category = replace(
        request,
        specification=replace(
            request.specification,
            constraints=replace(request.specification.constraints, required_category_ids=("absent-category",)),
        ),
    )
    absent_outcome = binding.solver.solve(
        binding.model.build(absent_category, snapshot),
        deadline=deadline,
        stop_token=StopToken(),
        progress_sink=sink,
    )
    assert absent_outcome.status is SolverStatus.INFEASIBLE

    with pytest.raises(LoadoutPortError, match="loadout_optimize_request_required"):
        binding.canonical.build(
            HeadRequest(SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD), "helmet-alpha"),
            snapshot,
            absent_outcome,
        )
    invalid_payload = FrozenJsonObject.from_mapping({"selections": "invalid", "warnings": []})
    with pytest.raises(LoadoutPortError, match="loadout_solution_projection_invalid"):
        binding.canonical.build(
            request,
            snapshot,
            SolverOutcome(SolverStatus.FEASIBLE, invalid_payload, None, False, True, True),
        )

    revalidator = OptimizeRevalidator()
    head_request = HeadRequest(SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD), "helmet-alpha")
    with pytest.raises(LoadoutPortError, match="loadout_optimize_request_required"):
        revalidator.revalidate(head_request, snapshot, CanonicalResult("optimize", FrozenJsonObject()))
    invalid_infeasible = CanonicalResult(
        "optimize",
        FrozenJsonObject.from_mapping({"feasible": False, "proof": {}, "storage": {}}),
    )
    assert revalidator.revalidate(request, snapshot, invalid_infeasible).valid is False
    missing_solution = CanonicalResult("optimize", FrozenJsonObject.from_mapping({"feasible": True}))
    assert revalidator.revalidate(request, snapshot, missing_solution).valid is False
    malformed_solution = CanonicalResult(
        "optimize",
        FrozenJsonObject.from_mapping({"feasible": True, "solution": {"selections": "invalid"}}),
    )
    with pytest.raises(LoadoutPortError, match="loadout_revalidation_projection_invalid"):
        revalidator.revalidate(request, snapshot, malformed_solution)

    valid = service.optimize(request, ExecutionControl.start())
    hostile_constraints = replace(
        request.specification.constraints,
        required_item_ids=("missing-item",),
        excluded_item_ids=("optic-precision",),
        required_category_ids=("missing-category",),
        excluded_category_ids=("precision",),
    )
    hostile_request = replace(
        request,
        specification=replace(request.specification, constraints=hostile_constraints),
    )
    hostile = revalidator.revalidate(
        hostile_request,
        snapshot,
        CanonicalResult("optimize", valid.domain),
    )
    assert hostile.valid is False
    assert {row.code for row in hostile.diagnostics} >= {
        "required_item_missing",
        "excluded_item_selected",
        "required_category_missing",
        "excluded_category_selected",
    }

    valid_domain = _domain(valid)
    corrupt_tree = cast(dict[str, Any], valid_domain["tree"])
    corrupt_tree["actualCostRUB"] = 1
    tree_result = revalidator.revalidate(
        request,
        snapshot,
        CanonicalResult("optimize", FrozenJsonObject.from_mapping(valid_domain)),
    )
    assert tree_result.valid is False
    assert "loadout_tree_projection_mismatch" in {row.code for row in tree_result.diagnostics}

    proof_domain = _domain(valid)
    proof = cast(dict[str, Any], proof_domain["proof"])
    proof.update(
        {
            "status": "FEASIBLE",
            "allStagesOptimal": False,
            "candidateComplete": False,
            "procurementComplete": False,
        }
    )
    proof_result = revalidator.revalidate(
        request,
        snapshot,
        CanonicalResult("optimize", FrozenJsonObject.from_mapping(proof_domain)),
    )
    assert proof_result.valid is False
    assert {row.code for row in proof_result.diagnostics} >= {
        "loadout_candidate_proof_projection_mismatch",
        "loadout_proof_projection_mismatch",
    }


def test_optimize_private_projection_helpers_reject_ambiguous_shapes() -> None:
    with pytest.raises(LoadoutPortError, match="loadout_required_categories_invalid"):
        optimize_service._category_groups(None)
    with pytest.raises(LoadoutPortError, match="loadout_required_categories_invalid"):
        optimize_service._category_groups([[1]])
    assert list(optimize_service._required_item_combinations((("a", "b"),), ("fixed",))) == [
        ("a", "fixed"),
        ("b", "fixed"),
    ]
    assert optimize_service._combine_category_outcomes([], completed=True).status is SolverStatus.UNKNOWN

    payload = FrozenJsonObject.from_mapping(
        {"scoreMicro": 10, "unpricedBatchCount": 0, "netCostRUB": 5, "solutionId": "solution"}
    )
    feasible = optimize_service._combine_category_outcomes(
        [SolverOutcome(SolverStatus.OPTIMAL, payload, 10, True, True, True)],
        completed=False,
    )
    assert feasible.status is SolverStatus.FEASIBLE
    proven_infeasible = optimize_service._combine_category_outcomes(
        [SolverOutcome(SolverStatus.INFEASIBLE, None, 0, True, True, True)],
        completed=True,
    )
    assert proven_infeasible.status is SolverStatus.INFEASIBLE
    unknown = optimize_service._combine_category_outcomes(
        [SolverOutcome(SolverStatus.INFEASIBLE, None, None, False, True, True)],
        completed=True,
    )
    assert unknown.status is SolverStatus.UNKNOWN

    with pytest.raises(ValueError, match="IDs must be unique"):
        optimize_service._capacity_usage([{"capacityId": "same", "units": 1}, {"capacityId": "same", "units": 2}])
    with pytest.raises(ValueError, match="must be a list"):
        optimize_service._sequence({}, "rows")
    with pytest.raises(ValueError, match="rows must be objects"):
        optimize_service._sequence([1], "rows")
    with pytest.raises(ValueError, match="trimmed nonempty"):
        optimize_service._text(" bad ", "text")
    with pytest.raises(ValueError, match="must be an integer"):
        optimize_service._integer(True, "integer")
    assert optimize_service._optional_integer(None, "optional") is None
    with pytest.raises(ValueError, match="string list"):
        optimize_service._string_tuple([1], "strings")


def test_t20_representative_performance_finishes_under_local_gate() -> None:
    service, _snapshot_port, request = _optimize_service()
    result = service.optimize(request, ExecutionControl.start())
    assert result.elapsed_ms < 3_000
