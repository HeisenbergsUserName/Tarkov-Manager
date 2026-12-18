from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Literal, cast

import pytest

from tarkov_optimizer_cli.economy import EconomyGraph, GameMode
from tarkov_optimizer_cli.economy_evidence import PublishedEconomyEvidence
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.loadout_application import (
    LoadoutApplicationError,
    LoadoutApplicationService,
    SensitivityApplicationResult,
)
from tarkov_optimizer_cli.loadout_catalog_repository import LoadedLoadoutCatalog
from tarkov_optimizer_cli.loadout_economy import LoadoutEconomyProjection
from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    ExecutionControl,
    MonotonicDeadline,
    ProgressSink,
    StopToken,
)
from tarkov_optimizer_cli.loadout_model import LoadoutModelMode, ProductionLoadoutModel
from tarkov_optimizer_cli.loadout_ports import (
    CanonicalResult,
    DeliveryCandidate,
    DeliveryReceipt,
    FrozenJsonObject,
    LoadoutPortError,
    OperationModel,
    PersistenceReceipt,
    RevalidationOutcome,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_repository import SensitivityRunDraft
from tarkov_optimizer_cli.loadout_requests import (
    LoadoutApplicationRequest,
    LoadoutCommand,
    LoadoutConstraints,
    OptimizeRequest,
    OptimizeSpec,
    OutputOptions,
    PresetSpec,
    SaveRequest,
    SensitivityAnalysis,
    SensitivityRequest,
)
from tarkov_optimizer_cli.loadout_result_integration import RevalidatedSensitivitySelection
from tarkov_optimizer_cli.loadout_sensitivity_service import (
    CP_SAT_SAFE_INT_MAX,
    CURRENT_LOG_PARAMETER,
    SENSITIVITY_DOMAIN_CONTRACT,
    LoadoutSensitivityService,
    SensitivityAggregateRevalidator,
    SensitivityCanonicalResultBuilder,
    SensitivityEvidenceLedger,
    SensitivityOperationModel,
    SensitivityOperationModelBuilder,
    SensitivityProjection,
    SensitivityReferenceRole,
    SensitivityRequestValidator,
    SensitivityServiceResult,
    SensitivitySweepSolver,
    create_sensitivity_binding,
    current_slider_index_from_snapshot,
)
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshot,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_solver_integration import ProductionOperationModel
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints
from tarkov_optimizer_cli.loadout_validation import LoadoutCatalogProjection


class FakeClock:
    def __init__(self, value: float = 100.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class SnapshotPort:
    def __init__(self) -> None:
        self.frozen: FrozenLoadoutSnapshot | None = None
        self.assertions = 0

    def freeze(self, selector: SnapshotSelector) -> FrozenLoadoutSnapshot:
        context = ComputationContext(
            16,
            cast(GameMode, selector.mode),
            "catalog-1",
            "economy-1",
            selector.profile_revision_id,
            selector.rules_version,
            selector.parameters,
        )
        mode = cast(Literal["pve", "pvp", "pvps"], selector.mode)
        evidence = PublishedEconomyEvidence("economy-1", "catalog-1", mode, "2026-01-01", (), (), ())
        economy = LoadoutEconomyProjection._from_parts_for_test(EconomyGraph(mode), context, None, evidence)
        catalog = LoadedLoadoutCatalog(LoadoutCatalogProjection("catalog-1", (), (), ()), 0)
        self.frozen = FrozenLoadoutSnapshot(
            context,
            catalog,
            economy,
            "2026-01-01",
            selector.capability_profile,
            selector,
        )
        return self.frozen

    def assert_current(self, snapshot: FrozenLoadoutSnapshot) -> None:
        assert snapshot is self.frozen
        self.assertions += 1


class Projector:
    def __init__(self) -> None:
        self.modes: list[LoadoutModelMode] = []

    def project(self, request: SensitivityRequest, snapshot: FrozenLoadoutSnapshot) -> SensitivityProjection:
        mode = (
            LoadoutModelMode.FULL if isinstance(request.specification, OptimizeSpec) else LoadoutModelMode.INCREMENTAL
        )
        self.modes.append(mode)
        model = ProductionLoadoutModel(
            schema_version=16,
            mode=mode,
            catalog_revision_id=snapshot.context.catalog_revision,
            root_item_id=request.specification.root_item_id,
            root_category_ids=("weapon",),
            root_ergonomics_milli=60_000,
            root_recoil_percentage_milli=-20_000,
            root_conflicting_item_ids=(),
            root_conflicting_category_ids=(),
            root_conflicting_slot_ids=(),
            slots=(),
            candidates=(),
            baseline_instances=(),
            capacity_limits=(),
            candidate_complete=True,
            procurement_complete=True,
            incomplete_reasons=(),
        )
        constraints = ProductionSolveConstraints(
            budget_max_rub=request.specification.constraints.budget_max_rub,
            required_item_ids=request.specification.constraints.required_item_ids,
            excluded_item_ids=request.specification.constraints.excluded_item_ids,
        )
        raw_index = dict(snapshot.context.parameters)[CURRENT_LOG_PARAMETER]
        assert isinstance(raw_index, int) and not isinstance(raw_index, bool)
        current_index = raw_index
        return SensitivityProjection(model, constraints, current_index)


type PointBehavior = Callable[[ProductionOperationModel, int], SolverOutcome]


class PointSolver:
    def __init__(self, behavior: PointBehavior | None = None) -> None:
        self.behavior = behavior or self._optimal
        self.calls: list[ProductionOperationModel] = []
        self.deadlines: list[MonotonicDeadline] = []
        self.stop_tokens: list[StopToken] = []

    def solve(
        self,
        model: OperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        del progress_sink
        assert isinstance(model, ProductionOperationModel)
        self.calls.append(model)
        self.deadlines.append(deadline)
        self.stop_tokens.append(stop_token)
        return self.behavior(model, len(self.calls))

    @staticmethod
    def _optimal(model: ProductionOperationModel, call: int) -> SolverOutcome:
        del call
        assert model.sensitivity_point is not None
        budget = model.sensitivity_point.budget_max_rub
        cost = 0 if budget is None else budget
        payload = FrozenJsonObject.from_mapping(
            {
                "solutionId": "same-structure",
                "purchaseCostRUB": cost,
                "netCostRUB": cost - 200_000,
                "ergonomicsMilli": 60_000,
                "recoilPercentageMilli": -20_000,
                "scoreMicro": 1_000_000,
            }
        )
        return SolverOutcome(SolverStatus.OPTIMAL, payload, 1_000_000, True, True, True)


class ReferenceSolver:
    def __init__(self, outcome: SolverOutcome | None = None) -> None:
        self.calls: list[tuple[SensitivityReferenceRole, MonotonicDeadline, StopToken]] = []
        self.outcome = outcome

    def solve_reference(
        self,
        model: SensitivityOperationModel,
        role: SensitivityReferenceRole,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        del progress_sink
        self.calls.append((role, deadline, stop_token))
        if self.outcome is not None:
            return self.outcome
        full = model.projection.production_model.mode is LoadoutModelMode.FULL
        solution_id = "cheapest-reference" if full else "baseline-reference"
        payload = FrozenJsonObject.from_mapping(
            {
                "solutionId": solution_id,
                "purchaseCostRUB": 125_000,
                "netCostRUB": 0,
                "ergonomicsMilli": 55_000,
                "recoilPercentageMilli": -18_000,
                "scoreMicro": 900_000,
            }
        )
        return SolverOutcome(SolverStatus.OPTIMAL, payload, 900_000, True, True, True)


class PointCanonicalizer:
    def build(
        self,
        request: object,
        snapshot: FrozenLoadoutSnapshot,
        outcome: SolverOutcome,
    ) -> CanonicalResult:
        del request
        assert outcome.payload is not None
        payload = outcome.payload.to_dict()
        payload["storage"] = {
            "source": "optimize",
            "solutionId": payload["solutionId"],
            "procurementBatches": [{"batchId": "one-joint-ledger"}],
            "completeTree": True,
            "contextIdentity": snapshot.context_identity,
        }
        return CanonicalResult("loadout_solution", FrozenJsonObject.from_mapping(payload))


class PointRevalidator:
    def revalidate(
        self,
        request: object,
        snapshot: FrozenLoadoutSnapshot,
        result: CanonicalResult,
    ) -> RevalidationOutcome:
        del request, result
        return RevalidationOutcome(True, snapshot.context_identity)


class NoDelivery:
    def deliver(self, candidate: DeliveryCandidate, output: OutputOptions) -> DeliveryReceipt:
        del candidate, output
        raise AssertionError("analysis must never implicitly persist")


class Persistence:
    def __init__(self) -> None:
        self.runs: list[tuple[SensitivityRunDraft, bool, tuple[tuple[str, int], ...]]] = []
        self.selected: list[tuple[DeliveryCandidate, SaveRequest, bool, RevalidatedSensitivitySelection]] = []

    def save_run(
        self,
        draft: SensitivityRunDraft,
        *,
        save_partial: bool,
        independently_revalidated_points: tuple[tuple[str, int], ...],
    ) -> PersistenceReceipt:
        self.runs.append((draft, save_partial, independently_revalidated_points))
        return PersistenceReceipt(True, True, "run-1")

    def save_selected_solution(
        self,
        candidate: DeliveryCandidate,
        request: SaveRequest,
        *,
        save_partial: bool,
        evidence: RevalidatedSensitivitySelection,
    ) -> PersistenceReceipt:
        self.selected.append((candidate, request, save_partial, evidence))
        return PersistenceReceipt(True, True, "selected-1", "run-1")


def request_for(
    *,
    incremental: bool = False,
    budget: bool = True,
    weight: bool = True,
    boundary_count: int = 6,
) -> SensitivityRequest:
    selector = SnapshotSelector(
        "pve",
        SnapshotCapabilityProfile.OPTIMIZATION,
        parameters=((CURRENT_LOG_PARAMETER, 100),),
    )
    constraints = LoadoutConstraints(budget_max_rub=300_000)
    specification: OptimizeSpec | PresetSpec
    if incremental:
        specification = PresetSpec("weapon-1", "preset-1", constraints)
    else:
        specification = OptimizeSpec("weapon-1", constraints)
    return SensitivityRequest(
        selector,
        specification,
        SensitivityAnalysis(
            budget_enabled=budget,
            budget_boundary_count=boundary_count,
            recoil_weight_enabled=weight,
        ),
    )


def service_fixture(
    behavior: PointBehavior | None = None,
    *,
    reference_outcome: SolverOutcome | None = None,
) -> tuple[LoadoutSensitivityService, PointSolver, Persistence, SnapshotPort, Projector]:
    snapshot = SnapshotPort()
    projector = Projector()
    solver = PointSolver(behavior)
    ledger = SensitivityEvidenceLedger()
    binding = create_sensitivity_binding(
        projector,
        solver,
        PointCanonicalizer(),
        PointRevalidator(),
        ReferenceSolver(reference_outcome),
        ledger,
    )
    bindings = {
        command: binding if command is LoadoutCommand.SENSITIVITY else replace(binding, supports_partial=False)
        for command in LoadoutCommand
    }
    application = LoadoutApplicationService(
        snapshot,
        bindings,
        NoDelivery(),
    )
    persistence = Persistence()
    return LoadoutSensitivityService(application, persistence, ledger), solver, persistence, snapshot, projector


def test_full_golden_has_seven_budget_points_201_logical_cells_and_one_deadline() -> None:
    service, solver, _, snapshot, projector = service_fixture()
    control = ExecutionControl.start()

    result = service.analyze(request_for(), control)
    domain = cast(dict[str, object], result.application.domain.to_dict())

    assert result.partial is False
    assert domain["terminalState"] == "complete"
    assert domain["buildMode"] == "full"
    assert domain["approvedPointCount"] == 201 + 7 + 2
    assert domain["solutions"] == {
        "cheapest-reference": {
            "solutionId": "cheapest-reference",
            "ergonomicsMilli": 55_000,
            "recoilPercentageMilli": -18_000,
        },
        "same-structure": {
            "solutionId": "same-structure",
            "ergonomicsMilli": 60_000,
            "recoilPercentageMilli": -20_000,
        },
    }
    budget = cast(dict[str, object], domain["budgetSensitivity"])
    assert budget["pointCount"] == 7
    references = cast(list[dict[str, object]], budget["references"])
    assert [row["role"] for row in references] == ["cheapest_feasible", "unbounded_performance"]
    weight = cast(dict[str, object], domain["recoilWeightSensitivity"])
    assert weight["gridPointCount"] == 201
    assert weight["evaluatedPointCount"] == 3
    assert weight["scanCompleted"] == 201
    assert weight["boundariesProven"] is True
    assert weight["timedOut"] is False
    assert len(cast(list[object], domain["solverRuns"])) == 6
    points = cast(list[dict[str, object]], domain["points"])
    scanned_budget_points = [point for point in points if point.get("role") is None and point["axis"] == "budget"]
    assert scanned_budget_points[0]["changedFromPrevious"] is None
    assert all(point["unchangedFromPrevious"] is True for point in scanned_budget_points[1:])
    assert len(solver.calls) == 5
    assert all(deadline is control.deadline for deadline in solver.deadlines)
    assert all(token is control.stop_token for token in solver.stop_tokens)
    assert projector.modes == [LoadoutModelMode.FULL]
    assert snapshot.assertions == 1


def test_incremental_points_use_net_cost_and_joint_preset_single_ledger() -> None:
    service, solver, _, _, projector = service_fixture()

    result = service.analyze(request_for(incremental=True, weight=False), ExecutionControl.start())
    domain = cast(dict[str, object], result.application.domain.to_dict())
    points = cast(list[dict[str, object]], domain["points"])
    scanned_points = [point for point in points if point.get("role") is None]
    references = [point for point in points if point.get("role") is not None]

    assert domain["buildMode"] == "incremental"
    assert projector.modes == [LoadoutModelMode.INCREMENTAL]
    assert all(call.constraints.allow_joint_preset for call in solver.calls)
    assert all(
        call.sensitivity_point is not None and call.sensitivity_point.allow_joint_preset for call in solver.calls
    )
    # The priority solve precedes the references. Other samples can use
    # the fixture's proven unbounded witness with its negative net cost.
    assert [point["costRUB"] for point in scanned_points] == [
        -200_000,
        -200_000,
        80_000,
        -200_000,
        -200_000,
        -200_000,
        -200_000,
    ]
    assert references[0]["role"] == "official_baseline"
    assert references[0]["referenceOnly"] is True
    assert references[0]["selectable"] is False
    assert references[1]["role"] == "unbounded_performance"
    for point in points:
        point_payload = cast(dict[str, object], point["pointPayload"])
        storage = cast(dict[str, object], point_payload["storage"])
        assert storage["procurementBatches"] == [{"batchId": "one-joint-ledger"}]


def test_timeout_after_one_approved_point_returns_honest_partial_and_requires_save_partial() -> None:
    clock = FakeClock()

    def timeout_after_first(model: ProductionOperationModel, call: int) -> SolverOutcome:
        outcome = PointSolver._optimal(model, call)
        clock.value = 110.0
        return outcome

    service, _, persistence, _, _ = service_fixture(timeout_after_first)
    result = service.analyze(
        request_for(weight=False),
        ExecutionControl.start(10, clock=clock),
    )
    domain = result.application.domain.to_dict()

    assert result.partial is True
    assert result.application.status is SolverStatus.UNKNOWN
    assert domain["terminalState"] == "partial_timeout"
    assert domain["approvedPointCount"] == 1
    assert "deadline_exceeded" in result.application.incomplete_reasons
    assert result.evidence is not None
    approved_point = result.evidence.points[0].point
    with pytest.raises(Exception, match="loadout_partial_save_not_authorized"):
        service.save_run(result, save_partial=False)
    with pytest.raises(LoadoutPortError, match="loadout_partial_save_not_authorized"):
        service.save_selected(
            result,
            axis="budget",
            point_index=approved_point.point_index,
            request=SaveRequest("partial-selected-denied"),
            save_partial=False,
        )

    receipt = service.save_run(result, save_partial=True)
    assert receipt.saved is True
    assert persistence.runs[0][1] is True
    assert persistence.runs[0][2] == (("budget", approved_point.point_index),)
    selected = service.save_selected(
        result,
        axis="budget",
        point_index=approved_point.point_index,
        request=SaveRequest("partial-selected-1"),
        save_partial=True,
    )
    assert selected.saved is True
    assert persistence.selected[0][0].partial is True
    captured_evidence = persistence.selected[0][3]
    assert captured_evidence.revalidation is next(
        point.revalidation for point in result.evidence.points if point.point.point_index == approved_point.point_index
    )
    assert persistence.selected[0][0].domain == next(
        point.canonical.payload
        for point in result.evidence.points
        if point.point.point_index == approved_point.point_index
    )


def test_explicit_cancel_after_one_approved_point_returns_cancelled_partial() -> None:
    control = ExecutionControl.start()

    def cancel_after_first(model: ProductionOperationModel, call: int) -> SolverOutcome:
        outcome = PointSolver._optimal(model, call)
        control.stop_token.request_stop(CancellationReason.EXPLICIT)
        return outcome

    service, solver, _, _, _ = service_fixture(cancel_after_first)
    result = service.analyze(request_for(weight=False), control)

    assert result.partial is True
    assert result.application.status is SolverStatus.CANCELLED
    assert result.application.domain.to_dict()["terminalState"] == "cancelled"
    assert len(solver.calls) == 1


@pytest.mark.parametrize("status", [SolverStatus.FEASIBLE, SolverStatus.UNKNOWN])
def test_non_optimal_counterexamples_never_establish_exact_boundaries(status: SolverStatus) -> None:
    def non_optimal(model: ProductionOperationModel, call: int) -> SolverOutcome:
        if status is SolverStatus.UNKNOWN:
            if call == 1:
                return PointSolver._optimal(model, call)
            return SolverOutcome(status, None, None, False, True, True)
        optimal = PointSolver._optimal(model, call)
        return replace(optimal, status=status, all_stages_optimal=False)

    service, _, _, _, _ = service_fixture(non_optimal)
    result = service.analyze(request_for(budget=False), ExecutionControl.start())
    weight = result.application.domain.to_dict()["recoilWeightSensitivity"]
    assert isinstance(weight, dict)

    assert result.partial is True
    assert weight["boundariesProven"] is False
    assert weight["scanCompleted"] is None
    boundaries = cast(list[dict[str, object]], weight["boundaries"])
    assert not any(row["provesErgonomicsBoundary"] for row in boundaries)


def test_infeasible_points_are_complete_proofs_but_unknown_without_valid_point_fails_exit_five() -> None:
    def infeasible(model: ProductionOperationModel, call: int) -> SolverOutcome:
        del model, call
        return SolverOutcome(SolverStatus.INFEASIBLE, None, None, True, True, True)

    service, _, _, _, _ = service_fixture(infeasible)
    result = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())
    assert result.partial is False
    assert result.application.domain.to_dict()["approvedPointCount"] == 3

    def unknown(model: ProductionOperationModel, call: int) -> SolverOutcome:
        del model, call
        return SolverOutcome(SolverStatus.UNKNOWN, None, None, False, True, True)

    unknown_outcome = SolverOutcome(SolverStatus.UNKNOWN, None, None, False, True, True)
    service, _, _, _, _ = service_fixture(unknown, reference_outcome=unknown_outcome)
    with pytest.raises(LoadoutApplicationError) as captured:
        service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())
    assert captured.value.code == "loadout_sensitivity_partial_requires_approved_point"
    assert captured.value.exit_code == 5


def test_candidate_truncation_is_publishable_partial_but_not_a_proof() -> None:
    def truncated(model: ProductionOperationModel, call: int) -> SolverOutcome:
        return replace(
            PointSolver._optimal(model, call),
            status=SolverStatus.FEASIBLE,
            all_stages_optimal=False,
            candidate_complete=False,
            incomplete_reasons=("candidate_limit",),
        )

    service, _, _, _, _ = service_fixture(truncated)
    result = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())
    rows = result.application.domain.to_dict()["points"]
    assert isinstance(rows, list)

    assert result.partial is True
    scanned_rows = [cast(dict[str, object], row) for row in rows if cast(dict[str, object], row).get("role") is None]
    assert all(row["approved"] is True and row["proven"] is False for row in scanned_rows)
    assert "candidate_frontier_truncated" in result.application.incomplete_reasons


def test_deadline_before_validation_has_no_partial_publication() -> None:
    clock = FakeClock()
    control = ExecutionControl.start(10, clock=clock)
    clock.value = 110.0
    service, solver, _, _, _ = service_fixture()

    with pytest.raises(LoadoutApplicationError) as captured:
        service.analyze(request_for(weight=False), control)

    assert captured.value.code == "loadout_deadline_exceeded"
    assert captured.value.exit_code == 5
    assert solver.calls == []


def test_analysis_request_cannot_smuggle_implicit_output() -> None:
    request = request_for(weight=False)
    request = replace(request, output=OutputOptions(save=SaveRequest("implicit-save")))
    service, _, persistence, _, _ = service_fixture()

    with pytest.raises(ValueError, match="explicit service save"):
        service.analyze(request, ExecutionControl.start())
    assert persistence.runs == []
    assert persistence.selected == []


def test_default_delivery_is_never_called_for_analysis() -> None:
    service, _, persistence, _, _ = service_fixture()
    result = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())

    assert isinstance(result, SensitivityServiceResult)
    assert persistence.runs == []
    assert persistence.selected == []
    assert result.application.persistence == PersistenceReceipt(False, False)
    assert result.application.exports == ()


