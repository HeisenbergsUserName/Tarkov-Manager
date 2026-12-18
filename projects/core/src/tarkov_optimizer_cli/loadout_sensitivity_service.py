"""Application slice for foreground full/incremental Loadout sensitivity.

This module owns the Wave-2 sensitivity composition without registering the
root CLI.  It reuses the T11 application envelope, the T12 production point
solver bridge, and the T13 explicit sensitivity persistence adapter.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from threading import Lock
from typing import Protocol, cast

from tarkov_optimizer_cli.economy import GameMode
from tarkov_optimizer_cli.economy_repository import ComputationContext, ContextScalar
from tarkov_optimizer_cli.loadout_application import (
    LoadoutApplicationResult,
    OperationBinding,
    SensitivityApplicationResult,
)
from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    ExecutionControl,
    ExecutionPhase,
    MonotonicDeadline,
    ProgressSink,
    ProgressSnapshot,
    StopToken,
)
from tarkov_optimizer_cli.loadout_model import LoadoutModelMode, ProductionLoadoutModel
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    CanonicalResult,
    CanonicalResultPort,
    DeliveryCandidate,
    FrozenJsonObject,
    LoadoutModelPort,
    LoadoutPortError,
    LoadoutSolverPort,
    OperationModel,
    PersistenceReceipt,
    PortErrorCategory,
    RequestValidatorPort,
    RevalidationOutcome,
    RevalidationPort,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_repository import SensitivityPointRecord, SensitivityRunDraft
from tarkov_optimizer_cli.loadout_requests import (
    LoadoutApplicationRequest,
    LoadoutCommand,
    OptimizeSpec,
    OutputOptions,
    SaveRequest,
    SensitivityRequest,
)
from tarkov_optimizer_cli.loadout_result_integration import RevalidatedSensitivitySelection
from tarkov_optimizer_cli.loadout_sensitivity import WEIGHT_POINT_COUNT, budget_points, recoil_weight_grid
from tarkov_optimizer_cli.loadout_sensitivity_runner import (
    BudgetSensitivityPoint,
    BudgetSensitivityReport,
    PointSolveResult,
    PointSolveStatus,
    SensitivityAxis,
    SensitivityPointRequest,
    SensitivitySolution,
    WeightBoundary,
    WeightSensitivityReport,
    run_budget_sensitivity,
    run_weight_sensitivity,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot
from tarkov_optimizer_cli.loadout_solver_integration import (
    ProductionOperationModel,
    ProductionSolveKind,
)
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints, SensitivitySolvePoint

SENSITIVITY_DOMAIN_CONTRACT = "loadout.sensitivity.v1"
CURRENT_LOG_PARAMETER = "sensitivity.currentTenthIndex"
CP_SAT_SAFE_INT_MAX = (1 << 62) - 1
_MAX_SAFE_BUDGET_INPUT = CP_SAT_SAFE_INT_MAX * 2 // 3


class SensitivityReferenceRole(StrEnum):
    """Reference intents which cannot be represented by an ordinary point solve."""

    CHEAPEST_FEASIBLE = "cheapest_feasible"
    OFFICIAL_BASELINE = "official_baseline"


class SensitivityReferencePort(Protocol):
    """Produce the mode-specific non-performance reference under the run deadline."""

    def solve_reference(
        self,
        model: SensitivityOperationModel,
        role: SensitivityReferenceRole,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome: ...


@dataclass(frozen=True, slots=True)
class SensitivityProjection:
    """One frozen reachable model shared by every point in a sensitivity run."""

    production_model: ProductionLoadoutModel
    constraints: ProductionSolveConstraints
    current_slider_index: int
    required_category_groups: tuple[tuple[str, ...], ...] = ()
    performance: Callable[[SensitivityPointRequest, int], tuple[PointSolveResult, CanonicalResult | None]] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.production_model, ProductionLoadoutModel):
            raise ValueError("production_model has the wrong type")
        if not isinstance(self.constraints, ProductionSolveConstraints):
            raise ValueError("constraints have the wrong type")
        if isinstance(self.current_slider_index, bool) or not isinstance(self.current_slider_index, int):
            raise ValueError("current_slider_index must be an integer")
        if not 0 <= self.current_slider_index < WEIGHT_POINT_COUNT:
            raise ValueError("current_slider_index must be on the fixed 201-point grid")
        if not isinstance(self.required_category_groups, tuple):
            raise ValueError("required_category_groups must be a tuple")
        checked_groups: list[tuple[str, ...]] = []
        for group in self.required_category_groups:
            if not isinstance(group, tuple):
                raise ValueError("required category groups must be tuples")
            if not all(isinstance(value, str) and value.strip() == value and value for value in group):
                raise ValueError("required category groups must contain trimmed nonempty IDs")
            canonical = tuple(sorted(group))
            if len(set(canonical)) != len(canonical):
                raise ValueError("required category groups must not contain duplicate IDs")
            checked_groups.append(canonical)
        canonical_groups = tuple(sorted(checked_groups))
        if len(set(canonical_groups)) != len(canonical_groups):
            raise ValueError("required category groups must not contain duplicate groups")
        object.__setattr__(self, "required_category_groups", canonical_groups)


class SensitivityProjectionPort(Protocol):
    def project(self, request: SensitivityRequest, snapshot: FrozenLoadoutSnapshot) -> SensitivityProjection: ...


@dataclass(frozen=True, slots=True)
class SensitivityOperationModel(OperationModel):
    request: SensitivityRequest
    snapshot: FrozenLoadoutSnapshot
    projection: SensitivityProjection

    def __post_init__(self) -> None:
        super(SensitivityOperationModel, self).__post_init__()
        if self.command is not LoadoutCommand.SENSITIVITY:
            raise ValueError("sensitivity model must use the sensitivity command")
        if not isinstance(self.request, SensitivityRequest):
            raise ValueError("request must be SensitivityRequest")
        if not isinstance(self.snapshot, FrozenLoadoutSnapshot):
            raise ValueError("snapshot must be FrozenLoadoutSnapshot")
        if not isinstance(self.projection, SensitivityProjection):
            raise ValueError("projection must be SensitivityProjection")
        if self.context_identity != self.snapshot.context_identity:
            raise ValueError("sensitivity model context must match its frozen snapshot")


class SensitivityRequestValidator:
    """Reject policies that would make a sensitivity point incomparable."""

    def validate(self, request: LoadoutApplicationRequest) -> None:
        if not isinstance(request, SensitivityRequest):
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_sensitivity_request_required")
        if request.output.requested:
            raise LoadoutPortError(
                PortErrorCategory.VALIDATION,
                "loadout_sensitivity_use_explicit_save_operation",
            )
        if request.specification.constraints.allow_unpriced:
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_sensitivity_requires_complete_cost")
        budget = request.specification.constraints.budget_max_rub
        if budget is not None and budget > _MAX_SAFE_BUDGET_INPUT:
            raise LoadoutPortError(
                PortErrorCategory.VALIDATION,
                "loadout_sensitivity_budget_overflow",
                parameters=FrozenJsonObject.from_mapping(
                    {
                        "budgetMaxRUB": budget,
                        "maximumSafeBudgetMaxRUB": _MAX_SAFE_BUDGET_INPUT,
                        "cpSatSafeIntMax": CP_SAT_SAFE_INT_MAX,
                    }
                ),
            )


class SensitivityOperationModelBuilder:
    def __init__(self, projector: SensitivityProjectionPort) -> None:
        self._projector = projector

    def build(self, request: LoadoutApplicationRequest, snapshot: FrozenLoadoutSnapshot) -> OperationModel:
        if not isinstance(request, SensitivityRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_request_required")
        projection = self._projector.project(request, snapshot)
        expected_mode = (
            LoadoutModelMode.FULL if isinstance(request.specification, OptimizeSpec) else LoadoutModelMode.INCREMENTAL
        )
        if projection.production_model.mode is not expected_mode:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_build_mode_mismatch")
        constraints = replace(projection.constraints, allow_unpriced=False, allow_joint_preset=True)
        checked = replace(projection, constraints=constraints)
        return SensitivityOperationModel(
            LoadoutCommand.SENSITIVITY,
            snapshot.context_identity,
            FrozenJsonObject.from_mapping(
                {
                    "buildMode": expected_mode.value,
                    "currentSliderIndex": checked.current_slider_index,
                    "jointPresetProcurement": True,
                    "requiredCategoryGroups": [list(row) for row in checked.required_category_groups],
                }
            ),
            request,
            snapshot,
            checked,
        )


@dataclass(frozen=True, slots=True)
class _PointArtifact:
    request: SensitivityRequest
    canonical: CanonicalResult
    revalidation: RevalidationOutcome


@dataclass(frozen=True, slots=True)
class SensitivityPointEvidence:
    """Typed point proof retained outside the mutable public JSON projection."""

    point: SensitivityPointRecord
    request: SensitivityRequest
    canonical: CanonicalResult
    revalidation: RevalidationOutcome
    public_row: FrozenJsonObject


@dataclass(frozen=True, slots=True)
class SensitivityRunEvidence:
    """Exact binding from one application result to its validated point proofs."""

    request: FrozenJsonObject
    context: FrozenJsonObject
    context_identity: str
    domain: FrozenJsonObject
    points: tuple[SensitivityPointEvidence, ...]

    def __post_init__(self) -> None:
        keys = tuple((point.point.axis, point.point.point_index) for point in self.points)
        if keys != tuple(sorted(keys)) or len(keys) != len(set(keys)):
            raise ValueError("sensitivity evidence points must be unique and sorted")


class SensitivityEvidenceLedger:
    """One-shot handoff of private solver evidence to the foreground service."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._entries: dict[
            tuple[FrozenJsonObject, FrozenJsonObject, str, FrozenJsonObject],
            SensitivityRunEvidence,
        ] = {}

    def publish(self, evidence: SensitivityRunEvidence) -> None:
        key = _evidence_key(evidence.request, evidence.context, evidence.context_identity, evidence.domain)
        with self._lock:
            self._entries[key] = evidence

    def claim(self, application: SensitivityApplicationResult) -> SensitivityRunEvidence:
        key = _application_evidence_key(application)
        with self._lock:
            evidence = self._entries.pop(key, None)
        if evidence is None:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_evidence_missing")
        return evidence


