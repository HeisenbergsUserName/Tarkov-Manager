"""Lexicographic CP-SAT optimization under one monotonic deadline."""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any

from ortools.sat.python import cp_model as cp

from tarkov_optimizer_cli.loadout_cp_model import CatalogProgram
from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, StopToken
from tarkov_optimizer_cli.loadout_mip import warm_start
from tarkov_optimizer_cli.loadout_solver_port import ProductionLoadoutSolution, SolverProgressPhase


@dataclass
class SearchResult:
    values: list[int] | None = None
    optimal: bool = False
    infeasible: bool = False
    branches: int = 0
    score_proven: bool = False


def search_workers() -> int:
    return min(8, os.cpu_count() or 1, max(1, int(os.environ.get("TARKOV_SOLVER_THREADS", "8"))))


def _run(solver: cp.CpSolver, model: cp.CpModel, stop: StopToken) -> Any:
    # Keep the main thread responsive to the WebUI worker's interrupt_main()
    # even when a native search has no incumbents and thus no callbacks.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="cp-sat") as pool:
        future = pool.submit(solver.solve, model)
        try:
            while wait([future], timeout=0.05).not_done:
                if stop.is_stop_requested():
                    solver.stop_search()
            return future.result()
        except KeyboardInterrupt:
            while wait([future], timeout=0.05).not_done:
                solver.stop_search()
            raise


def price_gap_check(
    original: CatalogProgram,
    weight: int,
    locks: dict[str, str],
    solution: ProductionLoadoutSolution,
    deadline: MonotonicDeadline,
    stop: StopToken,
) -> str:
    """Exclude every strictly better completion using an unpriced batch.

    With nonnegative purchase costs, omitting the unknown terms can only lower
    net cost. Preserve all capacities, structure, recovery and budget constraints.
    A witness in this relaxation is NOT a real quote or an actionable solution.
    """
    reserve = min(4.0, deadline.timeout_seconds * 0.15)
    if deadline.remaining_seconds() <= reserve + 0.25 or stop.is_stop_requested():
        return "price_gap_check_inconclusive"
    # The production program has already pinned its best score. Start fresh
    # so a higher score that requires a missing price is considered as well.
    bound = CatalogProgram(original.data, original.rules, weight, locks, price_bound=True)
    if isinstance(bound.missing, int):
        return "price_gap_check_inconclusive"
    m = bound.model
    # Include the actual solution in the relaxation. First establish a global
    # score ceiling, then a lower cost bound among solutions attaining it.
    for stage, (objective, target) in enumerate(
        ((-bound.score, -solution.score_micro), (bound.net, solution.known_net_cost_rub))
    ):
        m.minimize(objective)
        remaining = deadline.remaining_seconds() - reserve
        if remaining <= 0.05 or stop.is_stop_requested() or m.validate():
            return "price_gap_check_inconclusive"
        solver = cp.CpSolver()
        solver.parameters.num_search_workers = search_workers()
        solver.parameters.max_time_in_seconds = min(remaining, 6.0)
        solver.parameters.absolute_gap_limit = 0
        solver.parameters.relative_gap_limit = 0
        status = _run(solver, m, stop)
        if status != cp.OPTIMAL or stop.is_stop_requested() or deadline.is_expired():
            return "price_gap_check_inconclusive"
        value = solver.value(objective)
        if value < target:
            return "price_gaps_may_reduce_cost" if stage == 1 else "price_gaps_may_raise_score"
        if value != target:
            return "price_gap_check_inconclusive"
        if stage == 0:
            m.add(bound.score >= solution.score_micro)
    return "price_gaps_proven_irrelevant"


def optimize(
    program: CatalogProgram,
    deadline: MonotonicDeadline,
    stop: StopToken,
    diagnostics: set[str],
    report: Callable[[SolverProgressPhase], None] | None = None,
) -> SearchResult:
    result = SearchResult()
    model = program.model
    large = len(program.edges) >= 256
    reserve = min(4.0, deadline.timeout_seconds * 0.15) if large else 0.0
    diagnostics.add("engine_cp_sat")
    if not large:
        model.add_decision_strategy(program.order, cp.CHOOSE_FIRST, cp.SELECT_MAX_VALUE)
    for i, objective in enumerate(program.stages):
        final = i == len(program.stages) - 1
        if stop.is_stop_requested() or deadline.is_expired():
            break
        model.clear_hints()  # type: ignore[no-untyped-call]
        model.minimize(objective)
        invalid = model.validate()
        if invalid:
            raise ValueError(f"invalid integer model: {invalid[:200]}")
        remaining = deadline.remaining_seconds() - reserve
        if remaining <= 0:
            break
        if i == 0 and large:
            if report:
                report(SolverProgressPhase.SEED)
            result.values = warm_start(
                model,
                min(0.8, remaining / 6),
                stop.is_stop_requested,
                diagnostics,
            )
        if result.values is not None and not final:
            for k, value in enumerate(result.values):
                model.add_hint(model.get_int_var_from_proto_index(k), value)
        remaining = deadline.remaining_seconds() - reserve
        if remaining <= 0 or stop.is_stop_requested():
            break
        solver = cp.CpSolver()
        solver.parameters.max_time_in_seconds = remaining
        solver.parameters.num_search_workers = 1 if final or not large else search_workers()
        solver.parameters.random_seed = 42
        solver.parameters.absolute_gap_limit = 0
        solver.parameters.relative_gap_limit = 0
        # The last integer objective doubles as deterministic tie resolution:
        # no parallel scheduling or incumbent hints affect its search order.
        if final and large:
            solver.parameters.linearization_level = 2
        elif not large:
            solver.parameters.search_branching = cp.FIXED_SEARCH
            solver.parameters.symmetry_level = 0
            solver.parameters.keep_all_feasible_solutions_in_presolve = True
        if report:
            phase = SolverProgressPhase.MISSING
            if final:
                phase = SolverProgressPhase.COST
            elif i == 0 and not program.rules.minimize_cost:
                phase = SolverProgressPhase.SCORE
            report(phase)
        status = _run(solver, model, stop)
        result.branches += solver.num_branches
        if status == cp.MODEL_INVALID:
            raise ValueError(f"CP-SAT rejected model: {solver.solution_info()[:200]}")
        if status == cp.INFEASIBLE:
            if result.values is not None:
                raise ValueError("inconsistent integer assignment between optimization phases")
            result.infeasible = True
            return result
        if status not in (cp.OPTIMAL, cp.FEASIBLE):
            break
        result.values = list(solver.response_proto.solution)
        if status != cp.OPTIMAL or stop.is_stop_requested() or deadline.is_expired():
            break
        if final:
            result.optimal = True
            diagnostics.add("cp_sat_all_objectives_proven")
            return result
        if i == 0 and not program.rules.minimize_cost:
            result.score_proven = True
            diagnostics.add("cp_sat_primary_proven")
        # Never round a floating-point objective value to freeze the next stage.
        if not isinstance(objective, int):
            # Once optimality is proven the lower side is redundant.
            model.add(objective <= solver.value(objective))
    if not stop.is_stop_requested():
        diagnostics.add("deadline_exceeded" if deadline.is_expired() else "search_cutoff_for_revalidation")
    return result