def test_keyboard_interrupt_from_point_solver_preserves_approved_prefix() -> None:
    def interrupt_second(model: ProductionOperationModel, call: int) -> SolverOutcome:
        if call == 2:
            raise KeyboardInterrupt
        return PointSolver._optimal(model, call)

    service, solver, _, _, _ = service_fixture(interrupt_second)
    result = service.analyze(request_for(weight=False), ExecutionControl.start())

    assert result.partial is True
    assert result.application.status is SolverStatus.CANCELLED
    assert "ctrl_c" in result.application.incomplete_reasons
    assert len(solver.calls) == 2


@pytest.mark.parametrize(
    "factory",
    [
        lambda model: SensitivityProjection(cast(ProductionLoadoutModel, object()), ProductionSolveConstraints(), 0),
        lambda model: SensitivityProjection(model, cast(ProductionSolveConstraints, object()), 0),
        lambda model: SensitivityProjection(model, ProductionSolveConstraints(), True),
        lambda model: SensitivityProjection(model, ProductionSolveConstraints(), 201),
    ],
)
def test_projection_rejects_wrong_types_and_out_of_grid_index(
    factory: Callable[[ProductionLoadoutModel], object],
) -> None:
    request = request_for(weight=False)
    snapshot = SnapshotPort().freeze(request.snapshot)
    model = Projector().project(request, snapshot).production_model
    with pytest.raises(ValueError):
        factory(model)