@dataclass(frozen=True, slots=True)
class _ReferenceEvaluation:
    role: str
    point_index: int
    result: PointSolveResult
    canonical: CanonicalResult | None
    artifact: _PointArtifact | None
    reference_only: bool
    outcome: SolverOutcome


class SensitivitySweepSolver:
    """Adapt the production point solver into one proof-honest sensitivity run."""

    def __init__(
        self,
        point_solver: LoadoutSolverPort,
        point_canonicalizer: CanonicalResultPort,
        point_revalidator: RevalidationPort,
        reference_solver: SensitivityReferencePort,
        evidence_ledger: SensitivityEvidenceLedger,
    ) -> None:
        if not hasattr(point_solver, "solve"):
            raise ValueError("point_solver must implement LoadoutSolverPort")
        if not hasattr(reference_solver, "solve_reference"):
            raise ValueError("reference_solver must implement SensitivityReferencePort")
        if not isinstance(evidence_ledger, SensitivityEvidenceLedger):
            raise ValueError("evidence_ledger must be SensitivityEvidenceLedger")
        self._point_solver = point_solver
        self._point_canonicalizer = point_canonicalizer
        self._point_revalidator = point_revalidator
        self._reference_solver = reference_solver
        self._evidence_ledger = evidence_ledger

    def solve(
        self,
        model: OperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        if not isinstance(model, SensitivityOperationModel):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_model_required")
        if not isinstance(deadline, MonotonicDeadline) or not isinstance(stop_token, StopToken):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_execution_control_invalid")

        control = ExecutionControl(deadline, stop_token, progress_sink)
        artifacts: dict[tuple[str, int], _PointArtifact] = {}
        cached: dict[tuple[str, int], PointSolveResult] = {}
        # Only store exact results in this invocation. A smaller budget can use
        # a larger budget's proof precisely when the witness still fits.
        budget_proofs: dict[int, SolverOutcome] = {}
        evaluated_calls = 0
        logical_total = (
            model.request.analysis.budget_boundary_count + 3 if model.request.analysis.budget_enabled else 0
        ) + (WEIGHT_POINT_COUNT if model.request.analysis.recoil_weight_enabled else 0)

        def solve_point(point: SensitivityPointRequest) -> PointSolveResult:
            nonlocal evaluated_calls
            key = _point_cache_key(point)
            previous = cached.get(key)
            if previous is not None:
                return previous
            point_request = _request_for_point(model.request, point)
            started_ms = deadline.elapsed_milliseconds()
            if point.axis is SensitivityAxis.RECOIL_WEIGHT and model.projection.performance is not None:
                result, payload = model.projection.performance(point, point_request.specification.recoil_weight_milli)
                result = replace(result, elapsed_ms=max(0, deadline.elapsed_milliseconds() - started_ms))
                if result.solution_publishable and payload is not None:
                    artifacts[key] = _PointArtifact(
                        point_request, payload, RevalidationOutcome(True, model.context_identity, ())
                    )
                cached[key] = result
                evaluated_calls += 1
                progress_sink.emit(
                    ProgressSnapshot(
                        ExecutionPhase.SOLVE,
                        min(evaluated_calls, logical_total),
                        logical_total,
                        "sensitivity.recoil_weight.point",
                    )
                )
                return result
            if point.proof_from is not None and point.slider_index is not None:
                # Alternate point adapters share the same snapshot and validated tree.
                original = (SensitivityAxis.RECOIL_WEIGHT.value, point.proof_from)
                prior = cached[original]
                assert prior.ergonomics_milli is not None and prior.recoil_percentage_milli is not None
                score = (
                    prior.ergonomics_milli * 1000
                    - prior.recoil_percentage_milli * point_request.specification.recoil_weight_milli
                )
                original_payload = artifacts[original].canonical
                checked = self._point_revalidator.revalidate(point_request, model.snapshot, original_payload)
                if checked.context_identity != model.context_identity or not checked.valid:
                    raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_weight_revalidation_failed")
                artifacts[key] = _PointArtifact(point_request, original_payload, checked)
                cached[key] = replace(
                    prior, proof_from=point.proof_from, elapsed_ms=0, score_milli=score, best_bound_milli=score
                )
                return cached[key]
            source = None
            if point.budget_max_rub is not None:
                for upper, outcome0 in budget_proofs.items():
                    if (upper == -1 or upper >= point.budget_max_rub) and outcome0.payload is not None:
                        price_field = (
                            "purchaseCostRUB" if isinstance(point_request.specification, OptimizeSpec) else "netCostRUB"
                        )
                        if _integer(outcome0.payload.to_dict().get(price_field), price_field) <= point.budget_max_rub:
                            source = upper
                            break
            if source is not None:
                outcome = budget_proofs[source]
            else:
                point_model = _operation_for_point(model, point_request, point)
                outcome = self._point_solver.solve(
                    point_model,
                    deadline=deadline,
                    stop_token=stop_token,
                    progress_sink=progress_sink,
                )
            if not isinstance(outcome, SolverOutcome):
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_point_outcome_invalid")
            elapsed_ms = max(0, deadline.elapsed_milliseconds() - started_ms)
            evaluated_calls += 1
            progress_sink.emit(
                ProgressSnapshot(
                    ExecutionPhase.SOLVE,
                    min(evaluated_calls, logical_total),
                    logical_total,
                    f"sensitivity.{point.axis.value}.point",
                )
            )
            result = self._evaluate_point(point_request, outcome, elapsed_ms)
            if (
                outcome.payload is not None
                and result.status in (PointSolveStatus.OPTIMAL, PointSolveStatus.FEASIBLE)
                and result.procurement_proof_complete
            ):
                canonical = self._point_canonicalizer.build(point_request, model.snapshot, outcome)
                revalidation = self._point_revalidator.revalidate(point_request, model.snapshot, canonical)
                if revalidation.context_identity != model.context_identity:
                    raise LoadoutPortError(
                        PortErrorCategory.INTERNAL,
                        "loadout_sensitivity_revalidation_scope_mismatch",
                    )
                result = replace(result, independently_validated=revalidation.valid)
                if revalidation.valid and result.procurement_proof_complete:
                    artifacts[key] = _PointArtifact(point_request, canonical, revalidation)
            if point.budget_max_rub is not None and result.proven and result.solution_publishable:
                if source is None:
                    if outcome.all_stages_optimal:
                        budget_proofs[point.budget_max_rub] = outcome
                else:
                    result = replace(result, proof_from=source)
            cached[key] = result
            return result

        references: tuple[_ReferenceEvaluation, ...] = ()
        if model.request.analysis.budget_enabled:
            budgets = budget_points(
                model.request.specification.constraints.budget_max_rub,
                boundary_count=model.request.analysis.budget_boundary_count,
            )
            requested_budget = model.request.specification.constraints.budget_max_rub
            current_budget = (
                budgets[0]
                if requested_budget is None
                else min(budgets, key=lambda value: (abs(value - requested_budget), value))
            )
            solve_point(
                SensitivityPointRequest(
                    SensitivityAxis.BUDGET,
                    deadline,
                    stop_token,
                    budget_max_rub=current_budget,
                )
            )
            references = self._solve_references(
                model,
                deadline=deadline,
                stop_token=stop_token,
                progress_sink=progress_sink,
            )
            evaluated_calls += len(references)
            for ref in references:
                if (
                    ref.role == "unbounded_performance"
                    and ref.result.proven
                    and ref.artifact is not None
                    and ref.outcome.all_stages_optimal
                ):
                    budget_proofs = {-1: ref.outcome, **budget_proofs}

        budget_report = None
        if model.request.analysis.budget_enabled:
            budget_report = run_budget_sensitivity(
                solve_point,
                control=control,
                budget_max_rub=model.request.specification.constraints.budget_max_rub,
                boundary_count=model.request.analysis.budget_boundary_count,
                verify_inherited=solve_point,
            )
            budget_report = _restore_cached_budget_report(budget_report, cached)
        weight_report = None
        if model.request.analysis.recoil_weight_enabled:
            weight_report = run_weight_sensitivity(
                solve_point,
                control=control,
                current_slider=recoil_weight_grid()[model.projection.current_slider_index].slider,
                verify_inherited=solve_point,
            )

        domain = _aggregate_domain(
            model,
            budget_report,
            weight_report,
            artifacts,
            references,
            timeout_seconds=deadline.timeout_seconds,
        )
        incomplete = set(_report_reasons(budget_report, weight_report))
        incomplete.update(_reference_incomplete_reasons(references))
        stopped = control.poll()
        if stopped.requested:
            incomplete.add(_stop_reason(stopped.reason))
        approved_count = _approved_point_count(domain)
        partial = bool(incomplete)
        if partial and approved_count == 0:
            raise LoadoutPortError(
                PortErrorCategory.CONFLICT,
                "loadout_sensitivity_partial_requires_approved_point",
            )
        status = _aggregate_status(partial, approved_count, stopped.reason)
        candidate_complete = _all_point_flag(domain, "candidateSetComplete")
        procurement_complete = _all_point_flag(domain, "procurementProofComplete")
        domain["terminalState"] = _terminal_state(partial, stopped.reason)
        domain["approvedPointCount"] = approved_count
        domain["incompleteReasons"] = sorted(incomplete)
        domain["partial"] = partial
        progress_sink.emit(
            ProgressSnapshot(
                ExecutionPhase.SOLVE,
                logical_total if not partial else min(evaluated_calls, logical_total),
                logical_total,
                "sensitivity.complete" if not partial else "sensitivity.partial",
            )
        )
        frozen_domain = FrozenJsonObject.from_mapping(domain)
        self._evidence_ledger.publish(
            _run_evidence(
                model,
                frozen_domain,
                artifacts,
                references,
            )
        )
        return SolverOutcome(
            status,
            frozen_domain,
            None,
            status is SolverStatus.OPTIMAL,
            candidate_complete,
            procurement_complete,
            partial,
            tuple(sorted(incomplete)),
            (),
        )

    def _solve_references(
        self,
        model: SensitivityOperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> tuple[_ReferenceEvaluation, ...]:
        special_role = (
            SensitivityReferenceRole.CHEAPEST_FEASIBLE
            if isinstance(model.request.specification, OptimizeSpec)
            else SensitivityReferenceRole.OFFICIAL_BASELINE
        )
        evaluations: list[_ReferenceEvaluation] = []
        if not ExecutionControl(deadline, stop_token, progress_sink).poll().requested:
            started_ms = deadline.elapsed_milliseconds()
            special_outcome = self._reference_solver.solve_reference(
                model,
                special_role,
                deadline=deadline,
                stop_token=stop_token,
                progress_sink=progress_sink,
            )
            evaluations.append(
                self._evaluate_reference(
                    model,
                    special_role.value,
                    model.request.analysis.budget_boundary_count + 1,
                    special_outcome,
                    reference_only=special_role is SensitivityReferenceRole.OFFICIAL_BASELINE,
                    elapsed_ms=max(0, deadline.elapsed_milliseconds() - started_ms),
                )
            )
        if not ExecutionControl(deadline, stop_token, progress_sink).poll().requested:
            request = _unbounded_request(model.request)
            operation = _reference_operation(model, request, "unbounded_performance")
            started_ms = deadline.elapsed_milliseconds()
            try:
                outcome = self._point_solver.solve(
                    operation,
                    deadline=deadline,
                    stop_token=stop_token,
                    progress_sink=progress_sink,
                )
            except KeyboardInterrupt:
                stop_token.request_stop(CancellationReason.CTRL_C)
                return tuple(evaluations)
            evaluations.append(
                self._evaluate_reference(
                    model,
                    "unbounded_performance",
                    model.request.analysis.budget_boundary_count + 2,
                    outcome,
                    reference_only=False,
                    request=request,
                    elapsed_ms=max(0, deadline.elapsed_milliseconds() - started_ms),
                )
            )
        return tuple(evaluations)

    def _evaluate_reference(
        self,
        model: SensitivityOperationModel,
        role: str,
        point_index: int,
        outcome: SolverOutcome,
        *,
        reference_only: bool,
        request: SensitivityRequest | None = None,
        elapsed_ms: int = 0,
    ) -> _ReferenceEvaluation:
        if not isinstance(outcome, SolverOutcome):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_reference_outcome_invalid")
        point_request = request or _unbounded_request(model.request)
        evaluated = self._evaluate_point(point_request, outcome, elapsed_ms)
        canonical = None
        artifact = None
        if outcome.payload is not None and evaluated.status in (PointSolveStatus.OPTIMAL, PointSolveStatus.FEASIBLE):
            canonical = self._point_canonicalizer.build(point_request, model.snapshot, outcome)
            if not reference_only and evaluated.procurement_proof_complete:
                revalidation = self._point_revalidator.revalidate(point_request, model.snapshot, canonical)
                if revalidation.context_identity != model.context_identity:
                    raise LoadoutPortError(
                        PortErrorCategory.INTERNAL,
                        "loadout_sensitivity_revalidation_scope_mismatch",
                    )
                evaluated = replace(evaluated, independently_validated=revalidation.valid)
                if revalidation.valid:
                    artifact = _PointArtifact(point_request, canonical, revalidation)
        return _ReferenceEvaluation(role, point_index, evaluated, canonical, artifact, reference_only, outcome)

    def _evaluate_point(
        self,
        point_request: SensitivityRequest,
        outcome: SolverOutcome,
        elapsed_ms: int,
    ) -> PointSolveResult:
        status = PointSolveStatus(outcome.status.value)
        if outcome.payload is None:
            approved_infeasible = (
                status is PointSolveStatus.INFEASIBLE
                and outcome.all_stages_optimal
                and outcome.candidate_complete
                and outcome.procurement_complete
            )
            return PointSolveResult(
                status,
                None,
                None,
                None,
                None,
                None,
                outcome.procurement_complete,
                outcome.candidate_complete,
                approved_infeasible,
                _integer_or_none(outcome.best_bound),
                elapsed_ms,
            )
        payload = outcome.payload.to_dict()
        cost_field = "purchaseCostRUB" if isinstance(point_request.specification, OptimizeSpec) else "netCostRUB"
        cost = _integer(payload.get(cost_field), cost_field)
        return PointSolveResult(
            status,
            _text(payload.get("solutionId"), "solutionId"),
            _integer(payload.get("ergonomicsMilli"), "ergonomicsMilli"),
            _integer(payload.get("recoilPercentageMilli"), "recoilPercentageMilli"),
            cost,
            _integer(payload.get("scoreMicro"), "scoreMicro"),
            outcome.procurement_complete,
            outcome.candidate_complete,
            False,
            _integer_or_none(outcome.best_bound),
            elapsed_ms,
        )


class SensitivityCanonicalResultBuilder:
    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        outcome: SolverOutcome,
    ) -> CanonicalResult:
        if not isinstance(request, SensitivityRequest) or outcome.payload is None:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_payload_missing")
        return CanonicalResult(
            "loadout_sensitivity",
            outcome.payload,
            incomplete_reasons=outcome.incomplete_reasons,
            diagnostics=outcome.diagnostics,
        )


class SensitivityAggregateRevalidator:
    """Verify the aggregate contains only point proofs produced by this slice."""

    def revalidate(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        result: CanonicalResult,
    ) -> RevalidationOutcome:
        if not isinstance(request, SensitivityRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_request_required")
        payload = result.payload.to_dict()
        diagnostics: list[ApplicationDiagnostic] = []
        if payload.get("contract") != SENSITIVITY_DOMAIN_CONTRACT:
            diagnostics.append(ApplicationDiagnostic("loadout_sensitivity_contract_invalid"))
        if payload.get("contextIdentity") != snapshot.context_identity:
            diagnostics.append(ApplicationDiagnostic("loadout_sensitivity_context_mismatch"))
        points = payload.get("points")
        if not isinstance(points, list):
            diagnostics.append(ApplicationDiagnostic("loadout_sensitivity_points_invalid"))
            points = []
        approved_count = 0
        for raw in points:
            if not isinstance(raw, Mapping):
                diagnostics.append(ApplicationDiagnostic("loadout_sensitivity_point_invalid"))
                continue
            approved = raw.get("approved") is True
            if approved:
                approved_count += 1
            if raw.get("solutionId") is not None and (
                (
                    raw.get("referenceOnly") is not True
                    and (not approved or raw.get("independentlyRevalidated") is not True)
                )
                or not isinstance(raw.get("pointPayload"), Mapping)
            ):
                diagnostics.append(ApplicationDiagnostic("loadout_sensitivity_point_not_revalidated"))
        if payload.get("approvedPointCount") != approved_count:
            diagnostics.append(ApplicationDiagnostic("loadout_sensitivity_approved_count_mismatch"))
        return RevalidationOutcome(not diagnostics, snapshot.context_identity, tuple(diagnostics))


def create_sensitivity_binding(
    projector: SensitivityProjectionPort,
    point_solver: LoadoutSolverPort,
    point_canonicalizer: CanonicalResultPort,
    point_revalidator: RevalidationPort,
    reference_solver: SensitivityReferencePort,
    evidence_ledger: SensitivityEvidenceLedger,
) -> OperationBinding:
    """Return the T22-owned binding for T23's six-command composition root."""
    validator: RequestValidatorPort = SensitivityRequestValidator()
    model: LoadoutModelPort = SensitivityOperationModelBuilder(projector)
    return OperationBinding(
        validator,
        model,
        SensitivitySweepSolver(
            point_solver,
            point_canonicalizer,
            point_revalidator,
            reference_solver,
            evidence_ledger,
        ),
        SensitivityCanonicalResultBuilder(),
        SensitivityAggregateRevalidator(),
        supports_partial=True,
    )


class SensitivityApplicationKernelPort(Protocol):
    def sensitivity(self, request: SensitivityRequest, execution: ExecutionControl) -> SensitivityApplicationResult: ...


class SensitivityPersistencePort(Protocol):
    def save_run(
        self,
        draft: SensitivityRunDraft,
        *,
        save_partial: bool,
        independently_revalidated_points: tuple[tuple[str, int], ...],
    ) -> PersistenceReceipt: ...

    def save_selected_solution(
        self,
        candidate: DeliveryCandidate,
        request: SaveRequest,
        *,
        save_partial: bool,
        evidence: RevalidatedSensitivitySelection,
    ) -> PersistenceReceipt: ...


@dataclass(frozen=True, slots=True)
class SensitivityServiceResult:
    application: SensitivityApplicationResult
    evidence: SensitivityRunEvidence | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.application, SensitivityApplicationResult):
            raise ValueError("application must be SensitivityApplicationResult")
        domain = self.application.domain.to_dict()
        if domain.get("contract") != SENSITIVITY_DOMAIN_CONTRACT:
            raise ValueError("application result is not a sensitivity v1 result")
        if self.evidence is not None and not isinstance(self.evidence, SensitivityRunEvidence):
            raise ValueError("evidence must be SensitivityRunEvidence")

    @property
    def partial(self) -> bool:
        return self.application.partial

    def to_dict(self) -> dict[str, object]:
        return cast(dict[str, object], self.application.to_dict())


class LoadoutSensitivityService:
    """Public T22 service with separate, explicit persistence operations."""

    def __init__(
        self,
        application: SensitivityApplicationKernelPort,
        persistence: SensitivityPersistencePort | None = None,
        evidence_ledger: SensitivityEvidenceLedger | None = None,
    ) -> None:
        self._application = application
        self._persistence = persistence
        self._evidence_ledger = evidence_ledger
        self._evidence_lock = Lock()
        self._issued_evidence: dict[int, SensitivityRunEvidence] = {}

    def analyze(self, request: SensitivityRequest, execution: ExecutionControl) -> SensitivityServiceResult:
        if not isinstance(request, SensitivityRequest):
            raise ValueError("request must be SensitivityRequest")
        if request.output.requested:
            raise ValueError("sensitivity analysis persistence must use an explicit service save operation")
        application = self._application.sensitivity(request, execution)
        if self._evidence_ledger is None:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_evidence_ledger_unavailable")
        evidence = self._evidence_ledger.claim(application)
        with self._evidence_lock:
            self._issued_evidence[id(evidence)] = evidence
        return SensitivityServiceResult(application, evidence)

    def save_run(self, result: SensitivityServiceResult, *, save_partial: bool) -> PersistenceReceipt:
        persistence = self._require_persistence()
        if result.partial and not save_partial:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_partial_save_not_authorized")
        evidence = self._require_bound_evidence(result)
        draft, approved = _run_draft(result.application, evidence)
        if not draft.points:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_partial_save_requires_point")
        return persistence.save_run(
            draft,
            save_partial=save_partial,
            independently_revalidated_points=approved,
        )

    def save_selected(
        self,
        result: SensitivityServiceResult,
        *,
        axis: str,
        point_index: int,
        request: SaveRequest,
        save_partial: bool,
    ) -> PersistenceReceipt:
        persistence = self._require_persistence()
        if result.partial and not save_partial:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_partial_save_not_authorized")
        evidence = self._require_bound_evidence(result)
        point_evidence, row = _selected_point(result.application, evidence, axis, point_index)
        point = point_evidence.point
        status = SolverStatus.OPTIMAL if point.proof_status == "optimal" else SolverStatus.FEASIBLE
        candidate = DeliveryCandidate(
            LoadoutCommand.SENSITIVITY,
            status,
            result.application.request,
            result.application.context,
            result.application.context_identity,
            point_evidence.canonical.payload,
            result.partial,
            result.application.incomplete_reasons,
            _nonnegative_integer(row.get("elapsedMs"), "elapsedMs"),
            result.application.warnings,
            result.application.diagnostics,
        )
        selection_evidence = RevalidatedSensitivitySelection(
            point,
            point_evidence.revalidation,
        )
        return persistence.save_selected_solution(
            candidate,
            request,
            save_partial=save_partial,
            evidence=selection_evidence,
        )

    def _require_persistence(self) -> SensitivityPersistencePort:
        if self._persistence is None:
            raise LoadoutPortError(PortErrorCategory.EXTERNAL, "loadout_sensitivity_persistence_unavailable")
        return self._persistence

    def _require_bound_evidence(self, result: SensitivityServiceResult) -> SensitivityRunEvidence:
        evidence = _require_bound_evidence(result)
        with self._evidence_lock:
            issued = self._issued_evidence.get(id(evidence))
        if issued is not evidence:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_sensitivity_evidence_mismatch")
        return evidence


def current_slider_index_from_snapshot(request: SensitivityRequest, snapshot: FrozenLoadoutSnapshot) -> int:
    """Read the versioned CLI slider coordinate or derive its nearest grid cell."""
    parameters = dict(snapshot.context.parameters)
    raw = parameters.get(CURRENT_LOG_PARAMETER)
    if raw is not None:
        if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw < WEIGHT_POINT_COUNT:
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_sensitivity_current_log_invalid")
        return raw
    target = request.specification.recoil_weight_milli
    best_index = 0
    best_distance: int | None = None

    for point in recoil_weight_grid():
        milli = int((point.weight * Decimal(1000)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        distance = abs(milli - target)
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best_index = point.index
    return best_index


def _request_for_point(request: SensitivityRequest, point: SensitivityPointRequest) -> SensitivityRequest:
    specification = request.specification
    budget = point.budget_max_rub
    weight_milli = (
        specification.recoil_weight_milli
        if point.axis is SensitivityAxis.BUDGET
        else _weight_milli(point.recoil_weight)
    )
    constraints = replace(specification.constraints, budget_max_rub=budget, allow_unpriced=False)
    point_specification = replace(specification, constraints=constraints, recoil_weight_milli=weight_milli)
    return SensitivityRequest(request.snapshot, point_specification, request.analysis, OutputOptions())


def _operation_for_point(
    model: SensitivityOperationModel,
    request: SensitivityRequest,
    point: SensitivityPointRequest,
) -> ProductionOperationModel:
    budget = request.specification.constraints.budget_max_rub
    weight_milli = request.specification.recoil_weight_milli
    return ProductionOperationModel(
        LoadoutCommand.SENSITIVITY,
        model.context_identity,
        FrozenJsonObject.from_mapping(
            {
                "axis": point.axis.value,
                "budgetMaxRUB": budget,
                "recoilWeightMilli": weight_milli,
                "requiredCategoryGroups": [list(row) for row in model.projection.required_category_groups],
            }
        ),
        model.projection.production_model,
        ProductionSolveKind.SENSITIVITY_POINT,
        weight_milli,
        model.projection.constraints,
        SensitivitySolvePoint(weight_milli, budget, True),
    )


def _unbounded_request(request: SensitivityRequest) -> SensitivityRequest:
    specification = request.specification
    constraints = replace(specification.constraints, budget_max_rub=None, allow_unpriced=False)
    return SensitivityRequest(
        request.snapshot,
        replace(specification, constraints=constraints),
        request.analysis,
        OutputOptions(),
    )


def _reference_operation(
    model: SensitivityOperationModel,
    request: SensitivityRequest,
    role: str,
) -> ProductionOperationModel:
    weight_milli = request.specification.recoil_weight_milli
    return ProductionOperationModel(
        LoadoutCommand.SENSITIVITY,
        model.context_identity,
        FrozenJsonObject.from_mapping(
            {
                "axis": SensitivityAxis.BUDGET.value,
                "referenceRole": role,
                "budgetMaxRUB": None,
                "recoilWeightMilli": weight_milli,
                "requiredCategoryGroups": [list(row) for row in model.projection.required_category_groups],
            }
        ),
        model.projection.production_model,
        ProductionSolveKind.SENSITIVITY_POINT,
        weight_milli,
        replace(model.projection.constraints, budget_max_rub=None),
        SensitivitySolvePoint(weight_milli, None, True),
    )


def _restore_cached_budget_report(
    report: BudgetSensitivityReport,
    cached: Mapping[tuple[str, int], PointSolveResult],
) -> BudgetSensitivityReport:
    """Keep a proven priority point when the shared deadline expires after its solve."""
    rows: list[BudgetSensitivityPoint] = []
    solutions = {solution.solution_id: solution for solution in report.solutions}
    for row in report.points:
        result = cached.get((SensitivityAxis.BUDGET.value, row.budget_max_rub))
        if result is None or row.status is not PointSolveStatus.CANCELLED:
            rows.append(row)
            continue
        publish_solution = result.solution_publishable
        reasons = _point_not_proven_reasons(result)
        rows.append(
            BudgetSensitivityPoint(
                row.ordinal,
                row.budget_max_rub,
                result.status,
                result.solution_id if publish_solution else None,
                result.score_milli if publish_solution else None,
                result.proven,
                reasons,
                result.ergonomics_milli if publish_solution else None,
                result.recoil_percentage_milli if publish_solution else None,
                result.cost_rub if publish_solution else None,
                result.best_bound_milli,
                result.elapsed_ms,
                result.candidate_set_complete,
                result.procurement_proof_complete,
                result.independently_validated,
            )
        )
        if publish_solution and result.solution_id is not None:
            assert result.ergonomics_milli is not None and result.recoil_percentage_milli is not None
            candidate = SensitivitySolution(
                result.solution_id,
                result.ergonomics_milli,
                result.recoil_percentage_milli,
            )
            previous = solutions.get(candidate.solution_id)
            if previous is not None and previous != candidate:
                raise LoadoutPortError(
                    PortErrorCategory.INTERNAL,
                    "loadout_sensitivity_solution_identity_conflict",
                )
            solutions[candidate.solution_id] = candidate
    return replace(report, points=tuple(rows), solutions=tuple(solutions[key] for key in sorted(solutions)))


def _aggregate_domain(
    model: SensitivityOperationModel,
    budget: BudgetSensitivityReport | None,
    weight: WeightSensitivityReport | None,
    artifacts: Mapping[tuple[str, int], _PointArtifact],
    references: tuple[_ReferenceEvaluation, ...],
    *,
    timeout_seconds: float,
) -> dict[str, object]:
    points: list[dict[str, object]] = []
    if budget is not None:
        points.extend(_budget_rows(budget, artifacts))
    if weight is not None:
        points.extend(_weight_rows(weight, artifacts))
    reference_rows = [_reference_row(reference) for reference in references]
    points.extend(reference_rows)
    solutions: dict[str, object] = {}
    for solution in _merged_solutions(budget, weight):
        solutions[solution.solution_id] = {
            "solutionId": solution.solution_id,
            "ergonomicsMilli": solution.ergonomics_milli,
            "recoilPercentageMilli": solution.recoil_percentage_milli,
        }
    for reference in references:
        result = reference.result
        if result.solution_id is None:
            continue
        candidate = {
            "solutionId": result.solution_id,
            "ergonomicsMilli": result.ergonomics_milli,
            "recoilPercentageMilli": result.recoil_percentage_milli,
        }
        previous = solutions.get(result.solution_id)
        if previous is not None and previous != candidate:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_solution_identity_conflict")
        solutions[result.solution_id] = candidate
    build_mode = "full" if isinstance(model.request.specification, OptimizeSpec) else "incremental"
    return {
        "contract": SENSITIVITY_DOMAIN_CONTRACT,
        "contextIdentity": model.context_identity,
        "buildMode": build_mode,
        "effectiveTimeoutSeconds": timeout_seconds,
        "budgetSensitivity": None if budget is None else _budget_report_dict(budget, reference_rows),
        "recoilWeightSensitivity": None if weight is None else _weight_report_dict(weight, artifacts),
        "solutions": solutions,
        "points": points,
        "solverRuns": [_solver_run_dict(row) for row in points if row.get("proofFrom") is None],
    }


def _budget_rows(
    report: BudgetSensitivityReport,
    artifacts: Mapping[tuple[str, int], _PointArtifact],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    previous: _PointArtifact | None = None
    for point in report.points:
        artifact = artifacts.get((SensitivityAxis.BUDGET.value, point.budget_max_rub))
        row = _point_row(
            SensitivityAxis.BUDGET.value,
            point.ordinal,
            str(point.budget_max_rub),
            point.status,
            point.solution_id,
            point.proven,
            point.not_proven_reasons,
            point.ergonomics_milli,
            point.recoil_percentage_milli,
            point.cost_rub,
            point.score_milli,
            point.best_bound_milli,
            point.elapsed_ms,
            point.candidate_set_complete,
            point.procurement_proof_complete,
            point.independently_validated,
            artifact,
        )
        row["proofFrom"] = "unbounded_performance" if point.proof_from == -1 else point.proof_from
        changed, summary = _structure_change(previous, artifact)
        row["changedFromPrevious"] = changed
        row["unchangedFromPrevious"] = None if changed is None else not changed
        row["structureDiffSummary"] = summary
        rows.append(row)
        previous = artifact
    return rows


def _weight_rows(
    report: WeightSensitivityReport,
    artifacts: Mapping[tuple[str, int], _PointArtifact],
) -> list[dict[str, object]]:
    roles = {boundary.point.slider_index: [role.value for role in boundary.roles] for boundary in report.boundaries}
    rows: list[dict[str, object]] = []
    previous: _PointArtifact | None = None
    for point in report.evaluated_points:
        artifact = artifacts.get((SensitivityAxis.RECOIL_WEIGHT.value, point.slider_index))
        row = _point_row(
            SensitivityAxis.RECOIL_WEIGHT.value,
            point.slider_index,
            str(point.slider),
            point.status,
            point.solution_id,
            point.proven,
            point.not_proven_reasons,
            point.ergonomics_milli,
            point.recoil_percentage_milli,
            point.cost_rub,
            point.score_milli,
            point.best_bound_milli,
            point.elapsed_ms,
            point.candidate_set_complete,
            point.procurement_proof_complete,
            point.independently_validated,
            artifact,
        )
        row["proofFrom"] = point.proof_from
        row["performanceOnly"] = True
        row["procurementProofComplete"] = None
        if point.cost_rub is None:
            row["selectable"] = False
        row["slider"] = float(point.slider)
        row["actualWeight"] = float(point.recoil_weight)
        row["roles"] = roles.get(point.slider_index, [])
        changed, summary = _structure_change(previous, artifact)
        row["changedFromPrevious"] = changed
        row["structureDiffSummary"] = summary
        rows.append(row)
        previous = artifact
    return rows


def _point_row(
    axis: str,
    point_index: int,
    requested_value: str,
    status: PointSolveStatus,
    solution_id: str | None,
    proven: bool,
    reasons: tuple[str, ...],
    ergonomics_milli: int | None,
    recoil_percentage_milli: int | None,
    cost_rub: int | None,
    score_milli: int | None,
    best_bound_milli: int | None,
    elapsed_ms: int,
    candidate_complete: bool,
    procurement_complete: bool,
    independently_validated: bool,
    artifact: _PointArtifact | None,
) -> dict[str, object]:
    approved = (status is PointSolveStatus.INFEASIBLE and proven) or artifact is not None
    selectable = solution_id is not None and artifact is not None
    row: dict[str, object] = {
        "axis": axis,
        "pointIndex": point_index,
        "requestedValue": requested_value,
        "status": status.value,
        "proofStatus": status.value.lower(),
        "solutionId": solution_id if selectable else None,
        "selectable": selectable,
        "approved": approved,
        "proven": proven,
        "notProvenReasons": list(reasons),
        "ergonomicsMilli": ergonomics_milli if selectable else None,
        "recoilPercentageMilli": recoil_percentage_milli if selectable else None,
        "costRUB": cost_rub if selectable else None,
        "weightedScoreMicro": score_milli if selectable else None,
        "bestBoundMicro": best_bound_milli,
        "elapsedMs": elapsed_ms,
        "allStagesOptimal": status is PointSolveStatus.OPTIMAL,
        "candidateSetComplete": candidate_complete,
        "procurementProofComplete": procurement_complete,
        "independentlyRevalidated": artifact is not None and independently_validated,
    }
    if artifact is not None:
        row["pointPayload"] = artifact.canonical.payload.to_dict()
        row["revalidationDiagnostics"] = [item.to_dict() for item in artifact.revalidation.diagnostics]
    return row


def _budget_report_dict(
    report: BudgetSensitivityReport,
    references: list[dict[str, object]],
) -> dict[str, object]:
    return {
        "pointCount": len(report.points),
        "searchMethod": "budget_interval_bisection_v1",
        "partial": report.partial,
        "incompleteReasons": list(report.incomplete_reasons),
        "references": references,
        "points": [
            {
                "pointIndex": point.ordinal,
                "budgetMaxRUB": point.budget_max_rub,
                "proofFrom": "unbounded_performance" if point.proof_from == -1 else point.proof_from,
                "status": point.status.value,
                "solutionId": point.solution_id,
                "costRUB": point.cost_rub,
                "proven": point.proven,
                "proofStatus": point.status.value.lower(),
                "notProvenReasons": list(point.not_proven_reasons),
                "weightedScoreMicro": point.score_milli,
                "bestBoundMicro": point.best_bound_milli,
                "elapsedMs": point.elapsed_ms,
                "allStagesOptimal": point.status is PointSolveStatus.OPTIMAL,
                "candidateSetComplete": point.candidate_set_complete,
                "procurementProofComplete": point.procurement_proof_complete,
                "independentlyRevalidated": point.independently_validated,
            }
            for point in report.points
        ],
    }


def _weight_report_dict(
    report: WeightSensitivityReport,
    artifacts: Mapping[tuple[str, int], _PointArtifact],
) -> dict[str, object]:
    previous: _PointArtifact | None = None
    boundary_rows: list[dict[str, object]] = []
    for boundary in report.boundaries:
        artifact = artifacts.get((SensitivityAxis.RECOIL_WEIGHT.value, boundary.point.slider_index))
        row = _boundary_dict(boundary)
        changed, summary = _structure_change(previous, artifact)
        row["changedFromPrevious"] = changed
        row["structureDiffSummary"] = summary
        boundary_rows.append(row)
        previous = artifact
    return {
        "gridPointCount": report.grid_point_count,
        "performanceOnly": True,
        "provenPointCount": sum(pt.proven for pt in report.evaluated_points),
        "inferredPointCount": sum(pt.proof_from is not None for pt in report.evaluated_points),
        "evaluatedPointCount": report.evaluated_point_count,
        "searchMethod": report.search_method,
        "scanCompleted": report.grid_point_count if report.boundaries_proven else None,
        "boundariesProven": report.boundaries_proven,
        "timedOut": "deadline_exceeded" in report.incomplete_reasons,
        "partial": report.partial,
        "incompleteReasons": list(report.incomplete_reasons),
        "boundaries": boundary_rows,
    }


def _boundary_dict(boundary: WeightBoundary) -> dict[str, object]:
    point = boundary.point
    return {
        "pointIndex": point.slider_index,
        "slider": float(point.slider),
        "actualWeight": float(point.recoil_weight),
        "solutionId": point.solution_id,
        "ergonomicsMilli": point.ergonomics_milli,
        "costRUB": point.cost_rub,
        "weightedScoreMicro": point.score_milli,
        "bestBoundMicro": point.best_bound_milli,
        "elapsedMs": point.elapsed_ms,
        "status": point.status.value,
        "proofStatus": point.status.value.lower(),
        "notProvenReasons": list(point.not_proven_reasons),
        "allStagesOptimal": point.status is PointSolveStatus.OPTIMAL,
        "candidateSetComplete": point.candidate_set_complete,
        "procurementProofComplete": None,
        "proofFrom": point.proof_from,
        "independentlyRevalidated": point.independently_validated,
        "roles": [role.value for role in boundary.roles],
        "provesErgonomicsBoundary": boundary.proves_ergonomics_boundary,
    }


def _reference_row(reference: _ReferenceEvaluation) -> dict[str, object]:
    point = reference.result
    selectable = reference.artifact is not None and point.solution_id is not None
    row: dict[str, object] = {
        "axis": SensitivityAxis.BUDGET.value,
        "pointIndex": reference.point_index,
        "requestedValue": reference.role,
        "role": reference.role,
        "effectiveBudgetMaxRUB": None,
        "referenceOnly": reference.reference_only,
        "status": point.status.value,
        "proofStatus": point.status.value.lower(),
        "solutionId": point.solution_id,
        "selectable": selectable,
        "approved": selectable,
        "proven": (
            point.status is PointSolveStatus.OPTIMAL
            and point.candidate_set_complete
            and point.procurement_proof_complete
            and (reference.reference_only or point.independently_validated)
        ),
        "notProvenReasons": list(_point_not_proven_reasons(point, reference.reference_only)),
        "ergonomicsMilli": point.ergonomics_milli,
        "recoilPercentageMilli": point.recoil_percentage_milli,
        "costRUB": point.cost_rub,
        "weightedScoreMicro": point.score_milli,
        "bestBoundMicro": point.best_bound_milli,
        "elapsedMs": point.elapsed_ms,
        "allStagesOptimal": point.status is PointSolveStatus.OPTIMAL,
        "candidateSetComplete": point.candidate_set_complete,
        "procurementProofComplete": point.procurement_proof_complete,
        "independentlyRevalidated": point.independently_validated,
        "changedFromPrevious": None,
        "unchangedFromPrevious": None,
        "structureDiffSummary": None,
    }
    if reference.canonical is not None:
        row["pointPayload"] = reference.canonical.payload.to_dict()
    if reference.artifact is not None:
        row["revalidationDiagnostics"] = [item.to_dict() for item in reference.artifact.revalidation.diagnostics]
    return row


def _point_not_proven_reasons(point: PointSolveResult, reference_only: bool = False) -> tuple[str, ...]:
    reasons: set[str] = set()
    if point.status is PointSolveStatus.FEASIBLE:
        reasons.add("solver_not_optimal")
    elif point.status is PointSolveStatus.UNKNOWN:
        reasons.add("solver_unknown")
    elif point.status is PointSolveStatus.CANCELLED:
        reasons.add("cancelled")
    if point.status in (PointSolveStatus.OPTIMAL, PointSolveStatus.FEASIBLE):
        if not point.procurement_proof_complete:
            reasons.add("procurement_proof_incomplete")
        if not point.candidate_set_complete:
            reasons.add("candidate_frontier_truncated")
        if not point.independently_validated and not reference_only:
            reasons.add("independent_validation_missing")
    return tuple(sorted(reasons))


def _solver_run_dict(point: Mapping[str, object]) -> dict[str, object]:
    axis = _text(point.get("axis"), "axis")
    point_index = _integer(point.get("pointIndex"), "pointIndex")
    return {
        "solverRunId": f"{axis}:{point_index}",
        "axis": axis,
        "pointIndex": point_index,
        "status": point.get("status"),
        "elapsedMs": point.get("elapsedMs"),
        "primaryObjectiveValue": point.get("weightedScoreMicro"),
        "primaryBestBound": point.get("bestBoundMicro"),
        "allStagesOptimal": point.get("allStagesOptimal"),
        "candidateSetComplete": point.get("candidateSetComplete"),
        "procurementProofComplete": point.get("procurementProofComplete"),
    }


def _structure_change(
    previous: _PointArtifact | None,
    current: _PointArtifact | None,
) -> tuple[bool | None, dict[str, object] | None]:
    if previous is None or current is None:
        return None, None
    previous_id = _optional_storage_text(previous.canonical, "structureId") or _optional_storage_text(
        previous.canonical,
        "solutionId",
    )
    current_id = _optional_storage_text(current.canonical, "structureId") or _optional_storage_text(
        current.canonical,
        "solutionId",
    )
    changed = previous_id != current_id
    if not changed:
        return False, {"available": True, "added": [], "removed": [], "replaced": []}
    before = _storage_nodes(previous.canonical)
    after = _storage_nodes(current.canonical)
    if before is None or after is None:
        return True, {"available": False, "added": [], "removed": [], "replaced": []}
    added = sorted(path for path in after.keys() - before.keys())
    removed = sorted(path for path in before.keys() - after.keys())
    replaced = sorted(path for path in before.keys() & after.keys() if before[path] != after[path])
    return True, {"available": True, "added": added, "removed": removed, "replaced": replaced}


def _optional_storage_text(result: CanonicalResult, field: str) -> str | None:
    storage = result.payload.to_dict().get("storage")
    if not isinstance(storage, Mapping):
        return None
    value = storage.get(field)
    return value if isinstance(value, str) and value.strip() == value else None


def _storage_nodes(result: CanonicalResult) -> dict[str, str] | None:
    storage = result.payload.to_dict().get("storage")
    if not isinstance(storage, Mapping):
        return None
    nodes = storage.get("nodes")
    if not isinstance(nodes, list):
        return None
    mapped: dict[str, str] = {}
    for raw in nodes:
        if not isinstance(raw, Mapping):
            return None
        path = raw.get("pathKey", raw.get("path"))
        item_id = raw.get("itemId")
        if not isinstance(path, str) or not isinstance(item_id, str) or path in mapped:
            return None
        mapped[path] = item_id
    return mapped


def _merged_solutions(
    budget: BudgetSensitivityReport | None,
    weight: WeightSensitivityReport | None,
) -> tuple[SensitivitySolution, ...]:
    values: dict[str, SensitivitySolution] = {}
    for report in (budget, weight):
        if report is None:
            continue
        for solution in report.solutions:
            existing = values.get(solution.solution_id)
            if existing is not None and existing != solution:
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_solution_identity_conflict")
            values[solution.solution_id] = solution
    return tuple(values[key] for key in sorted(values))


def _report_reasons(
    budget: BudgetSensitivityReport | None,
    weight: WeightSensitivityReport | None,
) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                *(budget.incomplete_reasons if budget is not None else ()),
                *(weight.incomplete_reasons if weight is not None else ()),
            }
        )
    )


def _reference_incomplete_reasons(references: tuple[_ReferenceEvaluation, ...]) -> tuple[str, ...]:
    return tuple(
        sorted(
            f"reference_{reference.role}_not_proven"
            for reference in references
            if not (
                reference.result.proven
                or (
                    reference.reference_only
                    and reference.result.status is PointSolveStatus.OPTIMAL
                    and reference.result.candidate_set_complete
                    and reference.result.procurement_proof_complete
                )
            )
        )
    )


def _run_evidence(
    model: SensitivityOperationModel,
    domain: FrozenJsonObject,
    artifacts: Mapping[tuple[str, int], _PointArtifact],
    references: tuple[_ReferenceEvaluation, ...],
) -> SensitivityRunEvidence:
    reference_artifacts = {
        (SensitivityAxis.BUDGET.value, reference.point_index): reference.artifact
        for reference in references
        if reference.artifact is not None
    }
    raw_points = domain.to_dict().get("points")
    if not isinstance(raw_points, list):  # pragma: no cover - constructed immediately above
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_points_invalid")
    evidence: list[SensitivityPointEvidence] = []
    for raw in raw_points:
        row = _mapping(raw, "point")
        if row.get("approved") is not True:
            continue
        if row.get("status") == PointSolveStatus.INFEASIBLE.value and row.get("proven") is True:
            continue
        axis = _text(row.get("axis"), "axis")
        point_index = _integer(row.get("pointIndex"), "pointIndex")
        artifact = reference_artifacts.get((axis, point_index))
        if artifact is None and axis == SensitivityAxis.BUDGET.value:
            requested_value = _text(row.get("requestedValue"), "requestedValue")
            try:
                budget_value = int(requested_value)
            except ValueError as error:  # pragma: no cover - constructed row invariant
                raise LoadoutPortError(
                    PortErrorCategory.INTERNAL,
                    "loadout_sensitivity_evidence_point_invalid",
                ) from error
            artifact = artifacts.get((axis, budget_value))
        elif artifact is None and axis == SensitivityAxis.RECOIL_WEIGHT.value:
            artifact = artifacts.get((axis, point_index))
        if artifact is None or not artifact.revalidation.valid:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_evidence_point_missing")
        point = _point_record(row)
        evidence.append(
            SensitivityPointEvidence(
                point,
                artifact.request,
                artifact.canonical,
                artifact.revalidation,
                FrozenJsonObject.from_mapping(row),
            )
        )
    return SensitivityRunEvidence(
        FrozenJsonObject.from_mapping(model.request.to_dict()),
        FrozenJsonObject.from_mapping(model.snapshot.context.as_dict()),
        model.context_identity,
        domain,
        tuple(sorted(evidence, key=lambda value: (value.point.axis, value.point.point_index))),
    )


def _evidence_key(
    request: FrozenJsonObject,
    context: FrozenJsonObject,
    context_identity: str,
    domain: FrozenJsonObject,
) -> tuple[FrozenJsonObject, FrozenJsonObject, str, FrozenJsonObject]:
    return request, context, context_identity, domain


def _application_evidence_key(
    application: SensitivityApplicationResult,
) -> tuple[FrozenJsonObject, FrozenJsonObject, str, FrozenJsonObject]:
    return _evidence_key(
        application.request,
        application.context,
        application.context_identity,
        application.domain,
    )


def _require_bound_evidence(result: SensitivityServiceResult) -> SensitivityRunEvidence:
    evidence = result.evidence
    if evidence is None or _application_evidence_key(result.application) != _evidence_key(
        evidence.request,
        evidence.context,
        evidence.context_identity,
        evidence.domain,
    ):
        raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_sensitivity_evidence_mismatch")
    return evidence


def _approved_point_count(domain: Mapping[str, object]) -> int:
    points = domain.get("points")
    if not isinstance(points, list):
        return 0
    return sum(1 for point in points if isinstance(point, Mapping) and point.get("approved") is True)


def _all_point_flag(domain: Mapping[str, object], field: str) -> bool:
    points = domain.get("points")
    if not isinstance(points, list) or not points:
        return False
    approved = tuple(point for point in points if isinstance(point, Mapping) and point.get("approved") is True)
    return bool(approved) and all(
        point.get(field) is True or (field == "procurementProofComplete" and point.get("performanceOnly") is True)
        for point in approved
    )


def _aggregate_status(
    partial: bool,
    approved_count: int,
    reason: CancellationReason | None,
) -> SolverStatus:
    if not partial:
        return SolverStatus.OPTIMAL
    if reason in (CancellationReason.EXPLICIT, CancellationReason.CTRL_C):
        return SolverStatus.CANCELLED
    if reason is CancellationReason.DEADLINE_EXCEEDED:
        return SolverStatus.UNKNOWN
    return SolverStatus.FEASIBLE if approved_count else SolverStatus.UNKNOWN


def _terminal_state(partial: bool, reason: CancellationReason | None) -> str:
    if not partial:
        return "complete"
    if reason is CancellationReason.DEADLINE_EXCEEDED:
        return "partial_timeout"
    if reason in (CancellationReason.EXPLICIT, CancellationReason.CTRL_C):
        return "cancelled"
    return "partial"


def _stop_reason(reason: CancellationReason | None) -> str:
    if reason is CancellationReason.DEADLINE_EXCEEDED:
        return "deadline_exceeded"
    if reason is CancellationReason.CTRL_C:
        return "ctrl_c"
    return "cancelled"


def _point_cache_key(point: SensitivityPointRequest) -> tuple[str, int]:
    if point.axis is SensitivityAxis.BUDGET:
        if point.budget_max_rub is None:  # pragma: no cover - request invariant
            raise ValueError("budget point is missing its coordinate")
        return point.axis.value, point.budget_max_rub
    if point.slider_index is None:  # pragma: no cover - request invariant
        raise ValueError("weight point is missing its coordinate")
    return point.axis.value, point.slider_index


def _weight_milli(weight: Decimal | None) -> int:
    if weight is None:  # pragma: no cover - request invariant
        raise ValueError("weight point is missing its recoil weight")
    return int((weight * Decimal(1000)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _run_draft(
    result: LoadoutApplicationResult,
    evidence: SensitivityRunEvidence,
) -> tuple[SensitivityRunDraft, tuple[tuple[str, int], ...]]:
    points: list[SensitivityPointRecord] = []
    approved: list[tuple[str, int]] = []
    for point_evidence in evidence.points:
        if (
            not point_evidence.revalidation.valid
            or point_evidence.revalidation.context_identity != result.context_identity
        ):
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_sensitivity_evidence_mismatch")
        points.append(point_evidence.point)
        approved.append((point_evidence.point.axis, point_evidence.point.point_index))
    domain = result.domain.to_dict()
    boundaries = domain.get("recoilWeightSensitivity")
    boundaries_proven = True
    if isinstance(boundaries, Mapping):
        boundaries_proven = boundaries.get("boundariesProven") is True
    draft = SensitivityRunDraft(
        _context(result.context.to_dict(), result.context_identity),
        result.request.to_dict(),
        "partial" if result.partial else "complete",
        boundaries_proven and not result.partial,
        tuple(points),
    )
    return draft, tuple(sorted(approved))


def _selected_point(
    result: LoadoutApplicationResult,
    evidence: SensitivityRunEvidence,
    axis: str,
    point_index: int,
) -> tuple[SensitivityPointEvidence, dict[str, object]]:
    if axis not in {SensitivityAxis.BUDGET.value, SensitivityAxis.RECOIL_WEIGHT.value}:
        raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_sensitivity_axis_invalid")
    if isinstance(point_index, bool) or not isinstance(point_index, int):
        raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_sensitivity_point_index_invalid")
    for point_evidence in evidence.points:
        point = point_evidence.point
        if point.axis != axis or point.point_index != point_index:
            continue
        row = point_evidence.public_row.to_dict()
        if (
            not point.selectable
            or not point_evidence.revalidation.valid
            or point_evidence.revalidation.context_identity != result.context_identity
            or row.get("independentlyRevalidated") is not True
        ):
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_sensitivity_selection_not_revalidated")
        return point_evidence, cast(dict[str, object], row)
    raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_sensitivity_point_not_found")


def _point_record(row: Mapping[str, object]) -> SensitivityPointRecord:
    selectable = row.get("selectable")
    if not isinstance(selectable, bool):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_selectable_invalid")
    return SensitivityPointRecord(
        _text(row.get("axis"), "axis"),
        _integer(row.get("pointIndex"), "pointIndex"),
        _text(row.get("requestedValue"), "requestedValue"),
        _optional_text(row.get("solutionId"), "solutionId"),
        _text(row.get("proofStatus"), "proofStatus"),
        selectable,
        {key: value for key, value in row.items() if key != "pointPayload"},
    )


def _context(value: Mapping[str, object], expected_identity: str) -> ComputationContext:
    raw_parameters = _mapping(value.get("parameters"), "parameters")
    parameters: list[tuple[str, ContextScalar]] = []
    for key, raw in raw_parameters.items():
        if not isinstance(raw, (str, int, bool, type(None))):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_context_invalid")
        parameters.append((key, raw))
    raw_mode = _text(value.get("mode"), "mode")
    if raw_mode not in {"pve", "pvp", "pvps"}:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_context_invalid")
    try:
        context = ComputationContext(
            _nonnegative_integer(value.get("schemaVersion"), "schemaVersion"),
            cast(GameMode, raw_mode),
            _text(value.get("catalogRevision"), "catalogRevision"),
            _text(value.get("economyGeneration"), "economyGeneration"),
            _optional_text(value.get("profileRevision"), "profileRevision"),
            _text(value.get("rulesVersion"), "rulesVersion"),
            tuple(sorted(parameters)),
        )
    except ValueError as error:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_context_invalid") from error
    if context.identity != expected_identity:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_context_mismatch")
    return context


def _mapping(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_sensitivity_{field}_invalid")
    return {str(key): child for key, child in value.items()}


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_sensitivity_{field}_invalid")
    return value


def _optional_text(value: object, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_sensitivity_{field}_invalid")
    return value


def _nonnegative_integer(value: object, field: str) -> int:
    checked = _integer(value, field)
    if checked < 0:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_sensitivity_{field}_invalid")
    return checked


def _integer_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


__all__ = [
    "CP_SAT_SAFE_INT_MAX",
    "CURRENT_LOG_PARAMETER",
    "SENSITIVITY_DOMAIN_CONTRACT",
    "LoadoutSensitivityService",
    "SensitivityAggregateRevalidator",
    "SensitivityCanonicalResultBuilder",
    "SensitivityEvidenceLedger",
    "SensitivityOperationModel",
    "SensitivityOperationModelBuilder",
    "SensitivityPersistencePort",
    "SensitivityProjection",
    "SensitivityProjectionPort",
    "SensitivityReferencePort",
    "SensitivityReferenceRole",
    "SensitivityRequestValidator",
    "SensitivityServiceResult",
    "SensitivitySweepSolver",
    "create_sensitivity_binding",
    "current_slider_index_from_snapshot",
]
