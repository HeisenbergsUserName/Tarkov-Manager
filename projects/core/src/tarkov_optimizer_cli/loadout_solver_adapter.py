"""Production loadout port, integer optimization and frozen solution assembly."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, replace

from tarkov_optimizer_cli.loadout_execution import CancellationReason, MonotonicDeadline, StopToken
from tarkov_optimizer_cli.loadout_model import (
    MAX_INT64,
    BaselineModelInstance,
    LoadoutModelMode,
    ProcurementChoice,
    ProductionLoadoutModel,
    ProductionModelCandidate,
)
from tarkov_optimizer_cli.loadout_solver_port import (
    ProductionLoadoutSolution,
    ProductionSolveConstraints,
    ProductionSolveResult,
    ProductionSolveStatus,
    ProgressSink,
    SensitivitySolvePoint,
    SolvedProcurementBatch,
    SolvedSelection,
    SolverProgress,
    SolverProgressPhase,
)


@dataclass(frozen=True, slots=True)
class _ProcurementEvaluation:
    choices_by_candidate_id: tuple[tuple[str, ProcurementChoice], ...]
    batches: tuple[SolvedProcurementBatch, ...]
    known_purchase_rub: int
    unpriced_batch_count: int
    complete_purchase_rub: int | None


class ProductionSolverAdapter:
    """CP-SAT is authoritative. SCIP only proposes integer assignments."""

    def solve_full(
        self,
        model: ProductionLoadoutModel,
        *,
        recoil_weight_milli: int,
        constraints: ProductionSolveConstraints,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress: ProgressSink | None = None,
    ) -> ProductionSolveResult:
        if model.mode is not LoadoutModelMode.FULL:
            raise ValueError("solve_full requires a full model")
        if constraints.allow_joint_preset:
            raise ValueError("ordinary full optimization cannot use sensitivity-only preset sources")
        return self._solve(model, recoil_weight_milli, constraints, deadline, stop_token, progress)

    def solve_incremental(
        self,
        model: ProductionLoadoutModel,
        *,
        recoil_weight_milli: int,
        constraints: ProductionSolveConstraints,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress: ProgressSink | None = None,
    ) -> ProductionSolveResult:
        if model.mode is not LoadoutModelMode.INCREMENTAL:
            raise ValueError("solve_incremental requires an incremental model")
        if constraints.allow_joint_preset:
            raise ValueError("ordinary incremental optimization cannot use sensitivity-only preset sources")
        return self._solve(model, recoil_weight_milli, constraints, deadline, stop_token, progress)

    def solve_sensitivity_point(
        self,
        model: ProductionLoadoutModel,
        point: SensitivitySolvePoint,
        *,
        constraints: ProductionSolveConstraints,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress: ProgressSink | None = None,
    ) -> ProductionSolveResult:
        point_constraints = replace(
            constraints,
            budget_max_rub=point.budget_max_rub,
            allow_joint_preset=point.allow_joint_preset,
        )
        return self._solve(model, point.recoil_weight_milli, point_constraints, deadline, stop_token, progress)

    def _solve(
        self,
        model: ProductionLoadoutModel,
        recoil_weight_milli: int,
        constraints: ProductionSolveConstraints,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress: ProgressSink | None,
    ) -> ProductionSolveResult:
        if not isinstance(model, ProductionLoadoutModel):
            raise ValueError("model has the wrong type")
        _integer(recoil_weight_milli, "recoil_weight_milli", 0, MAX_INT64)
        if not isinstance(constraints, ProductionSolveConstraints):
            raise ValueError("constraints have the wrong type")
        if not isinstance(deadline, MonotonicDeadline) or not isinstance(stop_token, StopToken):
            raise ValueError("deadline and stop_token must use the execution-control types")

        started = time.monotonic()

        _emit(progress, SolverProgressPhase.MODEL, 0, None, started)
        locks = _locked_instances(model.baseline_instances, constraints)
        diagnostics = set(model.incomplete_reasons)
        diagnostics.update(f"purchase_blocked_by_rules:{item_id}" for item_id in model.blocked_purchase_items)
        solution = None
        gaps_ruled_out = False
        proven = infeasible = score_proven = False
        explored = 0
        if not stop_token.is_stop_requested() and not deadline.is_expired():
            # Keep other CLI commands, including --help, free of native solver startup.
            from tarkov_optimizer_cli.loadout_cp_model import CatalogProgram
            from tarkov_optimizer_cli.loadout_cp_search import optimize, price_gap_check

            program = CatalogProgram(model, constraints, recoil_weight_milli, locks)
            if len(program.edges) >= 256:
                _emit(progress, SolverProgressPhase.SEARCH, 0, None, started)
            result = optimize(
                program,
                deadline,
                stop_token,
                diagnostics,
                lambda phase: _emit(progress, phase, 0, None, started),
            )
            explored = result.branches
            proven, infeasible, score_proven = result.optimal, result.infeasible, result.score_proven
            if result.values is not None and not stop_token.is_stop_requested():
                chosen, choices = program.decode(result.values)
                solution = _assemble(model, chosen, choices, recoil_weight_milli, constraints)
                if (
                    proven
                    and score_proven
                    and model.only_price_gaps
                    and solution.unpriced_batch_count == 0
                    and solution.net_cost_rub is not None
                    and not constraints.allow_joint_preset
                    and not constraints.minimize_cost
                ):
                    _emit(progress, SolverProgressPhase.PRICE_CHECK, explored, solution.score_micro, started)
                    check = price_gap_check(program, recoil_weight_milli, locks, solution, deadline, stop_token)
                    diagnostics.add(check)
                    gaps_ruled_out = check == "price_gaps_proven_irrelevant"
        else:
            diagnostics.add("deadline_exceeded" if not stop_token.is_stop_requested() else "cancelled")
        procurement_complete = (model.procurement_complete or gaps_ruled_out) and (
            solution is None or not solution.unpriced_batch_count
        )
        complete = model.candidate_complete and procurement_complete
        cancelled = stop_token.status().reason
        if cancelled is not None and cancelled != CancellationReason.DEADLINE_EXCEEDED:
            solution = None
            status = ProductionSolveStatus.CANCELLED
            diagnostics.add(f"cancelled:{cancelled.value}")
        elif solution is None:
            status = ProductionSolveStatus.INFEASIBLE if infeasible and complete else ProductionSolveStatus.UNKNOWN
        elif proven and complete:
            status = ProductionSolveStatus.OPTIMAL
        else:
            status = ProductionSolveStatus.FEASIBLE
            if not complete:
                diagnostics.add("proof_inputs_incomplete")
        score = solution.score_micro if solution else None
        _emit(progress, SolverProgressPhase.PROOF, explored, score, started)
        return ProductionSolveResult(
            status,
            solution,
            score if score_proven and (complete or "price_gaps_may_reduce_cost" in diagnostics) else None,
            status is ProductionSolveStatus.OPTIMAL,
            model.candidate_complete,
            procurement_complete,
            tuple(sorted(diagnostics)),
            explored,
            max(0, int((time.monotonic() - started) * 1000)),
        )


def _assemble(
    model: ProductionLoadoutModel,
    chosen: list[ProductionModelCandidate],
    choices: dict[str, ProcurementChoice],
    recoil_weight_milli: int,
    constraints: ProductionSolveConstraints,
) -> ProductionLoadoutSolution:
    baseline = {row.instance_id: row for row in model.baseline_instances}
    selected_items = {row.item_id for row in chosen}
    retained = tuple(sorted(row.reuse_instance_id for row in chosen if row.reuse_instance_id is not None))
    unique = {choice.batch_id: choice for choice in choices.values()}
    batches = tuple(
        SolvedProcurementBatch(
            b.batch_id,
            b.source_kind,
            b.source_id,
            b.batch_cost_rub,
            tuple((u.capacity_id, u.units) for u in b.capacity_usage),
            b.complete,
            b.missing_price_reason,
        )
        for b in sorted(unique.values(), key=lambda b: b.batch_id)
    )
    known = sum(row.cost_rub or 0 for row in batches)
    missing = sum(not row.complete for row in batches)
    procurement = _ProcurementEvaluation(tuple(choices.items()), batches, known, missing, None if missing else known)
    ergonomics = model.root_ergonomics_milli
    recoil = model.root_recoil_percentage_milli
    for candidate in chosen:
        ergonomics = _add(ergonomics, candidate.ergonomics_milli, "attribute_overflow")
        recoil = _add(recoil, candidate.recoil_percentage_milli, "attribute_overflow")
    recovery, recovery_warnings, removed = _removed_recovery(baseline, retained, constraints.flea_resale_item_limit)
    known_net = procurement.known_purchase_rub - recovery
    complete_net = None if procurement.complete_purchase_rub is None else procurement.complete_purchase_rub - recovery
    if constraints.budget_max_rub is not None and known_net > constraints.budget_max_rub:
        raise ValueError("invalid decoded budget")
    score = _score_micro(ergonomics, recoil, recoil_weight_milli)
    choice_by_candidate = dict(procurement.choices_by_candidate_id)
    selections = tuple(
        SolvedSelection(
            path=value.path,
            item_id=value.item_id,
            candidate_id=value.candidate_id,
            reuse_instance_id=value.reuse_instance_id,
            procurement_choice_id=(
                choice.choice_id if (choice := choice_by_candidate.get(value.candidate_id)) else None
            ),
            procurement_batch_id=choice.batch_id if choice else None,
            supplied_instance_id=choice.supplied_instance_id if choice else None,
        )
        for value in sorted(chosen, key=lambda row: row.path)
    )
    solution_id = _solution_id(model.root_item_id, selections)
    warnings = tuple(
        sorted(
            (*recovery_warnings, *(f"unpriced_batch:{row.batch_id}" for row in procurement.batches if not row.complete))
        )
    )
    solution = ProductionLoadoutSolution(
        solution_id=solution_id,
        selections=selections,
        selected_item_ids=tuple(sorted(selected_items)),
        procurement_batches=procurement.batches,
        retained_baseline_instance_ids=retained,
        removed_baseline_instance_ids=removed,
        purchase_cost_rub=procurement.complete_purchase_rub,
        known_purchase_cost_rub=procurement.known_purchase_rub,
        unpriced_batch_count=procurement.unpriced_batch_count,
        removed_recovery_net_rub=recovery,
        net_cost_rub=complete_net,
        known_net_cost_rub=known_net,
        ergonomics_milli=ergonomics,
        recoil_percentage_milli=recoil,
        score_micro=score,
        score_scale=1_000_000,
        warnings=warnings,
    )
    return solution


def _locked_instances(
    baseline: tuple[BaselineModelInstance, ...], constraints: ProductionSolveConstraints
) -> dict[str, str]:
    by_path = {value.path: value for value in baseline}
    requested = set(constraints.locked_paths)
    for path in constraints.locked_subtree_paths:
        requested.update(candidate for candidate in by_path if candidate == path or candidate.startswith(f"{path}/"))
    missing = tuple(sorted(path for path in requested if path not in by_path))
    if missing:
        raise ValueError(f"locked paths are absent from the baseline: {', '.join(missing)}")
    return {path: by_path[path].instance_id for path in sorted(requested)}


def _removed_recovery(
    baseline: dict[str, BaselineModelInstance],
    retained: tuple[str, ...],
    flea_limit: int,
) -> tuple[int, tuple[str, ...], tuple[str, ...]]:
    removed = tuple(sorted(set(baseline) - set(retained)))
    recovery = 0
    warnings: list[str] = []
    advantages: list[tuple[int, int, str, str, str]] = []
    for instance_id in removed:
        instance = baseline[instance_id]
        trader = instance.trader_recovery_rub or 0
        recovery = _add(recovery, trader, "recovery_overflow")
        if instance.trader_recovery_rub is None:
            warnings.append(f"missing_recovery_quote:{instance_id}")
        if instance.flea_recovery_net_rub is not None:
            advantage = instance.flea_recovery_net_rub - trader
            if advantage > 0:
                advantages.append(
                    (advantage, instance.flea_recovery_net_rub, instance.path, instance.item_id, instance_id)
                )
    advantages.sort(key=lambda row: (-row[0], -row[1], row[2], row[3], row[4]))
    for advantage, _net, _path, _item, _instance in advantages[:flea_limit]:
        recovery = _add(recovery, advantage, "recovery_overflow")
    return recovery, tuple(sorted(warnings)), removed


def _score_micro(ergonomics_milli: int, recoil_percentage_milli: int, recoil_weight_milli: int) -> int:
    product = _multiply(recoil_percentage_milli, recoil_weight_milli, "score_overflow")
    scaled_ergonomics = _multiply(ergonomics_milli, 1000, "score_overflow")
    return _add(scaled_ergonomics, -product, "score_overflow")


def _solution_id(root_item_id: str, selections: tuple[SolvedSelection, ...]) -> str:
    payload = {
        "rootItemId": root_item_id,
        "schemaVersion": 1,
        "selections": [(value.path, value.item_id) for value in selections],
    }
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def _emit(
    progress: ProgressSink | None,
    phase: SolverProgressPhase,
    explored_nodes: int,
    incumbent: int | None,
    started: float,
) -> None:
    if progress is not None:
        progress(SolverProgress(phase, explored_nodes, incumbent, max(0, int((time.monotonic() - started) * 1000))))


def _integer(value: object, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field} is outside its supported integer range")
    return value


def _add(left: int, right: int, code: str) -> int:
    result = left + right
    if not -MAX_INT64 <= result <= MAX_INT64:
        raise ValueError(f"{code}: expression exceeds signed 64-bit range")
    return result


def _multiply(left: int, right: int, code: str) -> int:
    result = left * right
    if not -MAX_INT64 <= result <= MAX_INT64:
        raise ValueError(f"{code}: expression exceeds signed 64-bit range")
    return result


__all__ = ["ProductionSolverAdapter"]