def test_operation_model_and_builder_fail_closed_on_cross_slice_or_scope_mismatch() -> None:
    request = request_for(weight=False)
    snapshot = SnapshotPort().freeze(request.snapshot)
    projection = Projector().project(request, snapshot)
    valid = SensitivityOperationModel(
        LoadoutCommand.SENSITIVITY,
        snapshot.context_identity,
        FrozenJsonObject(),
        request,
        snapshot,
        projection,
    )
    invalid_models: tuple[Callable[[], object], ...] = (
        lambda: replace(valid, command=LoadoutCommand.OPTIMIZE),
        lambda: replace(valid, request=cast(SensitivityRequest, object())),
        lambda: replace(valid, snapshot=cast(FrozenLoadoutSnapshot, object())),
        lambda: replace(valid, projection=cast(SensitivityProjection, object())),
        lambda: replace(valid, context_identity="other-context"),
    )
    for factory in invalid_models:
        with pytest.raises(ValueError):
            factory()

    builder = SensitivityOperationModelBuilder(Projector())
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_request_required"):
        builder.build(OptimizeRequest(request.snapshot, OptimizeSpec("weapon-1")), snapshot)

    class WrongModeProjector:
        def project(self, request: SensitivityRequest, snapshot: FrozenLoadoutSnapshot) -> SensitivityProjection:
            projected = Projector().project(request, snapshot)
            return replace(
                projected,
                production_model=replace(projected.production_model, mode=LoadoutModelMode.INCREMENTAL),
            )

    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_build_mode_mismatch"):
        SensitivityOperationModelBuilder(WrongModeProjector()).build(request, snapshot)


