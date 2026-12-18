"""Concrete frozen-data adapters used by the M3 Loadout composition root."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace

from tarkov_optimizer_cli.errors import EXIT_CONFLICT, EXIT_EXTERNAL, AppError, data_error
from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    ExecutionControl,
    MonotonicDeadline,
    ProgressSink,
    StopToken,
)
from tarkov_optimizer_cli.loadout_lifecycle import ResultSource
from tarkov_optimizer_cli.loadout_model import sight_items
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    CanonicalResult,
    DeliveryCandidate,
    FrozenJsonObject,
    LoadoutPortError,
    OperationModel,
    PortErrorCategory,
    RevalidationOutcome,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_preset_repository import LoadoutPresetRepository
from tarkov_optimizer_cli.loadout_preset_service import PresetLifecycleCandidate, PresetRecoveryAllocation
from tarkov_optimizer_cli.loadout_production import (
    MaterializedLoadout,
    ProductionBaseline,
    application_diagnostics,
    attribute_bounds,
    build_production_baseline,
    build_tree_from_records,
    materialize_fixed_tree,
    materialize_solver_solution,
    project_production_model,
    proof_payload,
    recovery_allocations,
)
from tarkov_optimizer_cli.loadout_repository import LoadoutNodeRecord, includes_root_procurement
from tarkov_optimizer_cli.loadout_reprice_service import (
    FixedTreeRevalidationEvidence,
    ManualTreeDocument,
    RepriceEvaluation,
    RepriceServiceRequest,
    canonical_loadout_structure_id,
)
from tarkov_optimizer_cli.loadout_requests import (
    AttributeConstraint,
    LoadoutApplicationRequest,
    LoadoutCommand,
    LoadoutConstraints,
    OptimizeSpec,
    PresetRequest,
    PresetSpec,
    RecoveryPolicy,
    SensitivityRequest,
)
from tarkov_optimizer_cli.loadout_result_mapper import LoadoutPersistenceRequest
from tarkov_optimizer_cli.loadout_revalidation import (
    BudgetBasis,
    IncrementalBudgetFacts,
    LoadoutRevalidationRequest,
    revalidate_fixed_loadout,
)
from tarkov_optimizer_cli.loadout_sensitivity_service import (
    SensitivityOperationModel,
    SensitivityProjection,
    SensitivityReferencePort,
    SensitivityReferenceRole,
    current_slider_index_from_snapshot,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_solver_integration import (
    ProductionApplicationSolverAdapter,
    ProductionOperationModel,
    ProductionSolveKind,
)
from tarkov_optimizer_cli.loadout_solver_port import SensitivitySolvePoint
from tarkov_optimizer_cli.loadout_substitute import evaluate_substitutes
from tarkov_optimizer_cli.loadout_substitute_service import (
    SubstituteCandidateView,
    SubstituteEvaluation,
    SubstituteServiceRequest,
)
from tarkov_optimizer_cli.loadout_tree import (
    InstallationEdge,
    InstallationTree,
    build_installation_tree,
)
from tarkov_optimizer_cli.stored_loadout_hydrator import FrozenLoadoutOpen


class UnroutedValidator:
    def validate(self, request: LoadoutApplicationRequest) -> None:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_command_not_routed_through_application")


class UnroutedModelBuilder:
    def build(self, request: LoadoutApplicationRequest, snapshot: FrozenLoadoutSnapshot) -> OperationModel:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_command_not_routed_through_application")


class UnroutedSolver:
    def solve(
        self,
        model: OperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_command_not_routed_through_application")


class UnroutedCanonicalizer:
    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        outcome: SolverOutcome,
    ) -> CanonicalResult:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_command_not_routed_through_application")


class UnroutedRevalidator:
    def revalidate(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        result: CanonicalResult,
    ) -> RevalidationOutcome:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_command_not_routed_through_application")


class IncrementalPresetAdapter:
    """Evaluate and independently revalidate an official default-preset upgrade."""

    def __init__(self, presets: LoadoutPresetRepository, solver: ProductionSolverAdapter) -> None:
        self._presets = presets
        self._solver = solver

    def evaluate(
        self,
        request: PresetRequest,
        snapshot: FrozenLoadoutSnapshot,
        execution: ExecutionControl,
    ) -> PresetLifecycleCandidate:
        baseline = build_production_baseline(self._presets, request.specification, snapshot)
        projected = project_production_model(
            snapshot,
            request.specification.root_item_id,
            request.specification.constraints,
            baseline=baseline,
            locked_paths=request.specification.locked_paths,
            locked_subtree_paths=request.specification.locked_subtree_paths,
            flea_resale_item_limit=request.specification.recovery.flea_resale_item_limit,
        )
        model = ProductionOperationModel(
            LoadoutCommand.PRESET,
            snapshot.context_identity,
            FrozenJsonObject.from_mapping(
                {"requiredCategoryGroups": [list(row) for row in projected.required_category_groups]}
            ),
            projected.model,
            ProductionSolveKind.INCREMENTAL,
            request.specification.recoil_weight_milli,
            projected.constraints,
        )
        outcome = _solve_required_categories(self._solver, model, projected.required_category_groups, execution)
        stop = execution.poll()
        if stop.requested or outcome.status is SolverStatus.CANCELLED:
            code = (
                "loadout_deadline_exceeded"
                if stop.reason is CancellationReason.DEADLINE_EXCEEDED
                else "loadout_cancelled"
            )
            raise AppError(code, "默认预设求解已停止。", EXIT_CONFLICT, {"phaseCode": "solve"})
        if outcome.status is SolverStatus.UNKNOWN:
            raise AppError(
                "loadout_solver_unknown",
                "未能判定默认预设是否存在满足约束的升级结果。",
                EXIT_EXTERNAL,
                {
                    "phaseCode": "solve",
                    "candidateComplete": outcome.candidate_complete,
                    "procurementComplete": outcome.procurement_complete,
                    "diagnosticCodes": [row.code for row in outcome.diagnostics],
                },
            )
        if outcome.payload is None or outcome.status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE):
            raise data_error("loadout_preset_infeasible", "默认预设没有满足约束的升级结果。")
        solution = outcome.payload.to_dict()
        materialized = materialize_solver_solution(
            request.specification,
            snapshot,
            solution,
            baseline=baseline,
            source=ResultSource.OPTIMIZE.value,
        )
        allocations = recovery_allocations(
            baseline,
            _strings(solution.get("removedBaselineInstanceIds"), "removedBaselineInstanceIds"),
            flea_resale_item_limit=request.specification.recovery.flea_resale_item_limit,
        )
        purchase = _optional_int(solution.get("purchaseCostRUB"))
        net = _optional_signed_int(solution.get("netCostRUB"))
        removed = _int(solution.get("removedRecoveryNetRUB"), "removedRecoveryNetRUB")
        incomplete = tuple(sorted(set(outcome.incomplete_reasons)))
        domain = _preset_domain(request, snapshot, baseline, materialized, solution, allocations, outcome)
        delivery = DeliveryCandidate(
            LoadoutCommand.PRESET,
            outcome.status,
            FrozenJsonObject.from_mapping(request.to_dict()),
            FrozenJsonObject.from_mapping(snapshot.context.as_dict()),
            snapshot.context_identity,
            FrozenJsonObject.from_mapping(domain),
            False,
            incomplete,
            execution.deadline.elapsed_milliseconds(),
            ("unpriced_total_may_exceed_budget",)
            if purchase is None and request.specification.constraints.budget_max_rub is not None
            else (),
            outcome.diagnostics,
        )
        return PresetLifecycleCandidate(
            delivery,
            baseline.hydrated.preset_id,
            tuple(row.instance_id for row in baseline.instances),
            tuple(row.item_id for row in baseline.instances),
            tuple(baseline.path_by_instance_id[row.instance_id] for row in baseline.instances),
            materialized.retained_baseline_paths,
            tuple(row.instance_id for row in materialized.tree.instances),
            baseline.quote_set_identity,
            allocations,
            purchase,
            removed,
            net,
            "available" if baseline.direct_proof_complete else "unavailable",
        )

    def revalidate(
        self,
        request: PresetRequest,
        snapshot: FrozenLoadoutSnapshot,
        candidate: PresetLifecycleCandidate,
    ) -> RevalidationOutcome:
        baseline = build_production_baseline(self._presets, request.specification, snapshot)
        solution = _mapping(candidate.delivery.domain.to_dict().get("solution"), "solution")
        materialized = materialize_solver_solution(
            request.specification,
            snapshot,
            solution,
            baseline=baseline,
            source=ResultSource.OPTIMIZE.value,
        )
        diagnostics = _fixed_diagnostics(
            snapshot,
            materialized,
            budget_max_rub=request.specification.constraints.budget_max_rub,
            incremental_baseline_paths=materialized.retained_tree_paths,
            expected_domain=candidate.delivery.domain.to_dict(),
            baseline=baseline,
            solution=solution,
            constraints=request.specification.constraints,
        )
        return RevalidationOutcome(not diagnostics, snapshot.context_identity, diagnostics)


class ProductionRepriceAdapter:
    """Reprice a complete stored or explicit manual tree in one frozen context."""

    def evaluate(
        self,
        request: RepriceServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        source: FrozenLoadoutOpen | ManualTreeDocument,
        execution: ExecutionControl,
    ) -> RepriceEvaluation:
        tree = _source_tree(snapshot, source)
        constraints = _source_constraints(source)
        parent_id = source.result.lifecycle.result_id if isinstance(source, FrozenLoadoutOpen) else None
        budget = (
            source.result.lifecycle.budget_max_rub if isinstance(source, FrozenLoadoutOpen) else source.budget_max_rub
        )
        source_kind = ResultSource.REPRICE if isinstance(source, FrozenLoadoutOpen) else ResultSource.MANUAL_EDIT
        materialized = materialize_fixed_tree(
            snapshot,
            tree,
            source=source_kind.value,
            solution_id=_digest({"command": "reprice", "context": snapshot.context_identity, "tree": tree.solution_id}),
            budget_max_rub=budget,
            parent_result_id=parent_id,
            allow_violation_save=request.allow_violation_save,
            include_root=isinstance(source, FrozenLoadoutOpen) and includes_root_procurement(source.result.nodes),
        )
        domain = {
            "contract": "loadout.reprice.v1",
            "sourceResultId": parent_id,
            "manualTree": request.manual_tree is not None,
            "tree": materialized.summary,
            "storage": materialized.storage,
        }
        if constraints is not None:
            domain["constraints"] = constraints.to_dict()
        delivery = _delivery(
            LoadoutCommand.REPRICE,
            request.to_dict(),
            snapshot,
            domain,
            execution.deadline.elapsed_milliseconds(),
        )
        persistence = _persistence_request(
            delivery,
            snapshot,
            materialized,
            source_kind,
            request.to_dict(),
            budget,
            parent_id=parent_id,
            allow_violation_save=request.allow_violation_save,
        )
        return RepriceEvaluation(delivery, persistence)

    def revalidate(
        self,
        request: RepriceServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        evaluation: RepriceEvaluation,
    ) -> FixedTreeRevalidationEvidence:
        persistence = evaluation.persistence
        rebuilt = build_tree_from_records(snapshot, persistence.nodes[0].item_id, persistence.nodes)
        independent = materialize_fixed_tree(
            snapshot,
            rebuilt,
            source=persistence.source.value,
            solution_id=persistence.solution_id,
            budget_max_rub=persistence.budget_max_rub,
            parent_result_id=persistence.parent_result_id,
            allow_violation_save=persistence.allow_violation_save,
            include_root=includes_root_procurement(persistence.nodes),
        )
        return _fixed_evidence(snapshot, persistence, independent)


class ProductionSubstituteAdapter:
    """Simulate every substitute on the complete tree and publish only a priced child."""

    def evaluate(
        self,
        request: SubstituteServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        source: FrozenLoadoutOpen,
        execution: ExecutionControl,
    ) -> SubstituteEvaluation:
        tree = build_tree_from_records(
            snapshot,
            _root_item_id(source.result.nodes),
            source.result.nodes,
        )
        candidate_ids = request.request.candidate_item_ids or None
        simulation = evaluate_substitutes(
            tree,
            snapshot.catalog.projection,
            request.request.target_path,
            candidate_item_ids=candidate_ids,
        )
        constraints = _source_constraints(source)
        views: list[SubstituteCandidateView] = []
        materialized_by_id: dict[str, MaterializedLoadout] = {}
        for row in simulation.candidates:
            rejection_codes = {diagnostic.code for diagnostic in row.diagnostics}
            materialized: MaterializedLoadout | None = None
            if row.structural_compatible and row.simulated_tree is not None:
                try:
                    actual = _tree_with_catalog_attributes(snapshot, row.simulated_tree)
                    materialized = materialize_fixed_tree(
                        snapshot,
                        actual,
                        source=ResultSource.SUBSTITUTE.value,
                        solution_id=_digest(
                            {
                                "command": "substitute",
                                "parent": source.result.lifecycle.result_id,
                                "candidate": row.candidate_item_id,
                                "tree": actual.solution_id,
                            }
                        ),
                        budget_max_rub=source.result.lifecycle.budget_max_rub,
                        parent_result_id=source.result.lifecycle.result_id,
                        include_root=includes_root_procurement(source.result.nodes),
                    )
                    diagnostics = _fixed_diagnostics(
                        snapshot,
                        materialized,
                        budget_max_rub=source.result.lifecycle.budget_max_rub,
                        constraints=constraints,
                    )
                    rejection_codes.update(value.code for value in diagnostics)
                    if not diagnostics:
                        materialized_by_id[row.candidate_item_id] = materialized
                except AppError as error:
                    rejection_codes.add(error.code)
            selectable = materialized is not None and not rejection_codes
            if not selectable and not rejection_codes:
                rejection_codes.add("loadout_substitute_not_selectable")
            views.append(
                SubstituteCandidateView(
                    row.candidate_item_id,
                    row.structural_compatible,
                    selectable,
                    True,
                    row.replacement_path,
                    row.path_changes,
                    tuple(sorted(rejection_codes)),
                    tuple(sorted({path for diagnostic in row.diagnostics for path in diagnostic.paths})),
                )
            )
        selected = request.apply_candidate_id
        materialized = None if selected is None else materialized_by_id.get(selected)
        domain: dict[str, object] = {
            "contract": "loadout.substitute.v1",
            "sourceResultId": source.result.lifecycle.result_id,
            "targetPath": request.request.target_path,
            "tree": None if materialized is None else materialized.summary,
            "storage": None if materialized is None else materialized.storage,
        }
        if constraints is not None:
            domain["constraints"] = constraints.to_dict()
        delivery = _delivery(
            LoadoutCommand.SUBSTITUTE,
            request.to_dict(),
            snapshot,
            domain,
            execution.deadline.elapsed_milliseconds(),
        )
        persistence = None
        if materialized is not None:
            persistence = _persistence_request(
                delivery,
                snapshot,
                materialized,
                ResultSource.SUBSTITUTE,
                request.to_dict(),
                source.result.lifecycle.budget_max_rub,
                parent_id=source.result.lifecycle.result_id,
            )
        return SubstituteEvaluation(tuple(views), delivery, selected if materialized is not None else None, persistence)

    def revalidate(
        self,
        request: SubstituteServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        evaluation: SubstituteEvaluation,
    ) -> FixedTreeRevalidationEvidence:
        persistence = evaluation.persistence
        if persistence is None:
            raise data_error("loadout_substitute_persistence_missing", "替换结果缺少完整持久化候选。")
        rebuilt = build_tree_from_records(snapshot, _root_item_id(persistence.nodes), persistence.nodes)
        independent = materialize_fixed_tree(
            snapshot,
            rebuilt,
            source=ResultSource.SUBSTITUTE.value,
            solution_id=persistence.solution_id,
            budget_max_rub=persistence.budget_max_rub,
            parent_result_id=persistence.parent_result_id,
            include_root=includes_root_procurement(persistence.nodes),
        )
        return _fixed_evidence(snapshot, persistence, independent)


class ProductionSensitivityProjector:
    """Project one reusable full or incremental production model for a sweep."""

    def __init__(self, presets: LoadoutPresetRepository) -> None:
        self._presets = presets

    def project(self, request: SensitivityRequest, snapshot: FrozenLoadoutSnapshot) -> SensitivityProjection:
        specification = request.specification
        baseline: ProductionBaseline | None = None
        joint: ProductionBaseline | None = None
        if isinstance(specification, PresetSpec):
            baseline = build_production_baseline(self._presets, specification, snapshot)
            joint = baseline
            locked_paths = specification.locked_paths
            locked_subtrees = specification.locked_subtree_paths
            flea_limit = specification.recovery.flea_resale_item_limit
        else:
            if request.analysis.budget_enabled:
                joint = _optional_default_baseline(self._presets, specification, snapshot)
            locked_paths = ()
            locked_subtrees = ()
            flea_limit = 0
        performance = None
        if request.analysis.recoil_weight_enabled:
            from tarkov_optimizer_cli.loadout_performance import PerformanceSweep

            pure = project_production_model(
                snapshot,
                specification.root_item_id,
                replace(specification.constraints, budget_max_rub=None),
                baseline=baseline,
                locked_paths=locked_paths,
                locked_subtree_paths=locked_subtrees,
                performance_only=True,
            )
            performance = PerformanceSweep(snapshot, pure, specification.constraints)
            if not request.analysis.budget_enabled:
                return SensitivityProjection(
                    pure.model,
                    pure.constraints,
                    current_slider_index_from_snapshot(request, snapshot),
                    pure.required_category_groups,
                    performance,
                )
        projected = project_production_model(
            snapshot,
            specification.root_item_id,
            specification.constraints,
            baseline=baseline,
            joint_preset=joint,
            locked_paths=locked_paths,
            locked_subtree_paths=locked_subtrees,
            flea_resale_item_limit=flea_limit,
            allow_joint_preset=True,
        )
        # The budget axis requires complete procurement evidence. The independent
        # performance axis never uses this priced projection.
        if not projected.model.procurement_complete:
            raise data_error(
                "loadout_sensitivity_incomplete_prices",
                "当前模式的报价或来源不完整，无法验证比较结果。请更新市场数据，或先使用普通配装。",
                missingPriceCount=sum(
                    code.startswith("procurement_price_incomplete:") for code in projected.model.incomplete_reasons
                ),
            )
        return SensitivityProjection(
            projected.model,
            projected.constraints,
            current_slider_index_from_snapshot(request, snapshot),
            projected.required_category_groups,
            performance,
        )


class ProductionSensitivitySolverAdapter:
    """Solve one point with the projected required categories."""

    def __init__(self, solver: ProductionSolverAdapter) -> None:
        self._solver = solver
        self._delegate = ProductionApplicationSolverAdapter(solver)

    def solve(
        self,
        model: OperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        if not isinstance(model, ProductionOperationModel):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_production_model_required")
        groups = _required_category_groups(model.payload.to_dict().get("requiredCategoryGroups"))
        if any(not group for group in groups):
            complete = model.production_model.candidate_complete and model.production_model.procurement_complete
            return SolverOutcome(
                SolverStatus.INFEASIBLE if complete else SolverStatus.UNKNOWN,
                None,
                None,
                complete,
                model.production_model.candidate_complete,
                model.production_model.procurement_complete,
                incomplete_reasons=() if complete else ("projection_incomplete",),
            )
        if not groups:
            return self._delegate.solve(
                model,
                deadline=deadline,
                stop_token=stop_token,
                progress_sink=progress_sink,
            )
        return _solve_required_categories(
            self._solver,
            model,
            groups,
            ExecutionControl(deadline, stop_token, progress_sink),
        )


class ProductionSensitivityPointAdapter:
    """Canonicalize and independently revalidate every published sweep point."""

    def __init__(self, presets: LoadoutPresetRepository, incremental: IncrementalPresetAdapter) -> None:
        self._presets = presets
        self._incremental = incremental

    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        outcome: SolverOutcome,
    ) -> CanonicalResult:
        if not isinstance(request, SensitivityRequest) or outcome.payload is None:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_point_payload_missing")
        specification, baseline = _materialization_specification(self._presets, request, snapshot)
        try:
            solution = outcome.payload.to_dict()
            materialized = materialize_solver_solution(
                specification,
                snapshot,
                solution,
                baseline=baseline,
                source=ResultSource.OPTIMIZE.value,
            )
        except (KeyError, TypeError, ValueError) as error:
            raise LoadoutPortError(
                PortErrorCategory.INTERNAL,
                "loadout_sensitivity_point_projection_invalid",
            ) from error
        return CanonicalResult(
            "loadout_sensitivity_point",
            FrozenJsonObject.from_mapping(
                {
                    "contract": "loadout.sensitivity-point.v1",
                    "solution": solution,
                    "proof": proof_payload(
                        outcome.status.value,
                        _best_bound(outcome.best_bound),
                        outcome.all_stages_optimal,
                        outcome.candidate_complete,
                        outcome.procurement_complete,
                    ),
                    "tree": materialized.summary,
                    "storage": materialized.storage,
                }
            ),
            incomplete_reasons=outcome.incomplete_reasons,
            diagnostics=outcome.diagnostics,
        )

    def revalidate(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        result: CanonicalResult,
    ) -> RevalidationOutcome:
        if not isinstance(request, SensitivityRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_request_required")
        specification, baseline = _materialization_specification(self._presets, request, snapshot)
        domain = result.payload.to_dict()
        try:
            solution = _mapping(domain.get("solution"), "solution")
            materialized = materialize_solver_solution(
                specification,
                snapshot,
                solution,
                baseline=baseline,
                source=ResultSource.OPTIMIZE.value,
            )
            incremental_paths = (
                materialized.retained_tree_paths if isinstance(request.specification, PresetSpec) else ()
            )
            diagnostics = _fixed_diagnostics(
                snapshot,
                materialized,
                budget_max_rub=request.specification.constraints.budget_max_rub,
                incremental_baseline_paths=incremental_paths,
                expected_domain=domain,
                baseline=baseline if isinstance(request.specification, PresetSpec) else None,
                solution=solution,
                constraints=request.specification.constraints,
            )
        except (AppError, KeyError, TypeError, ValueError):
            diagnostics = (ApplicationDiagnostic("loadout_sensitivity_point_revalidation_invalid"),)
        return RevalidationOutcome(not diagnostics, snapshot.context_identity, diagnostics)


class ProductionSensitivityReferenceAdapter(SensitivityReferencePort):
    """Solve the policy-specific cheapest or official-baseline reference."""

    def __init__(
        self,
        presets: LoadoutPresetRepository,
        incremental: IncrementalPresetAdapter,
        solver: ProductionSolverAdapter,
    ) -> None:
        self._presets = presets
        self._incremental = incremental
        self._solver = ProductionSensitivitySolverAdapter(solver)

    def solve_reference(
        self,
        model: SensitivityOperationModel,
        role: SensitivityReferenceRole,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        request = model.request
        production = model.projection.production_model
        weight = request.specification.recoil_weight_milli
        constraints = replace(model.projection.constraints, budget_max_rub=None)
        if role is SensitivityReferenceRole.CHEAPEST_FEASIBLE:
            constraints = replace(constraints, minimize_cost=True)
        else:
            baseline_ids = tuple(row.instance_id for row in production.baseline_instances)
            constraints = replace(
                constraints,
                locked_paths=tuple(row.path for row in production.baseline_instances),
                locked_subtree_paths=(),
            )
            if not baseline_ids:
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_official_baseline_missing")
        operation = ProductionOperationModel(
            LoadoutCommand.SENSITIVITY,
            model.context_identity,
            FrozenJsonObject.from_mapping(
                {
                    "referenceRole": role.value,
                    "requiredCategoryGroups": [list(row) for row in model.projection.required_category_groups],
                }
            ),
            production,
            ProductionSolveKind.SENSITIVITY_POINT,
            weight,
            constraints,
            _sensitivity_point(weight, None),
        )
        return self._solver.solve(
            operation,
            deadline=deadline,
            stop_token=stop_token,
            progress_sink=progress_sink,
        )


def _solve_required_categories(
    solver: ProductionSolverAdapter,
    model: ProductionOperationModel,
    groups: tuple[tuple[str, ...], ...],
    execution: ExecutionControl,
) -> SolverOutcome:
    invocation = replace(model, constraints=replace(model.constraints, required_item_groups=groups))
    return ProductionApplicationSolverAdapter(solver).solve(
        invocation,
        deadline=execution.deadline,
        stop_token=execution.stop_token,
        progress_sink=execution.progress_sink,
    )


def _preset_domain(
    request: PresetRequest,
    snapshot: FrozenLoadoutSnapshot,
    baseline: ProductionBaseline,
    materialized: MaterializedLoadout,
    solution: Mapping[str, object],
    allocations: tuple[PresetRecoveryAllocation, ...],
    outcome: SolverOutcome,
) -> dict[str, object]:
    removed_ids = _strings(solution.get("removedBaselineInstanceIds"), "removedBaselineInstanceIds")
    return {
        "contract": "loadout.preset.v1",
        "baseline": {
            "type": "default_preset",
            "presetId": baseline.hydrated.preset_id,
            "identity": baseline.baseline_identity,
            "instancePaths": sorted(baseline.path_by_instance_id.values()),
        },
        "presetAcquisition": {
            "status": "available" if baseline.direct_proof_complete else "unavailable",
            "directRouteId": baseline.direct_route_id,
            "directPurchaseRUB": baseline.direct_purchase_rub,
            "includedInIncrementalCost": False,
        },
        "solution": dict(solution),
        "proof": proof_payload(
            outcome.status.value,
            _best_bound(outcome.best_bound),
            outcome.all_stages_optimal,
            outcome.candidate_complete,
            outcome.procurement_complete,
        ),
        "tree": materialized.summary,
        "storage": None if materialized.unpriced_routes else materialized.storage,
        "changes": {
            "keptPaths": list(materialized.retained_baseline_paths),
            "removedInstanceIds": list(removed_ids),
            "addedPaths": sorted(row.path for row in materialized.references),
        },
        "shoppingList": {
            "batchIds": sorted({row.procurement_batch_id for row in materialized.references}),
            "nodePaths": [row.path for row in materialized.references],
        },
        "removedPartRecovery": [
            {
                "instanceId": row.instance_id,
                "path": row.path,
                "source": row.source,
                "recoveryRUB": row.recovery_rub,
                "advantageRUB": row.advantage_rub,
                "reason": row.reason,
            }
            for row in allocations
        ],
        "incrementalCosts": {
            "purchaseRUB": solution.get("purchaseCostRUB"),
            "knownPurchaseRUB": solution.get("knownPurchaseCostRUB"),
            "removedRecoveryNetRUB": solution.get("removedRecoveryNetRUB"),
            "netUpgradeRUB": solution.get("netCostRUB"),
            "knownNetUpgradeRUB": solution.get("knownNetCostRUB"),
        },
        "contextIdentity": snapshot.context_identity,
        "requestIdentity": _digest(request.to_dict()),
    }


def _optional_default_baseline(
    presets: LoadoutPresetRepository,
    specification: OptimizeSpec,
    snapshot: FrozenLoadoutSnapshot,
) -> ProductionBaseline | None:
    try:
        loaded = presets.load_default(snapshot.context, specification.root_item_id)
    except AppError as error:
        if error.code == "default_preset_missing":
            return None
        raise
    preset = PresetSpec(
        specification.root_item_id,
        loaded.preset.preset_id,
        specification.constraints,
        specification.recoil_weight_milli,
        recovery=RecoveryPolicy(),
        objective_version=specification.objective_version,
    )
    return build_production_baseline(presets, preset, snapshot)


def _materialization_specification(
    presets: LoadoutPresetRepository,
    request: SensitivityRequest,
    snapshot: FrozenLoadoutSnapshot,
) -> tuple[PresetSpec, ProductionBaseline | None]:
    specification = request.specification
    if isinstance(specification, PresetSpec):
        return specification, build_production_baseline(presets, specification, snapshot)
    baseline = _optional_default_baseline(presets, specification, snapshot)
    return (
        PresetSpec(
            specification.root_item_id,
            "no-default-preset" if baseline is None else baseline.hydrated.preset_id,
            specification.constraints,
            specification.recoil_weight_milli,
            recovery=RecoveryPolicy(),
            objective_version=specification.objective_version,
        ),
        baseline,
    )


def _fixed_diagnostics(
    snapshot: FrozenLoadoutSnapshot,
    materialized: MaterializedLoadout,
    *,
    budget_max_rub: int | None,
    incremental_baseline_paths: tuple[str, ...] = (),
    expected_domain: Mapping[str, object] | None = None,
    baseline: ProductionBaseline | None = None,
    solution: Mapping[str, object] | None = None,
    constraints: LoadoutConstraints | None = None,
) -> tuple[ApplicationDiagnostic, ...]:
    incremental = baseline is not None and solution is not None
    facts = None
    if baseline is not None and solution is not None:
        roots = tuple(row.path for row in materialized.tree.instances if row.parent_path is None)
        facts = IncrementalBudgetFacts(
            baseline.baseline_identity,
            baseline.quote_set_identity,
            tuple(sorted({*roots, *incremental_baseline_paths})),
            _strings(solution.get("removedBaselineInstanceIds"), "removedBaselineInstanceIds"),
            _int(solution.get("removedRecoveryNetRUB"), "removedRecoveryNetRUB"),
            True,
        )
    bounds = () if constraints is None else attribute_bounds(constraints)
    checked = revalidate_fixed_loadout(
        LoadoutRevalidationRequest(
            materialized.tree,
            snapshot.catalog.projection,
            snapshot.economy,
            snapshot.context,
            snapshot.context,
            BudgetBasis.INCREMENTAL if incremental else BudgetBasis.FULL,
            materialized.batches,
            materialized.references,
            materialized.proofs,
            budget_max_rub,
            bounds,
            facts,
            include_root=includes_root_procurement(materialized.node_records),
            unpriced_routes=materialized.unpriced_routes if constraints and constraints.allow_unpriced else (),
        )
    )
    diagnostics = list(application_diagnostics(checked.diagnostics))
    if constraints is not None:
        selected = {row.item_id for row in materialized.tree.instances}
        item_map = {row.item_id: row for row in snapshot.catalog.projection.items}
        categories = {category for item_id in selected for category in item_map[item_id].filter_category_ids}
        if not constraints.allow_sights and selected.intersection(sight_items(snapshot.catalog.projection)):
            diagnostics.append(ApplicationDiagnostic("excluded_sight_selected"))
        if not set(constraints.required_item_ids) <= selected:
            diagnostics.append(ApplicationDiagnostic("required_item_missing"))
        if set(constraints.excluded_item_ids) & selected:
            diagnostics.append(ApplicationDiagnostic("excluded_item_selected"))
        if not set(constraints.required_category_ids) <= categories:
            diagnostics.append(ApplicationDiagnostic("required_category_missing"))
        if set(constraints.excluded_category_ids) & categories:
            diagnostics.append(ApplicationDiagnostic("excluded_category_selected"))
    if expected_domain is not None and (
        expected_domain.get("tree") != materialized.summary
        or expected_domain.get("storage") != (None if materialized.unpriced_routes else materialized.storage)
    ):
        diagnostics.append(ApplicationDiagnostic("loadout_projection_mismatch"))
    return tuple(sorted(set(diagnostics), key=lambda row: (row.code, repr(row.parameters.items))))


def _fixed_evidence(
    snapshot: FrozenLoadoutSnapshot,
    persistence: LoadoutPersistenceRequest,
    materialized: MaterializedLoadout,
) -> FixedTreeRevalidationEvidence:
    expected = persistence.domain
    diagnostics = list(
        _fixed_diagnostics(
            snapshot,
            materialized,
            budget_max_rub=persistence.budget_max_rub,
            constraints=_stored_constraints(expected.get("constraints")),
        )
    )
    if expected.get("tree") != materialized.summary or expected.get("storage") != materialized.storage:
        diagnostics.append(ApplicationDiagnostic("loadout_projection_mismatch"))
    if persistence.nodes != materialized.node_records or persistence.batches != materialized.batch_records:
        diagnostics.append(ApplicationDiagnostic("loadout_persistence_projection_mismatch"))
    ordered = tuple(sorted(set(diagnostics), key=lambda row: (row.code, repr(row.parameters.items))))
    violations = tuple(sorted({row.code for row in ordered}))
    target_valid = not violations
    return FixedTreeRevalidationEvidence(
        snapshot.context_identity,
        canonical_loadout_structure_id(materialized.node_records),
        True,
        target_valid,
        _int(materialized.storage["actualCostRUB"], "actualCostRUB"),
        persistence.budget_max_rub,
        violations,
        ordered,
    )


def _source_constraints(source: FrozenLoadoutOpen | ManualTreeDocument) -> LoadoutConstraints | None:
    if not isinstance(source, FrozenLoadoutOpen):
        return None
    result = source.result
    if result.command in (LoadoutCommand.OPTIMIZE, LoadoutCommand.PRESET):
        operation = result.request.get("operation")
        return _stored_constraints(operation.get("constraints")) if isinstance(operation, Mapping) else None
    return _stored_constraints(result.domain.get("constraints"))


def _stored_constraints(value: object) -> LoadoutConstraints | None:
    if value is None:
        return None
    try:
        raw = _mapping(value, "constraints")

        def item_ids(field: str) -> tuple[str, ...]:
            values = raw[field]
            return _strings(list(values) if isinstance(values, tuple) else values, field)

        bounds = raw["attributeConstraints"]
        if not isinstance(bounds, (tuple, list)):
            raise ValueError("attributeConstraints must be a sequence")
        attributes = []
        for entry in bounds:
            row = _mapping(entry, "attribute constraint")
            name = row["name"]
            if not isinstance(name, str):
                raise ValueError("attribute constraint name must be a string")
            attributes.append(
                AttributeConstraint(
                    name, _optional_signed_int(row["minimumMilli"]), _optional_signed_int(row["maximumMilli"])
                )
            )
        allow_unpriced = raw["allowUnpriced"]
        if not isinstance(allow_unpriced, bool):
            raise ValueError("allowUnpriced must be a boolean")
        allow_sights = raw["allowSights"]
        if not isinstance(allow_sights, bool):
            raise ValueError("allowSights must be a boolean")
        return LoadoutConstraints(
            budget_max_rub=_optional_int(raw["budgetMaxRUB"]),
            required_item_ids=item_ids("requiredItemIds"),
            excluded_item_ids=item_ids("excludedItemIds"),
            required_category_ids=item_ids("requiredCategoryIds"),
            excluded_category_ids=item_ids("excludedCategoryIds"),
            attribute_constraints=tuple(attributes),
            allow_unpriced=allow_unpriced,
            allow_sights=allow_sights,
        )
    except (KeyError, ValueError) as error:
        raise data_error("loadout_stored_constraints_invalid", "已保存配装的约束无法验证。") from error


def _source_tree(
    snapshot: FrozenLoadoutSnapshot,
    source: FrozenLoadoutOpen | ManualTreeDocument,
) -> InstallationTree:
    if isinstance(source, FrozenLoadoutOpen):
        return build_tree_from_records(snapshot, _root_item_id(source.result.nodes), source.result.nodes)
    item_map = {row.item_id: row for row in snapshot.catalog.projection.items}
    roots = tuple(row for row in source.nodes if row.parent_path is None)
    root = roots[0]
    edges = tuple(
        InstallationEdge(
            row.parent_path,
            row.path,
            row.slot_id,
            row.item_id,
            row.occurrence,
            item_map[row.item_id].attributes,
        )
        for row in source.nodes
        if row.parent_path is not None and row.slot_id is not None
    )
    return build_installation_tree(
        source.root_item_id,
        edges,
        root_ref=root.path,
        root_attributes=item_map[source.root_item_id].attributes,
    )


def _tree_with_catalog_attributes(snapshot: FrozenLoadoutSnapshot, tree: InstallationTree) -> InstallationTree:
    item_map = {row.item_id: row for row in snapshot.catalog.projection.items}
    root = next(row for row in tree.instances if row.parent_path is None)
    edges = tuple(
        InstallationEdge(
            row.parent_path,
            row.child_path,
            row.slot_id,
            row.child_item_id,
            row.occurrence,
            item_map[row.child_item_id].attributes,
        )
        for row in tree.edges
    )
    return build_installation_tree(
        tree.root_item_id,
        edges,
        root_ref=root.path,
        root_attributes=item_map[tree.root_item_id].attributes,
    )


def _delivery(
    command: LoadoutCommand,
    request: Mapping[str, object],
    snapshot: FrozenLoadoutSnapshot,
    domain: Mapping[str, object],
    elapsed_ms: int,
) -> DeliveryCandidate:
    return DeliveryCandidate(
        command,
        SolverStatus.OPTIMAL,
        FrozenJsonObject.from_mapping(request),
        FrozenJsonObject.from_mapping(snapshot.context.as_dict()),
        snapshot.context_identity,
        FrozenJsonObject.from_mapping(domain),
        False,
        (),
        elapsed_ms,
        (),
        (),
    )


def _persistence_request(
    delivery: DeliveryCandidate,
    snapshot: FrozenLoadoutSnapshot,
    materialized: MaterializedLoadout,
    source: ResultSource,
    request: Mapping[str, object],
    budget: int | None,
    *,
    parent_id: str | None = None,
    allow_violation_save: bool = False,
) -> LoadoutPersistenceRequest:
    return LoadoutPersistenceRequest(
        delivery.command,
        delivery.status,
        snapshot.context,
        request,
        str(materialized.storage["solutionId"]),
        canonical_loadout_structure_id(materialized.node_records),
        delivery.domain.to_dict(),
        materialized.batch_records,
        materialized.node_records,
        source,
        budget,
        _int(materialized.storage["actualCostRUB"], "actualCostRUB"),
        True,
        allow_violation_save,
        delivery.elapsed_ms,
        parent_result_id=parent_id,
    )


def _root_item_id(nodes: tuple[LoadoutNodeRecord, ...]) -> str:
    roots = tuple(row for row in nodes if row.parent_instance_id is None)
    if len(roots) != 1:
        raise ValueError("loadout nodes require one root")
    return str(roots[0].item_id)


def _best_bound(value: int | float | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("production best bound must be an integer")
    return value


def _sensitivity_point(weight: int, budget: int | None) -> SensitivitySolvePoint:
    return SensitivitySolvePoint(weight, budget, True)


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{field} must be an object")
    return value


def _required_category_groups(value: object) -> tuple[tuple[str, ...], ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_required_category_projection_invalid")
    groups: list[tuple[str, ...]] = []
    for raw in value:
        if not isinstance(raw, list) or not all(isinstance(row, str) for row in raw):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_required_category_projection_invalid")
        group = tuple(sorted(raw))
        if len(set(group)) != len(group):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_required_category_projection_invalid")
        groups.append(group)
    canonical = tuple(sorted(groups))
    if len(set(canonical)) != len(canonical):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_required_category_projection_invalid")
    return canonical


def _strings(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(row, str) for row in value):
        raise ValueError(f"{field} must be a string list")
    return tuple(value)


def _int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    checked = _int(value, "integer")
    if checked < 0:
        raise ValueError("integer must be nonnegative")
    return checked


def _optional_signed_int(value: object) -> int | None:
    return None if value is None else _int(value, "integer")


def _digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


__all__ = [
    "IncrementalPresetAdapter",
    "ProductionRepriceAdapter",
    "ProductionSensitivityPointAdapter",
    "ProductionSensitivityProjector",
    "ProductionSensitivityReferenceAdapter",
    "ProductionSensitivitySolverAdapter",
    "ProductionSubstituteAdapter",
    "UnroutedCanonicalizer",
    "UnroutedModelBuilder",
    "UnroutedRevalidator",
    "UnroutedSolver",
    "UnroutedValidator",
]
