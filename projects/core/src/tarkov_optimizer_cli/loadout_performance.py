"""Request-local weight scan. Market evidence is optional and never enters the performance model."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ortools.sat.python import cp_model as cp

from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_cp_model import CatalogProgram
from tarkov_optimizer_cli.loadout_cp_search import _run, search_workers
from tarkov_optimizer_cli.loadout_lifecycle import ResultSource
from tarkov_optimizer_cli.loadout_model import sight_items
from tarkov_optimizer_cli.loadout_ports import CanonicalResult, FrozenJsonObject, LoadoutPortError, PortErrorCategory
from tarkov_optimizer_cli.loadout_production import ProjectedProductionModel, materialize_fixed_tree, tree_summary
from tarkov_optimizer_cli.loadout_requests import LoadoutConstraints
from tarkov_optimizer_cli.loadout_sensitivity_runner import PointSolveResult, PointSolveStatus, SensitivityPointRequest
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot
from tarkov_optimizer_cli.loadout_solver_adapter import _locked_instances
from tarkov_optimizer_cli.loadout_tree import InstallationEdge, InstallationTree, build_installation_tree
from tarkov_optimizer_cli.loadout_validation import validate_loadout_tree


class PerformanceSweep:
    """One structural CP model, with an objective change per direct probe."""

    def __init__(
        self, snapshot: FrozenLoadoutSnapshot, projection: ProjectedProductionModel, requested: LoadoutConstraints
    ) -> None:
        self.snapshot = snapshot
        self.requested = requested
        self.hidden = frozenset() if requested.allow_sights else sight_items(snapshot.catalog.projection)
        self.items = {it.item_id: it for it in snapshot.catalog.projection.items}
        self.rules = replace(projection.constraints, required_item_groups=projection.required_category_groups)
        self.root = projection.model.root_item_id
        self.data = projection.model
        self.locks = _locked_instances(self.data.baseline_instances, self.rules)
        self.lock_items = {v.path: v.item_id for v in self.data.baseline_instances if v.path in self.locks}
        self.program: CatalogProgram | None = None
        self.proofs: dict[int, InstallationTree] = {}
        self.parts: dict[str, tuple[CanonicalResult, int | None]] = {}

    def __call__(self, point: SensitivityPointRequest, weight: int) -> tuple[PointSolveResult, CanonicalResult | None]:
        assert point.slider_index is not None
        if not self.data.candidate_complete:
            return PointSolveResult.unknown(), None
        source = point.proof_from
        status = PointSolveStatus.OPTIMAL
        if source is not None:
            tree = self.proofs[source]
            score = self._verify(tree, weight)
        else:
            if self.program is None:
                self.program = CatalogProgram(self.data, self.rules, weight, self.locks, performance_only=True)
            program = self.program
            objective = program.first * 1000 - program.second * weight
            program.model.maximize(objective)
            remaining = point.deadline.remaining_seconds() - min(4.0, point.deadline.timeout_seconds * 0.15)
            if remaining <= 0 or point.stop_token.is_stop_requested():
                return PointSolveResult.unknown(), None
            solver = cp.CpSolver()
            solver.parameters.num_search_workers = search_workers()
            solver.parameters.max_time_in_seconds = remaining
            solver.parameters.random_seed = 42
            solver.parameters.absolute_gap_limit = 0
            solver.parameters.relative_gap_limit = 0
            solved = _run(solver, program.model, point.stop_token)
            if solved == cp.MODEL_INVALID:
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_weight_model_invalid")
            if solved == cp.INFEASIBLE:
                return PointSolveResult(
                    PointSolveStatus.INFEASIBLE, None, None, None, None, None, False, True, True, performance_only=True
                ), None
            if solved not in (cp.OPTIMAL, cp.FEASIBLE) or point.stop_token.is_stop_requested():
                return PointSolveResult.unknown(), None
            edges = tuple(
                InstallationEdge(
                    program.parents[row.candidate_id],
                    row.item_id,
                    row.slot_id,
                    row.item_id,
                    attributes=self.items[row.item_id].attributes,
                )
                for row in program.rows
                if solver.value(program.edges[row.candidate_id])
            )
            tree = build_installation_tree(
                self.root, edges, root_ref=self.root, root_attributes=self.items[self.root].attributes
            )
            score = self._verify(tree, weight)
            if solver.value(objective) != score:
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_weight_score_mismatch")
            if solved != cp.OPTIMAL or solver.best_objective_bound != solver.objective_value:
                status = PointSolveStatus.FEASIBLE
        if status is PointSolveStatus.OPTIMAL:
            self.proofs[point.slider_index] = tree
        if tree.solution_id not in self.parts:
            self.parts[tree.solution_id] = self._display(tree)
        canonical, cost = self.parts[tree.solution_id]
        attrs = dict(tree.attributes.values)
        return PointSolveResult(
            status,
            tree.solution_id,
            attrs.get("ergonomics", 0),
            attrs.get("recoil", 0),
            cost,
            score,
            False,
            True,
            True,
            score if status is PointSolveStatus.OPTIMAL else None,
            performance_only=True,
            proof_from=source,
        ), canonical

    def _verify(self, tree: InstallationTree, weight: int) -> int:
        # Recheck even inherited points against the original immutable facts.
        r = self.rules
        ids = {node.item_id for node in tree.instances}
        categories = {cat for key in ids for cat in self.items[key].filter_category_ids}
        attrs = dict(tree.attributes.values)
        first, second = attrs.get("ergonomics", 0), attrs.get("recoil", 0)
        paths: dict[str, str] = {}
        by_path: dict[str, str] = {}
        for node in sorted(tree.instances, key=lambda row: len(row.path)):
            path = "root" if node.parent_path is None else f"{paths[node.parent_path]}/{node.slot_id}"
            paths[node.path] = path
            by_path[path] = node.item_id
        if (
            tree.root_item_id != self.root
            or len(ids) != len(tree.instances)
            or not validate_loadout_tree(tree, self.snapshot.catalog.projection).valid
            or bool(self.hidden.intersection(ids))
            or not set(self.requested.required_category_ids) <= categories
            or bool(categories.intersection(self.requested.excluded_category_ids))
            or not set(r.required_item_ids) <= ids
            or ids.intersection(r.excluded_item_ids)
            or any(not ids.intersection(group) for group in r.required_item_groups)
            or any(by_path.get(k) != i for k, i in self.lock_items.items())
            or any(
                (low is not None and value < low) or (high is not None and value > high)
                for value, low, high in (
                    (first, r.minimum_ergonomics_milli, r.maximum_ergonomics_milli),
                    (second, r.minimum_recoil_percentage_milli, r.maximum_recoil_percentage_milli),
                )
            )
        ):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_weight_revalidation_failed")
        return first * 1000 - second * weight

    def _display(self, tree: InstallationTree) -> tuple[CanonicalResult, int | None]:
        from tarkov_optimizer_cli.loadout_lifecycle_adapters import _fixed_diagnostics

        # Quote the selected tree only, outside the optimization. Never drop it on a quote failure.
        cost = None
        identities = {node.path: node.instance_id for node in tree.instances}
        storage: dict[str, Any] = {
            "performanceOnly": True,
            "structureId": tree.solution_id,
            "nodes": [
                {
                    "itemId": i.item_id,
                    "instanceId": i.instance_id,
                    "pathKey": i.path,
                    "parentInstanceId": identities[i.parent_path] if i.parent_path else None,
                    "slotId": i.slot_id,
                    "occurrence": i.occurrence,
                }
                for i in tree.instances
            ],
            "procurementBatches": [],
        }
        try:
            fixed = materialize_fixed_tree(
                self.snapshot,
                tree,
                source=ResultSource.OPTIMIZE.value,
                solution_id=tree.solution_id,
                budget_max_rub=None,
            )
            if not _fixed_diagnostics(self.snapshot, fixed, budget_max_rub=None):
                storage = fixed.storage
                cost = sum(batch.net_cost_rub for batch in fixed.batches)
        except (AppError, KeyError, ValueError):
            pass
        payload = FrozenJsonObject.from_mapping(
            {
                "contract": "loadout.sensitivity-point.v1",
                "performanceOnly": True,
                "storage": storage,
                "tree": tree_summary(tree, cost),
            }
        )
        return CanonicalResult("loadout_sensitivity_point", payload), cost