def test_validator_rejects_wrong_request_implicit_output_and_unpriced_policy() -> None:
    validator = SensitivityRequestValidator()
    base = request_for(weight=False)
    cases: tuple[LoadoutApplicationRequest, ...] = (
        OptimizeRequest(base.snapshot, OptimizeSpec("weapon-1")),
        replace(base, output=OutputOptions(save=SaveRequest("implicit"))),
        replace(
            base,
            specification=replace(
                base.specification,
                constraints=replace(base.specification.constraints, allow_unpriced=True),
            ),
        ),
    )
    expected = (
        "loadout_sensitivity_request_required",
        "loadout_sensitivity_use_explicit_save_operation",
        "loadout_sensitivity_requires_complete_cost",
    )
    for request, code in zip(cases, expected, strict=True):
        with pytest.raises(LoadoutPortError, match=code):
            validator.validate(request)


def test_sweep_and_canonical_ports_reject_wrong_models_controls_outcomes_and_scope() -> None:
    request = request_for(weight=False, boundary_count=1)
    snapshot = SnapshotPort().freeze(request.snapshot)
    model = SensitivityOperationModelBuilder(Projector()).build(request, snapshot)
    solver = SensitivitySweepSolver(
        PointSolver(),
        PointCanonicalizer(),
        PointRevalidator(),
        ReferenceSolver(),
        SensitivityEvidenceLedger(),
    )
    control = ExecutionControl.start()

    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_model_required"):
        solver.solve(
            OperationModel(LoadoutCommand.SENSITIVITY, snapshot.context_identity, FrozenJsonObject()),
            deadline=control.deadline,
            stop_token=control.stop_token,
            progress_sink=control.progress_sink,
        )
    with pytest.raises(LoadoutPortError, match="loadout_execution_control_invalid"):
        solver.solve(
            model,
            deadline=cast(MonotonicDeadline, object()),
            stop_token=control.stop_token,
            progress_sink=control.progress_sink,
        )
    with pytest.raises(ValueError, match="point_solver"):
        SensitivitySweepSolver(
            cast(PointSolver, object()),
            PointCanonicalizer(),
            PointRevalidator(),
            ReferenceSolver(),
            SensitivityEvidenceLedger(),
        )

    invalid_solver = PointSolver(lambda _model, _call: cast(SolverOutcome, object()))
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_point_outcome_invalid"):
        SensitivitySweepSolver(
            invalid_solver,
            PointCanonicalizer(),
            PointRevalidator(),
            ReferenceSolver(),
            SensitivityEvidenceLedger(),
        ).solve(
            model,
            deadline=control.deadline,
            stop_token=control.stop_token,
            progress_sink=control.progress_sink,
        )

    class WrongScopeRevalidator(PointRevalidator):
        def revalidate(
            self,
            request: object,
            snapshot: FrozenLoadoutSnapshot,
            result: CanonicalResult,
        ) -> RevalidationOutcome:
            del request, snapshot, result
            return RevalidationOutcome(True, "wrong-context")

    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_revalidation_scope_mismatch"):
        SensitivitySweepSolver(
            PointSolver(),
            PointCanonicalizer(),
            WrongScopeRevalidator(),
            ReferenceSolver(),
            SensitivityEvidenceLedger(),
        ).solve(
            model,
            deadline=control.deadline,
            stop_token=control.stop_token,
            progress_sink=control.progress_sink,
        )

    canonicalizer = SensitivityCanonicalResultBuilder()
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_payload_missing"):
        canonicalizer.build(
            OptimizeRequest(request.snapshot, OptimizeSpec("weapon-1")),
            snapshot,
            SolverOutcome(SolverStatus.UNKNOWN, None, None, False, True, True),
        )


