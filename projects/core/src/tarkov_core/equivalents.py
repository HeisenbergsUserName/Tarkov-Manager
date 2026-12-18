"""Read-only same-stat previews for completed local game jobs.

Only the edited slot and its allowed scope can change. The CLI's integer
program still owns conflicts, baseline locks, availability and the full ledger.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Any

from ortools.sat.python import cp_model as cp

from tarkov_optimizer_cli.cli import _normalize_context_options, build_parser
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.loadout_cp_model import CatalogProgram
from tarkov_optimizer_cli.loadout_display import supplement
from tarkov_optimizer_cli.loadout_lifecycle_adapters import _fixed_diagnostics, _preset_domain
from tarkov_optimizer_cli.loadout_model import ProductionLoadoutModel, ProductionModelCandidate, ProductionModelSlot
from tarkov_optimizer_cli.loadout_optimize_command import optimize_request_from_namespace
from tarkov_optimizer_cli.loadout_optimize_service import (
    OptimizeModelBuilder,
    OptimizeOperationModel,
    PublicProcurementIndex,
    _category_groups,
    _constraint_diagnostics,
    _extended_revalidation_diagnostics,
    _materialize,
    _proof_payload,
    _root_adjusted_invocation,
    _root_choices,
)
from tarkov_optimizer_cli.loadout_ports import FrozenJsonObject, SolverOutcome, SolverStatus
from tarkov_optimizer_cli.loadout_preset_command import preset_request_from_namespace
from tarkov_optimizer_cli.loadout_preset_repository import LoadoutPresetRepository
from tarkov_optimizer_cli.loadout_production import (
    build_production_baseline,
    materialize_solver_solution,
    project_production_model,
    recovery_allocations,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshotGateway
from tarkov_optimizer_cli.loadout_solver_adapter import _assemble, _locked_instances
from tarkov_optimizer_cli.loadout_solver_integration import _solution_payload
from tarkov_optimizer_cli.loadout_solver_port import ProductionLoadoutSolution, ProductionSolveConstraints
from tarkov_optimizer_cli.settings import SettingsService

MAX_SECONDS = 8.0
PER_POSITION = 24


@dataclass
class Preview:
    key: str
    selected: dict[str, str]
    cost: int
    view: dict[str, Any]
    solution: ProductionLoadoutSolution | None = None


@dataclass
class Position:
    program: CatalogProgram
    # A given item can have several reuse instances or eligible incoming slots.
    # Only these edges identify the item clicked, never its descendants.
    edges_by_item: dict[str, list[str]]


class Alternatives:
    def __init__(
        self,
        data: ProductionLoadoutModel,
        rules: ProductionSolveConstraints,
        domain: dict[str, Any],
        roles: dict[str, str],
        weight: int,
    ) -> None:
        solution = domain["solution"]
        self.data = data
        self.roles = roles
        self.weight = weight
        self.by_key = {row.candidate_id: row for row in data.candidates}
        self.slots: dict[str, list[ProductionModelSlot]] = defaultdict(list)
        for slot in data.slots:
            self.slots[slot.rules[0].parent_item_id].append(slot)
        self.primary = Preview(
            solution["solutionId"],
            {v["path"]: v["candidateId"] for v in solution["selections"]},
            solution["netCostRUB"],
            {k: domain[k] for k in ("tree", "storage", "incrementalCosts") if k in domain},
        )
        self.root_batch = solution.get("rootProcurementBatchId")
        self.root_price = sum(b["costRUB"] for b in solution["procurementBatches"] if b["batchId"] == self.root_batch)
        self.options = {self.primary.key: self.primary}
        first, second = solution["ergonomicsMilli"], solution["recoilPercentageMilli"]
        self.rules = replace(
            rules,
            minimum_ergonomics_milli=first,
            maximum_ergonomics_milli=first,
            minimum_recoil_percentage_milli=second,
            maximum_recoil_percentage_milli=second,
            allow_unpriced=False,
            minimize_cost=True,
        )
        self.locks = _locked_instances(data.baseline_instances, self.rules)
        self.latest: dict[str, Any] = {}

    def group_roots(self, selected: dict[str, str]) -> set[str]:
        # Each occupied semantic slot fixes a different set of outside edges,
        # even when an ancestor has the same role.
        return {path for path, key in selected.items() if self.roles.get(self.by_key[key].slot_id)}

    def program(self, current: Preview, path: str, group: bool, *, nested: bool = False) -> Position | None:
        # Keep every outside edge fixed. A single-item replacement may reparent
        # its direct children, but cannot introduce, remove or change any child.
        chosen = {p: self.by_key[k] for p, k in current.selected.items()}
        old = chosen[path]
        parents = {"root": self.data.root_item_id, **{p: r.item_id for p, r in chosen.items()}}
        anchor = (parents[path.rsplit("/", 1)[0]], old.slot_id)
        original = {(parents[p.rsplit("/", 1)[0]], r.slot_id): r.item_id for p, r in chosen.items()}
        inside = {r.item_id for p, r in chosen.items() if p == path or (group and p.startswith(path + "/"))}
        outside = set(parents.values()) - inside
        children = {r.item_id for p, r in chosen.items() if p.rsplit("/", 1)[0] == path}
        allowed: dict[str, ProductionModelCandidate] = {}
        slots: list[ProductionModelSlot] = []
        anchors = {anchor}
        # A cross-slot replacement belongs to the outgoing child's picker.
        # Its parent stays fixed and no occupied sibling can be displaced.
        if nested:
            siblings = self.slots[anchor[0]]
            source = next(slot for slot in siblings if slot.slot_id == anchor[1])
            if not source.rules[0].required:
                anchors.update(
                    (anchor[0], slot.slot_id) for slot in siblings if (anchor[0], slot.slot_id) not in original
                )
        targets: dict[str, list[str]] = defaultdict(list)
        visited: set[str] = set()
        pending = list(sorted(outside))
        while pending:
            owner = pending.pop()
            if owner in visited:
                continue
            visited.add(owner)
            for slot in self.slots.get(owner, []):
                address = (owner, slot.slot_id)
                at_target = address in anchors
                fixed = owner in outside and not at_target
                wanted = original.get(address)
                ids = []
                for key in slot.candidate_ids:
                    row = self.by_key[key]
                    if not row.available or row.item_id in self.rules.excluded_item_ids:
                        continue
                    if fixed:
                        if row.item_id != wanted:
                            continue
                    elif not group and not at_target:
                        if row.item_id not in children:
                            continue
                    else:
                        if row.item_id in outside:
                            continue
                        if at_target:
                            if row.item_id == old.item_id:
                                continue
                            leaf_swap = not children and not self.slots.get(row.item_id)
                            if (not group or leaf_swap) and (
                                row.ergonomics_milli != old.ergonomics_milli
                                or row.recoil_percentage_milli != old.recoil_percentage_milli
                            ):
                                continue
                            targets[row.item_id].append(key)
                        if row.item_id not in visited:
                            pending.append(row.item_id)
                    allowed[key] = row
                    ids.append(key)
                required = slot.rules[0].required or (fixed and wanted is not None)
                if ids or required:
                    slots.append(
                        replace(slot, candidate_ids=tuple(ids), rules=(replace(slot.rules[0], required=required),))
                    )
        if not targets:
            return None
        restricted = replace(self.data, candidates=tuple(allowed.values()), slots=tuple(slots))
        program = CatalogProgram(restricted, self.rules, self.weight, self.locks)
        for item in sorted(outside - {self.data.root_item_id}):
            program.model.add(program.active.get(item, 0) == 1)
        program.model.add(sum(program.edges[k] for keys in targets.values() for k in keys) == 1)
        program.model.minimize(program.net)
        return Position(program, targets)

    def decode(self, program: CatalogProgram, solver: cp.CpSolver) -> Preview:
        rows, choices = program.decode(list(solver.response_proto.solution))
        sol = _assemble(program.data, rows, choices, self.weight, self.rules)
        if sol.net_cost_rub is None or sol.purchase_cost_rub is None:
            raise ValueError("替换方案缺少完整报价。")
        total = sol.net_cost_rub + self.root_price
        nodes = [
            {
                "instanceId": "root",
                "parentInstanceId": None,
                "itemId": self.data.root_item_id,
                "procurementBatchId": self.root_batch,
            }
        ]
        nodes.extend(
            {
                "instanceId": r.path,
                "parentInstanceId": r.path.rsplit("/", 1)[0],
                "itemId": r.item_id,
                "procurementBatchId": r.procurement_batch_id,
            }
            for r in sol.selections
        )
        batches = [{"batchId": r.batch_id, "grossCostRUB": r.cost_rub} for r in sol.procurement_batches]
        if self.root_batch:
            batches.append({"batchId": self.root_batch, "grossCostRUB": self.root_price})
        tree = {
            **self.primary.view["tree"],
            "actualCostRUB": total,
            "solutionId": sol.solution_id,
            "items": [{"itemId": r["itemId"], "path": r["instanceId"]} for r in nodes],
        }
        view: dict[str, Any] = {"tree": tree, "storage": {"nodes": nodes, "procurementBatches": batches}}
        if "incrementalCosts" in self.primary.view:
            view["incrementalCosts"] = {
                "netUpgradeRUB": total,
                "purchaseRUB": sol.purchase_cost_rub,
                "removedRecoveryNetRUB": sol.removed_recovery_net_rub,
            }
        return Preview(sol.solution_id, {r.path: r.candidate_id for r in sol.selections}, total, view, sol)

    def search(self, key: str, until: float) -> dict[str, Any]:
        current = self.options.get(key or self.primary.key)
        if current is None:
            raise ValueError("该方案已失效，请重新计算。")
        if self.latest.get("key") == current.key:
            return self.latest
        grouped = self.group_roots(current.selected)
        panels = []
        timed_out = False
        next_choices = {self.primary.key: self.primary, current.key: current}
        for path in sorted(current.selected, key=lambda p: (p not in grouped, p.count("/"), p)):
            if monotonic() >= until:
                timed_out = True
                break
            nested = any(path.startswith(root + "/") for root in grouped)
            group = path in grouped or nested
            position = self.program(current, path, group, nested=nested)
            if not position:
                continue
            program = position.program
            anchor = self.by_key[current.selected[path]].item_id
            picks = {anchor: current}
            solver = cp.CpSolver()
            solver.parameters.num_search_workers = 1
            # Each optimal solve proves the cheapest completion for its item.
            # Exclude all incoming variants of that item before the next solve.
            end = min(until, monotonic() + (2.0 if group else 0.8))
            limited = False
            while len(picks) <= PER_POSITION:
                remaining = end - monotonic()
                if remaining <= 0:
                    limited = True
                    break
                solver.parameters.max_time_in_seconds = remaining
                status = solver.solve(program.model)
                if status == cp.INFEASIBLE:
                    break
                if status != cp.OPTIMAL:
                    limited = True
                    break
                item = next(
                    item_id
                    for item_id, keys in position.edges_by_item.items()
                    if any(solver.value(program.edges[k]) for k in keys)
                )
                picks[item] = self.decode(program, solver)
                if len(picks) - 1 == len(position.edges_by_item):
                    break
                program.model.add(sum(program.edges[k] for k in position.edges_by_item[item]) == 0)
            else:
                limited = True
            if len(picks) < 2:
                timed_out |= limited
                continue
            ordered = sorted(picks.items(), key=lambda pair: (pair[1].cost, pair[1].key != current.key, pair[0]))
            next_choices.update((x.key, x) for x in picks.values())
            panels.append(
                {
                    "anchor": anchor,
                    "group": group and (path in grouped or any(self.slots.get(item) for item in picks)),
                    "limited": limited,
                    "options": [{"key": x.key, "cost": x.cost, "itemId": item} for item, x in ordered],
                }
            )
        self.options = next_choices
        # A FEASIBLE primary result may have stopped before cost tie-breaking.
        # Prefer a cheaper verified equal-stat preview on first display only.
        if not key:
            cheapest = min(next_choices.values(), key=lambda x: (x.cost, x.key))
            if cheapest.cost < current.cost:
                return self.search(cheapest.key, until)
        self.latest = {
            "key": current.key,
            "original": self.primary.key,
            "view": current.view,
            "panels": panels,
            "limited": timed_out,
        }
        return self.latest


def prepare(
    db: DatabaseManager, argv: list[str], result: dict[str, Any], *, public: PublicProcurementIndex | None = None
) -> Alternatives:
    args = build_parser().parse_args(argv)
    _normalize_context_options(args)
    domain = result.get("domain") or {}
    solved = domain.get("solution") or {}
    if not solved or not domain.get("tree") or not domain.get("storage"):
        raise ValueError("没有可比较的完整方案。")
    if solved.get("netCostRUB") is None:
        raise ValueError("缺少完整报价，无法比较同属性方案。")
    gateway = FrozenLoadoutSnapshotGateway(db)
    if args.loadout_command == "optimize":
        request = optimize_request_from_namespace(args)
        snapshot = public.snapshot if public is not None else gateway.freeze(request.snapshot)
        if public is not None and (
            request.snapshot != snapshot.selector or snapshot.context_identity != result["contextIdentity"]
        ):
            raise ValueError("Public comparison snapshot mismatch")
        model = OptimizeModelBuilder(public).build(request, snapshot)
        if not isinstance(model, OptimizeOperationModel):
            raise ValueError("当前任务无法比较同属性方案。")
        batch = solved.get("rootProcurementBatchId")
        choices = [c for c in _root_choices(model) if (c.batch_id if c else None) == batch]
        if not choices:
            raise ValueError("本机数据已改变，请重新计算。")
        choice = choices[0]
        adjusted = _root_adjusted_invocation(model, model.constraints.required_item_ids, choice)
        if adjusted is None:
            raise ValueError("计价条件已改变，请重新计算。")
        data = adjusted.production_model
        groups = _category_groups(model.payload.to_dict()["requiredCategoryGroups"])
        rules = replace(adjusted.constraints, required_item_groups=groups)
        weight = request.specification.recoil_weight_milli
    else:
        preset = preset_request_from_namespace(args)
        spec = preset.specification
        snapshot = gateway.freeze(preset.snapshot)
        baseline = build_production_baseline(LoadoutPresetRepository(db), spec, snapshot)
        projection = project_production_model(
            snapshot,
            spec.root_item_id,
            spec.constraints,
            baseline=baseline,
            locked_paths=spec.locked_paths,
            locked_subtree_paths=spec.locked_subtree_paths,
            flea_resale_item_limit=spec.recovery.flea_resale_item_limit,
        )
        data = projection.model
        rules = replace(projection.constraints, required_item_groups=projection.required_category_groups)
        weight = spec.recoil_weight_milli
    if snapshot.context_identity != result["contextIdentity"]:
        raise ValueError("数据或设置已改变，请重新计算。")
    roles = supplement(data.catalog_revision_id)["groupSlots"]
    return Alternatives(data, rules, domain, roles, weight)


def selected_result(
    db: DatabaseManager, cache: dict[str, object], job_id: str, argv: list[str], result: dict[str, Any], selection: str
) -> dict[str, Any]:
    """Rebuild the canonical ledger for a server-issued preview, without running a search."""
    primary = result["domain"]["solution"]
    if selection == primary["solutionId"]:
        return result
    session = cache.get(job_id)
    if not isinstance(session, Alternatives) or session.latest.get("key") != selection:
        raise ValueError("当前替换预览已过期，请重新选择。")
    preview = session.options[selection]
    if preview.solution is None:
        raise ValueError("缺少替换方案数据。")
    args = build_parser().parse_args(argv)
    _normalize_context_options(args)
    request = (
        optimize_request_from_namespace(args)
        if args.loadout_command == "optimize"
        else preset_request_from_namespace(args)
    )
    snapshot = FrozenLoadoutSnapshotGateway(db).freeze(request.snapshot)
    if snapshot.context_identity != result["contextIdentity"]:
        raise ValueError("数据或配置已改变，请重新计算。")
    solution: dict[str, Any] = _solution_payload(preview.solution)
    outcome = SolverOutcome(SolverStatus.FEASIBLE, FrozenJsonObject.from_mapping(solution), None, False, True, True)
    from tarkov_optimizer_cli.loadout_requests import OptimizeRequest

    if isinstance(request, OptimizeRequest):
        for name in ("rootProcurementPolicy", "rootProcurementBatchId", "rootSuppliedInstanceId"):
            solution[name] = primary.get(name)
        if session.root_batch:
            batch = next(b for b in primary["procurementBatches"] if b["batchId"] == session.root_batch)
            solution["procurementBatches"].append(batch)
            solution["procurementBatches"].sort(key=lambda b: b["batchId"])
            for name in ("purchaseCostRUB", "knownPurchaseCostRUB", "netCostRUB", "knownNetCostRUB"):
                solution[name] += session.root_price
        full = _materialize(request, snapshot, solution)
        errors = _extended_revalidation_diagnostics(request, snapshot, full) + _constraint_diagnostics(
            request, snapshot.catalog.projection, full.tree
        )
        domain: dict[str, Any] = {
            "feasible": True,
            "proof": _proof_payload(outcome),
            "tree": full.summary,
            "solution": solution,
            "storage": full.storage,
        }
    else:
        spec = request.specification
        baseline = build_production_baseline(LoadoutPresetRepository(db), spec, snapshot)
        projected = materialize_solver_solution(spec, snapshot, solution, baseline=baseline)
        errors = _fixed_diagnostics(
            snapshot,
            projected,
            budget_max_rub=spec.constraints.budget_max_rub,
            incremental_baseline_paths=projected.retained_tree_paths,
            baseline=baseline,
            solution=solution,
            constraints=spec.constraints,
        )
        allocations = recovery_allocations(
            baseline,
            preview.solution.removed_baseline_instance_ids,
            flea_resale_item_limit=spec.recovery.flea_resale_item_limit,
        )
        domain = _preset_domain(request, snapshot, baseline, projected, solution, allocations, outcome)
    if errors or domain["tree"]["actualCostRUB"] != preview.cost:
        raise ValueError("当前方案复验未通过，请重新计算。")
    domain["derivedFromSolutionId"] = primary["solutionId"]
    return {
        **{k: v for k, v in result.items() if k != "resultDigest"},
        "domain": domain,
        "status": "FEASIBLE",
        "incompleteReasons": [],
        "warnings": [*preview.solution.warnings, "same_stat_selection"],
        "diagnostics": [],
    }


def compare(
    path: Path, cache: dict[str, object], job_id: str, argv: list[str], result: dict[str, Any], selection: str
) -> dict[str, Any]:
    # The browser sends only keys previously returned for this job. Keep
    # at most three bounded projections, never arbitrary user-provided trees.
    db = DatabaseManager(path)
    versions = result["context"]["parameters"]
    settings = SettingsService(db)

    def check_settings() -> None:
        if (
            settings.get_disabled_item_ids()["revision"] != versions["disabledItemsRevision"]
            or settings.get_disabled_item_ids(loadout_only=True)["revision"] != versions["loadoutDisabledRevision"]
        ):
            raise ValueError("禁用名单已更改，请重新计算后再替换。")

    check_settings()
    instance = cache.get(job_id)
    start = monotonic()
    if not isinstance(instance, Alternatives):
        if selection:
            raise ValueError("方案已过期，请重新计算。")
        seconds = float(build_parser().parse_args(argv).time_limit_seconds) - result["elapsedMs"] / 1000
        if seconds < 0.1:
            return {"limited": True, "panels": []}
        until = start + min(MAX_SECONDS, seconds)
        instance = prepare(db, argv, result)
        if len(cache) >= 3:
            del cache[next(iter(cache))]
        cache[job_id] = instance
    else:
        until = start + MAX_SECONDS
    output = instance.search(selection, until)
    check_settings()
    # Display data only. The server still resolves the selected key against
    # its own frozen solution before any save or export.
    views = {
        key: preview.view
        for key, preview in instance.options.items()
        if key not in (instance.primary.key, output["key"])
    }
    return {**output, "views": views}
