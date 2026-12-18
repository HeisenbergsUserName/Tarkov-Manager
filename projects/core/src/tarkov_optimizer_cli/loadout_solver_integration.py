"""Bind the reviewed application solver port to the production solver adapter."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from tarkov_optimizer_cli.loadout_execution import (
    ExecutionPhase,
    MonotonicDeadline,
    ProgressSink,
    ProgressSnapshot,
    StopToken,
)
from tarkov_optimizer_cli.loadout_model import LoadoutModelMode, ProductionLoadoutModel
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    FrozenJsonObject,
    LoadoutPortError,
    OperationModel,
    PortErrorCategory,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_requests import LoadoutCommand
from tarkov_optimizer_cli.loadout_solver_port import (
    ProductionLoadoutSolution,
    ProductionSolveConstraints,
    ProductionSolveResult,
    ProductionSolverPort,
    ProductionSolveStatus,
    SensitivitySolvePoint,
    SolverProgress,
)


class ProductionSolveKind(StrEnum):
    FULL = "full"
    INCREMENTAL = "incremental"
    SENSITIVITY_POINT = "sensitivity_point"


@dataclass(frozen=True, slots=True)
class ProductionOperationModel(OperationModel):
    """Application model carrying one immutable production-solver invocation."""

    production_model: ProductionLoadoutModel
    solve_kind: ProductionSolveKind
    recoil_weight_milli: int
    constraints: ProductionSolveConstraints
    sensitivity_point: SensitivitySolvePoint | None = None

    def __post_init__(self) -> None:
        super(ProductionOperationModel, self).__post_init__()
        if not isinstance(self.production_model, ProductionLoadoutModel):
            raise ValueError("production_model has the wrong type")
        if not isinstance(self.solve_kind, ProductionSolveKind):
            raise ValueError("solve_kind has the wrong type")
        if isinstance(self.recoil_weight_milli, bool) or not isinstance(self.recoil_weight_milli, int):
            raise ValueError("recoil_weight_milli must be an integer")
        if not isinstance(self.constraints, ProductionSolveConstraints):
            raise ValueError("constraints have the wrong type")
        if self.solve_kind is ProductionSolveKind.FULL:
            if self.command is not LoadoutCommand.OPTIMIZE or self.production_model.mode is not LoadoutModelMode.FULL:
                raise ValueError("full invocation must bind optimize to a full model")
            if self.sensitivity_point is not None:
                raise ValueError("full invocation cannot carry a sensitivity point")
        elif self.solve_kind is ProductionSolveKind.INCREMENTAL:
            if (
                self.command is not LoadoutCommand.PRESET
                or self.production_model.mode is not LoadoutModelMode.INCREMENTAL
            ):
                raise ValueError("incremental invocation must bind preset to an incremental model")
            if self.sensitivity_point is not None:
                raise ValueError("incremental invocation cannot carry a sensitivity point")
        else:
            if self.command is not LoadoutCommand.SENSITIVITY:
                raise ValueError("sensitivity invocation must bind the sensitivity command")
            if not isinstance(self.sensitivity_point, SensitivitySolvePoint):
                raise ValueError("sensitivity invocation requires a point")


class ProductionApplicationSolverAdapter:
    """Concrete T12-to-T11 adapter; it does not reinterpret solver proof state."""

    def __init__(self, solver: ProductionSolverPort) -> None:
        self._solver = solver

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
        if not isinstance(deadline, MonotonicDeadline) or not isinstance(stop_token, StopToken):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_execution_control_invalid")
        if not hasattr(progress_sink, "emit"):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_progress_sink_invalid")

        def progress(event: SolverProgress) -> None:
            progress_sink.emit(
                ProgressSnapshot(
                    ExecutionPhase.SOLVE,
                    0,
                    0,
                    f"solver.{event.phase.value}",
                )
            )

        if model.solve_kind is ProductionSolveKind.FULL:
            result = self._solver.solve_full(
                model.production_model,
                recoil_weight_milli=model.recoil_weight_milli,
                constraints=model.constraints,
                deadline=deadline,
                stop_token=stop_token,
                progress=progress,
            )
        elif model.solve_kind is ProductionSolveKind.INCREMENTAL:
            result = self._solver.solve_incremental(
                model.production_model,
                recoil_weight_milli=model.recoil_weight_milli,
                constraints=model.constraints,
                deadline=deadline,
                stop_token=stop_token,
                progress=progress,
            )
        else:
            point = model.sensitivity_point
            if point is None:  # pragma: no cover - guarded by the frozen invocation contract
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_point_missing")
            result = self._solver.solve_sensitivity_point(
                model.production_model,
                point,
                constraints=model.constraints,
                deadline=deadline,
                stop_token=stop_token,
                progress=progress,
            )
        return _application_outcome(result)


def _application_outcome(result: ProductionSolveResult) -> SolverOutcome:
    if not isinstance(result, ProductionSolveResult):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_production_outcome_invalid")
    status = SolverStatus(result.status.value)
    payload = None if result.solution is None else FrozenJsonObject.from_mapping(_solution_payload(result.solution))
    incomplete: list[str] = []
    if result.status is ProductionSolveStatus.FEASIBLE:
        incomplete.append("solver_not_proven")
    if not result.candidate_complete:
        incomplete.append("candidate_set_incomplete")
    if not result.procurement_complete:
        incomplete.append("procurement_set_incomplete")
    diagnostics = tuple(ApplicationDiagnostic(code) for code in result.diagnostics)
    return SolverOutcome(
        status=status,
        payload=payload,
        best_bound=result.best_bound_micro,
        all_stages_optimal=result.all_stages_optimal,
        candidate_complete=result.candidate_complete,
        procurement_complete=result.procurement_complete,
        partial=False,
        incomplete_reasons=tuple(incomplete),
        diagnostics=diagnostics,
    )


def _solution_payload(solution: ProductionLoadoutSolution) -> dict[str, object]:
    return {
        "solutionId": solution.solution_id,
        "selections": [
            {
                "path": row.path,
                "itemId": row.item_id,
                "candidateId": row.candidate_id,
                "reuseInstanceId": row.reuse_instance_id,
                "procurementChoiceId": row.procurement_choice_id,
                "procurementBatchId": row.procurement_batch_id,
                "suppliedInstanceId": row.supplied_instance_id,
            }
            for row in solution.selections
        ],
        "selectedItemIds": list(solution.selected_item_ids),
        "procurementBatches": [
            {
                "batchId": row.batch_id,
                "sourceKind": row.source_kind.value,
                "sourceId": row.source_id,
                "costRUB": row.cost_rub,
                "capacityUsage": [
                    {"capacityId": capacity_id, "units": units} for capacity_id, units in row.capacity_usage
                ],
                "complete": row.complete,
                "missingPriceReason": row.missing_price_reason,
            }
            for row in solution.procurement_batches
        ],
        "retainedBaselineInstanceIds": list(solution.retained_baseline_instance_ids),
        "removedBaselineInstanceIds": list(solution.removed_baseline_instance_ids),
        "purchaseCostRUB": solution.purchase_cost_rub,
        "knownPurchaseCostRUB": solution.known_purchase_cost_rub,
        "unpricedBatchCount": solution.unpriced_batch_count,
        "removedRecoveryNetRUB": solution.removed_recovery_net_rub,
        "netCostRUB": solution.net_cost_rub,
        "knownNetCostRUB": solution.known_net_cost_rub,
        "ergonomicsMilli": solution.ergonomics_milli,
        "recoilPercentageMilli": solution.recoil_percentage_milli,
        "scoreMicro": solution.score_micro,
        "scoreScale": solution.score_scale,
        "warnings": list(solution.warnings),
    }


__all__ = [
    "ProductionApplicationSolverAdapter",
    "ProductionOperationModel",
    "ProductionSolveKind",
]