def test_aggregate_revalidator_reports_every_malformed_proof_boundary() -> None:
    request = request_for(weight=False)
    snapshot = SnapshotPort().freeze(request.snapshot)
    payload = FrozenJsonObject.from_mapping(
        {
            "contract": "wrong-contract",
            "contextIdentity": "wrong-context",
            "points": [
                "not-a-row",
                {
                    "approved": False,
                    "solutionId": "unproven",
                    "independentlyRevalidated": False,
                },
            ],
            "approvedPointCount": 3,
        }
    )
    outcome = SensitivityAggregateRevalidator().revalidate(
        request,
        snapshot,
        CanonicalResult("loadout_sensitivity", payload),
    )
    assert outcome.valid is False
    assert {diagnostic.code for diagnostic in outcome.diagnostics} == {
        "loadout_sensitivity_approved_count_mismatch",
        "loadout_sensitivity_context_mismatch",
        "loadout_sensitivity_contract_invalid",
        "loadout_sensitivity_point_invalid",
        "loadout_sensitivity_point_not_revalidated",
    }

    non_list = SensitivityAggregateRevalidator().revalidate(
        request,
        snapshot,
        CanonicalResult(
            "loadout_sensitivity",
            FrozenJsonObject.from_mapping(
                {
                    "contract": SENSITIVITY_DOMAIN_CONTRACT,
                    "contextIdentity": snapshot.context_identity,
                    "points": {},
                    "approvedPointCount": 0,
                }
            ),
        ),
    )
    assert [diagnostic.code for diagnostic in non_list.diagnostics] == ["loadout_sensitivity_points_invalid"]
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_request_required"):
        SensitivityAggregateRevalidator().revalidate(
            OptimizeRequest(request.snapshot, OptimizeSpec("weapon-1")),
            snapshot,
            CanonicalResult("loadout_sensitivity", FrozenJsonObject()),
        )


def test_service_result_and_explicit_save_fail_closed_on_bad_inputs_or_missing_persistence() -> None:
    service, _, _, _, _ = service_fixture()
    valid = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())
    assert valid.to_dict()["command"] == "sensitivity"

    with pytest.raises(ValueError, match="SensitivityApplicationResult"):
        SensitivityServiceResult(cast(SensitivityApplicationResult, object()))
    wrong_domain = replace(valid.application, domain=FrozenJsonObject.from_mapping({"contract": "wrong"}))
    with pytest.raises(ValueError, match="sensitivity v1"):
        SensitivityServiceResult(wrong_domain)
    with pytest.raises(ValueError, match="request must be"):
        service.analyze(cast(SensitivityRequest, object()), ExecutionControl.start())

    class StaticKernel:
        def sensitivity(
            self,
            request: SensitivityRequest,
            execution: ExecutionControl,
        ) -> SensitivityApplicationResult:
            del request, execution
            return valid.application

    no_persistence = LoadoutSensitivityService(StaticKernel())
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_persistence_unavailable"):
        no_persistence.save_run(valid, save_partial=False)

    empty_domain = valid.application.domain.to_dict()
    empty_domain["points"] = []
    empty_domain["approvedPointCount"] = 0
    empty = SensitivityServiceResult(
        replace(valid.application, domain=FrozenJsonObject.from_mapping(empty_domain)),
        valid.evidence,
    )
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_evidence_mismatch"):
        service.save_run(empty, save_partial=False)


def test_selected_save_rejects_invalid_missing_and_unvalidated_points() -> None:
    service, _, _, _, _ = service_fixture()
    valid = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())

    for axis, index, code in (
        ("other", 0, "loadout_sensitivity_axis_invalid"),
        ("budget", True, "loadout_sensitivity_point_index_invalid"),
        ("budget", 99, "loadout_sensitivity_point_not_found"),
    ):
        with pytest.raises(LoadoutPortError, match=code):
            service.save_selected(
                valid,
                axis=axis,
                point_index=index,
                request=SaveRequest("selection"),
                save_partial=False,
            )

    domain = valid.application.domain.to_dict()
    points = cast(list[dict[str, object]], domain["points"])
    points[0]["independentlyRevalidated"] = False
    unvalidated = SensitivityServiceResult(
        replace(valid.application, domain=FrozenJsonObject.from_mapping(domain)),
        valid.evidence,
    )
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_evidence_mismatch"):
        service.save_selected(
            unvalidated,
            axis="budget",
            point_index=0,
            request=SaveRequest("selection"),
            save_partial=False,
        )


def test_slider_index_reads_versioned_context_derives_nearest_cell_and_rejects_invalid_values() -> None:
    request = request_for(weight=False)
    port = SnapshotPort()
    snapshot = port.freeze(request.snapshot)
    assert current_slider_index_from_snapshot(request, snapshot) == 100

    context_without_parameter = replace(snapshot.context, parameters=())
    derived_snapshot = replace(snapshot, context=context_without_parameter)
    assert current_slider_index_from_snapshot(request, derived_snapshot) == 100

    for raw in (True, -1, 201):
        invalid_context = replace(snapshot.context, parameters=((CURRENT_LOG_PARAMETER, raw),))
        with pytest.raises(LoadoutPortError, match="loadout_sensitivity_current_log_invalid"):
            current_slider_index_from_snapshot(request, replace(snapshot, context=invalid_context))


def test_structure_change_summary_reports_added_removed_and_replaced_paths() -> None:
    def two_structures(model: ProductionOperationModel, call: int) -> SolverOutcome:
        outcome = PointSolver._optimal(model, call)
        assert outcome.payload is not None
        payload = outcome.payload.to_dict()
        payload["solutionId"] = "structure-a" if call == 1 else "structure-b"
        payload["ergonomicsMilli"] = 60_000 if call == 1 else 59_000
        return replace(outcome, payload=FrozenJsonObject.from_mapping(payload))

    class NodeCanonicalizer(PointCanonicalizer):
        def build(
            self,
            request: object,
            snapshot: FrozenLoadoutSnapshot,
            outcome: SolverOutcome,
        ) -> CanonicalResult:
            result = super().build(request, snapshot, outcome)
            payload = result.payload.to_dict()
            storage = cast(dict[str, object], payload["storage"])
            storage["structureId"] = storage["solutionId"]
            storage["nodes"] = (
                [
                    {"path": "root/a", "itemId": "a"},
                    {"path": "root/remove", "itemId": "old"},
                ]
                if storage["solutionId"] == "structure-a"
                else [
                    {"path": "root/a", "itemId": "b"},
                    {"path": "root/add", "itemId": "new"},
                ]
            )
            return replace(result, payload=FrozenJsonObject.from_mapping(payload))

    snapshot = SnapshotPort()
    projector = Projector()
    solver = PointSolver(two_structures)
    ledger = SensitivityEvidenceLedger()
    binding = create_sensitivity_binding(
        projector,
        solver,
        NodeCanonicalizer(),
        PointRevalidator(),
        ReferenceSolver(),
        ledger,
    )
    bindings = {
        command: binding if command is LoadoutCommand.SENSITIVITY else replace(binding, supports_partial=False)
        for command in LoadoutCommand
    }
    service = LoadoutSensitivityService(LoadoutApplicationService(snapshot, bindings, NoDelivery()), None, ledger)
    result = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())
    points = cast(list[dict[str, object]], result.application.domain.to_dict()["points"])

    assert points[1]["changedFromPrevious"] is True
    assert points[1]["structureDiffSummary"] == {
        "available": True,
        "added": ["root/add"],
        "removed": ["root/remove"],
        "replaced": ["root/a"],
    }


def test_duplicate_integer_budget_coordinates_reuse_the_cached_point_solve() -> None:
    service, solver, _, _, _ = service_fixture()
    request = request_for(weight=False, boundary_count=20)
    request = replace(
        request,
        specification=replace(
            request.specification,
            constraints=replace(request.specification.constraints, budget_max_rub=1),
        ),
    )

    result = service.analyze(request, ExecutionControl.start())
    points = cast(list[dict[str, object]], result.application.domain.to_dict()["points"])

    scanned_points = [point for point in points if point.get("role") is None]
    assert len(points) == 23
    # The current budget is solved first. This fixture's unbounded optimum
    # costs zero, so it also proves both remaining integer coordinates.
    assert {p["requestedValue"] for p in scanned_points} == {"0", "1", "2"}
    assert [call.sensitivity_point.budget_max_rub for call in solver.calls if call.sensitivity_point] == [1, None]
    assert len(solver.calls) == 2
    for point in scanned_points:
        assert point["independentlyRevalidated"] is True
        if point["requestedValue"] != "1":
            assert point["proofFrom"] == "unbounded_performance"


def test_cross_axis_solution_identity_conflict_fails_closed() -> None:
    def conflicting(model: ProductionOperationModel, call: int) -> SolverOutcome:
        outcome = PointSolver._optimal(model, call)
        assert outcome.payload is not None
        payload = outcome.payload.to_dict()
        axis = model.payload.to_dict()["axis"]
        payload["ergonomicsMilli"] = 60_000 if axis == "budget" else 59_000
        return replace(outcome, payload=FrozenJsonObject.from_mapping(payload))

    service, _, _, _, _ = service_fixture(conflicting)
    with pytest.raises(LoadoutApplicationError) as captured:
        service.analyze(request_for(boundary_count=1), ExecutionControl.start())
    assert captured.value.code == "loadout_sensitivity_solution_identity_conflict"
    assert captured.value.exit_code == 10


def test_changed_structure_without_node_projection_is_explicitly_unavailable() -> None:
    def changing(model: ProductionOperationModel, call: int) -> SolverOutcome:
        outcome = PointSolver._optimal(model, call)
        assert outcome.payload is not None
        payload = outcome.payload.to_dict()
        payload["solutionId"] = f"structure-{call}"
        payload["ergonomicsMilli"] = 60_000 - call
        return replace(outcome, payload=FrozenJsonObject.from_mapping(payload))

    service, _, _, _, _ = service_fixture(changing)
    result = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())
    points = cast(list[dict[str, object]], result.application.domain.to_dict()["points"])
    assert points[1]["structureDiffSummary"] == {
        "available": False,
        "added": [],
        "removed": [],
        "replaced": [],
    }


def test_corrupt_saved_result_shape_and_context_are_rejected_before_persistence() -> None:
    service, _, persistence, _, _ = service_fixture()
    valid = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())

    malformed_domains: tuple[dict[str, object], ...] = (
        {"points": {}},
        {"points": [{"approved": True}]},
    )
    for replacement in malformed_domains:
        domain = cast(dict[str, object], valid.application.domain.to_dict())
        domain.update(replacement)
        malformed = SensitivityServiceResult(
            replace(valid.application, domain=FrozenJsonObject.from_mapping(domain)),
            valid.evidence,
        )
        with pytest.raises(LoadoutPortError):
            service.save_run(malformed, save_partial=False)

    context = valid.application.context.to_dict()
    corrupt_contexts: tuple[dict[str, object], ...] = (
        {**context, "parameters": {"bad": []}},
        {**context, "mode": "other"},
        {**context, "schemaVersion": -1},
        {**context, "catalogRevision": "other"},
    )
    for raw_context in corrupt_contexts:
        malformed = SensitivityServiceResult(
            replace(valid.application, context=FrozenJsonObject.from_mapping(raw_context)),
            valid.evidence,
        )
        with pytest.raises(LoadoutPortError):
            service.save_run(malformed, save_partial=False)
    assert persistence.runs == []


def test_public_point_or_canonical_payload_tampering_cannot_reuse_private_evidence() -> None:
    service, _, persistence, _, _ = service_fixture()
    valid = service.analyze(request_for(weight=False, boundary_count=1), ExecutionControl.start())
    assert valid.evidence is not None
    selected = valid.evidence.points[0].point

    for field, value in (
        ("solutionId", "tampered-solution"),
        ("requestedValue", "999999"),
        ("pointPayload", {"storage": {"solutionId": "tampered-solution"}}),
    ):
        domain = cast(dict[str, object], valid.application.domain.to_dict())
        rows = cast(list[dict[str, object]], domain["points"])
        target = next(
            row for row in rows if row.get("axis") == selected.axis and row.get("pointIndex") == selected.point_index
        )
        target[field] = value
        tampered = SensitivityServiceResult(
            replace(valid.application, domain=FrozenJsonObject.from_mapping(domain)),
            valid.evidence,
        )
        with pytest.raises(LoadoutPortError, match="loadout_sensitivity_evidence_mismatch"):
            service.save_run(tampered, save_partial=False)
        with pytest.raises(LoadoutPortError, match="loadout_sensitivity_evidence_mismatch"):
            service.save_selected(
                tampered,
                axis=selected.axis,
                point_index=selected.point_index,
                request=SaveRequest(f"tamper-{field}"),
                save_partial=False,
            )
    assert persistence.runs == []
    assert persistence.selected == []


def test_budget_points_and_weight_boundaries_carry_self_contained_proof_fields() -> None:
    service, _, _, _, _ = service_fixture()
    result = service.analyze(request_for(boundary_count=1), ExecutionControl.start())
    domain = cast(dict[str, object], result.application.domain.to_dict())
    budget = cast(dict[str, object], domain["budgetSensitivity"])
    weight = cast(dict[str, object], domain["recoilWeightSensitivity"])
    required = {
        "status",
        "proofStatus",
        "notProvenReasons",
        "weightedScoreMicro",
        "bestBoundMicro",
        "elapsedMs",
        "allStagesOptimal",
        "candidateSetComplete",
        "procurementProofComplete",
        "independentlyRevalidated",
    }
    for row in cast(list[dict[str, object]], budget["points"]):
        assert required <= row.keys()
    for row in cast(list[dict[str, object]], weight["boundaries"]):
        assert required <= row.keys()


def test_budget_preflight_accepts_exact_safe_boundary_and_rejects_one_more() -> None:
    validator = SensitivityRequestValidator()
    safe_budget = CP_SAT_SAFE_INT_MAX * 2 // 3
    base = request_for(weight=False)

    safe = replace(
        base,
        specification=replace(
            base.specification,
            constraints=replace(base.specification.constraints, budget_max_rub=safe_budget),
        ),
    )
    validator.validate(safe)

    overflow = replace(
        safe,
        specification=replace(
            safe.specification,
            constraints=replace(safe.specification.constraints, budget_max_rub=safe_budget + 1),
        ),
    )
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_budget_overflow") as captured:
        validator.validate(overflow)
    assert captured.value.parameters.to_dict() == {
        "budgetMaxRUB": safe_budget + 1,
        "cpSatSafeIntMax": CP_SAT_SAFE_INT_MAX,
        "maximumSafeBudgetMaxRUB": safe_budget,
    }
