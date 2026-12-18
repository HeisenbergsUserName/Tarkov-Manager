"""Concrete frozen-data projections shared by the M3 CLI composition root."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import combinations
from statistics import median
from typing import cast

from tarkov_optimizer_cli.economy import EconomyGraph, RouteCandidate, RouteSelection
from tarkov_optimizer_cli.economy_sell import calculate_flea_fee, flea_fee_discount
from tarkov_optimizer_cli.errors import data_error
from tarkov_optimizer_cli.loadout_incremental import RemovedInstanceRecovery, allocate_removed_recovery
from tarkov_optimizer_cli.loadout_model import (
    BaselineModelInstance,
    CapacityLimit,
    CapacityUse,
    ItemAvailability,
    LoadoutModelMode,
    ProcurementChoice,
    ProcurementSourceKind,
    ProductionLoadoutModel,
    ProjectedItemProcurement,
    blocked_purchase_ids,
    procurement_from_route_selection,
    project_reachable_model,
    without_sights,
)
from tarkov_optimizer_cli.loadout_ports import ApplicationDiagnostic, FrozenJsonObject
from tarkov_optimizer_cli.loadout_preset import HydratedPreset, hydrate_default_preset
from tarkov_optimizer_cli.loadout_preset_repository import LoadoutPresetRepository
from tarkov_optimizer_cli.loadout_preset_service import PresetRecoveryAllocation
from tarkov_optimizer_cli.loadout_procurement import ProcurementBatch, ProcurementNodeReference
from tarkov_optimizer_cli.loadout_repository import LoadoutNodeRecord, ProcurementBatchRecord
from tarkov_optimizer_cli.loadout_requests import FleaPriceBasis, LoadoutConstraints, PresetSpec
from tarkov_optimizer_cli.loadout_revalidation import AttributeBound, FixedBatchProof, RevalidationDiagnostic
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints
from tarkov_optimizer_cli.loadout_tree import (
    InstallationEdge,
    InstallationInstance,
    InstallationTree,
    build_installation_tree,
)
from tarkov_optimizer_cli.loadout_validation import IRON_SIGHT_CATEGORY, LoadoutCatalogProjection

_MAX_JOINT_PRESET_INSTANCES = 16


@dataclass(frozen=True, slots=True)
class ProductionBaseline:
    hydrated: HydratedPreset
    instances: tuple[BaselineModelInstance, ...]
    path_by_instance_id: Mapping[str, str]
    item_by_instance_id: Mapping[str, str]
    recovery_by_instance_id: Mapping[str, RemovedInstanceRecovery]
    quote_set_identity: str
    baseline_identity: str
    direct_route_id: str | None
    direct_purchase_rub: int | None
    direct_capacity_usage: tuple[tuple[str, int], ...]
    direct_proof_complete: bool


@dataclass(frozen=True, slots=True)
class MaterializedLoadout:
    tree: InstallationTree
    batches: tuple[ProcurementBatch, ...]
    references: tuple[ProcurementNodeReference, ...]
    proofs: tuple[FixedBatchProof, ...]
    batch_records: tuple[ProcurementBatchRecord, ...]
    node_records: tuple[LoadoutNodeRecord, ...]
    storage: dict[str, object]
    summary: dict[str, object]
    retained_baseline_paths: tuple[str, ...]
    retained_tree_paths: tuple[str, ...]
    unpriced_routes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class ProjectedProductionModel:
    model: ProductionLoadoutModel
    constraints: ProductionSolveConstraints
    required_category_groups: tuple[tuple[str, ...], ...]


def build_production_baseline(
    repository: LoadoutPresetRepository,
    specification: PresetSpec,
    snapshot: FrozenLoadoutSnapshot,
) -> ProductionBaseline:
    loaded = repository.load_default(snapshot.context, specification.root_item_id)
    hydrated = hydrate_default_preset(
        specification.root_item_id,
        specification.preset_id,
        loaded.preset,
        loaded.items,
    )
    fee_bases = repository.fee_bases(snapshot.context) if specification.recovery.flea_resale_item_limit else {}
    path_by_hydrated = _solver_paths(hydrated)
    instances: list[BaselineModelInstance] = []
    paths: dict[str, str] = {}
    items: dict[str, str] = {}
    recovery: dict[str, RemovedInstanceRecovery] = {}
    root_path = next(row.instance_path for row in hydrated.nodes if row.parent_path is None)
    for node in sorted(hydrated.nodes, key=lambda row: row.instance_path):
        if node.instance_path == root_path:
            continue
        instance_id = _digest(
            {
                "kind": "default-preset-instance",
                "presetId": hydrated.preset_id,
                "instancePath": node.instance_path,
            }
        )
        path = path_by_hydrated[node.instance_path]
        trader = snapshot.economy.project_recovery(node.item_id)
        flea_gross, flea_fee, flea_eligible, reason = _flea_recovery(
            snapshot, node.item_id, specification, catalog_base=fee_bases.get(node.item_id)
        )
        row = RemovedInstanceRecovery(
            instance_id,
            path,
            node.item_id,
            trader.unit_recovery_rub if trader.quote_available else None,
            flea_gross,
            flea_fee,
            flea_eligible,
            reason,
        )
        recovery[instance_id] = row
        flea_net = None if flea_gross is None or flea_fee is None else flea_gross - flea_fee
        instances.append(
            BaselineModelInstance(
                instance_id,
                path,
                node.item_id,
                row.trader_rub,
                flea_net if flea_eligible else None,
            )
        )
        paths[instance_id] = path
        items[instance_id] = node.item_id

    direct_route_id: str | None = None
    direct_purchase_rub: int | None = None
    direct_capacity: tuple[tuple[str, int], ...] = ()
    direct_complete = False
    try:
        direct = snapshot.economy.project_item(specification.preset_id, 1)
        route = selected_complete_route(direct.player)
    except (KeyError, TypeError, ValueError):
        route = None
    if route is not None and direct.player.optimality == "proven":
        direct_route_id = route.route_id
        direct_purchase_rub = route.cost_rub
        direct_capacity = route.capacity_usage
        direct_complete = route.cost_rub is not None

    canonical = [
        {
            "instanceId": row.instance_id,
            "path": row.path,
            "itemId": row.item_id,
            "traderRecoveryRUB": row.trader_rub,
            "fleaGrossRUB": row.flea_gross_rub,
            "fleaFeeRUB": row.flea_fee_rub,
            "fleaEligible": row.flea_eligible,
            "fleaReason": row.flea_ineligible_reason,
        }
        for row in sorted(recovery.values(), key=lambda value: value.instance_id)
    ]
    quote_identity = _digest({"context": snapshot.context_identity, "quotes": canonical})
    baseline_identity = _digest(
        {
            "catalogRevision": snapshot.context.catalog_revision,
            "presetId": hydrated.preset_id,
            "instances": [
                {"instanceId": row.instance_id, "itemId": row.item_id, "path": row.path} for row in sorted(instances)
            ],
        }
    )
    return ProductionBaseline(
        hydrated,
        tuple(sorted(instances)),
        paths,
        items,
        recovery,
        quote_identity,
        baseline_identity,
        direct_route_id,
        direct_purchase_rub,
        direct_capacity,
        direct_complete,
    )


def project_production_model(
    snapshot: FrozenLoadoutSnapshot,
    root_item_id: str,
    constraints: LoadoutConstraints,
    *,
    baseline: ProductionBaseline | None = None,
    joint_preset: ProductionBaseline | None = None,
    locked_paths: tuple[str, ...] = (),
    locked_subtree_paths: tuple[str, ...] = (),
    flea_resale_item_limit: int = 0,
    allow_joint_preset: bool = False,
    performance_only: bool = False,
) -> ProjectedProductionModel:
    catalog = snapshot.catalog.projection
    if not constraints.allow_sights:
        catalog = without_sights(catalog)
    elif IRON_SIGHT_CATEGORY in constraints.excluded_category_ids:
        catalog = without_sights(catalog, iron_only=True)
    reachable = _reachable_item_ids(catalog, root_item_id)
    procurement, availability = (
        ((), ()) if performance_only else _procurement_projection(snapshot, reachable - {root_item_id})
    )
    if allow_joint_preset and joint_preset is not None:
        procurement = _with_joint_preset_choices(procurement, joint_preset)
    mode = LoadoutModelMode.FULL if baseline is None else LoadoutModelMode.INCREMENTAL
    model = project_reachable_model(
        catalog,
        root_item_id,
        procurement,
        mode=mode,
        item_graph=True,
        # Joint preset batches and ordinary routes use the same price policy.
        # Merge sources first, so a priced alternative or owned instance survives.
        priced_only=not constraints.allow_unpriced,
        blocked_purchases=frozenset() if performance_only else blocked_purchase_ids(snapshot.economy.graph),
        baseline_instances=() if baseline is None else baseline.instances,
        availability=availability,
        capacity_limits=() if performance_only else _capacity_limits(snapshot.economy.graph),
    )
    item_map = {row.item_id: row for row in catalog.items}
    excluded_from_categories = {
        row.item_id
        for row in catalog.items
        if set(row.filter_category_ids).intersection(constraints.excluded_category_ids)
    }
    excluded_items = tuple(sorted(set(constraints.excluded_item_ids) | excluded_from_categories))
    if set(constraints.required_item_ids).intersection(excluded_items):
        raise data_error("loadout_required_excluded_conflict", "同一物品不能同时是必选项和排除项。")
    root_categories = set(item_map[root_item_id].filter_category_ids)
    candidate_items = {row.item_id for row in model.candidates if row.available and row.item_id not in excluded_items}
    category_groups = tuple(
        tuple(sorted(item_id for item_id in candidate_items if category_id in item_map[item_id].filter_category_ids))
        for category_id in constraints.required_category_ids
        if category_id not in root_categories
    )
    minimum_ergonomics = maximum_ergonomics = minimum_recoil = maximum_recoil = None
    for row in constraints.attribute_constraints:
        if row.name == "ergonomics":
            minimum_ergonomics = row.minimum_milli
            maximum_ergonomics = row.maximum_milli
        elif row.name == "recoil":
            minimum_recoil = row.minimum_milli
            maximum_recoil = row.maximum_milli
        else:
            raise data_error(
                "loadout_attribute_unsupported",
                "当前求解器不支持该属性约束。",
                attribute=row.name,
            )
    solver_constraints = ProductionSolveConstraints(
        budget_max_rub=constraints.budget_max_rub,
        minimum_ergonomics_milli=minimum_ergonomics,
        maximum_ergonomics_milli=maximum_ergonomics,
        minimum_recoil_percentage_milli=minimum_recoil,
        maximum_recoil_percentage_milli=maximum_recoil,
        required_item_ids=constraints.required_item_ids,
        excluded_item_ids=excluded_items,
        locked_paths=locked_paths,
        locked_subtree_paths=locked_subtree_paths,
        flea_resale_item_limit=flea_resale_item_limit,
        allow_unpriced=constraints.allow_unpriced,
        allow_joint_preset=allow_joint_preset,
    )
    return ProjectedProductionModel(model, solver_constraints, category_groups)


def materialize_solver_solution(
    specification: PresetSpec,
    snapshot: FrozenLoadoutSnapshot,
    solution: Mapping[str, object],
    *,
    baseline: ProductionBaseline | None,
    source: str = "optimize",
) -> MaterializedLoadout:
    item_map = {row.item_id: row for row in snapshot.catalog.projection.items}
    root = item_map[specification.root_item_id]
    selections = tuple(sorted(_sequence(solution.get("selections"), "selections"), key=_selection_key))
    edges: list[InstallationEdge] = []
    for row in selections:
        path = _text(row.get("path"), "path")
        item_id = _text(row.get("itemId"), "itemId")
        item = item_map[item_id]
        parent_path, separator, slot_id = path.rpartition("/")
        if not separator or not parent_path or not slot_id:
            raise ValueError("selection path is invalid")
        edges.append(InstallationEdge(parent_path, path, slot_id, item_id, 0, item.attributes))
    tree = build_installation_tree(
        specification.root_item_id,
        tuple(edges),
        root_ref="root",
        root_attributes=root.attributes,
    )
    selection_by_item = {_text(row.get("itemId"), "itemId"): row for row in selections}
    if len(selection_by_item) != len(selections):
        raise ValueError("final tree item IDs must be unique")
    instance_by_item = {row.item_id: row for row in tree.instances}
    batches, references, proofs, batch_records, unpriced_routes = _materialize_batches(
        snapshot,
        solution,
        selections,
        instance_by_item,
        baseline=baseline,
    )
    declared_net = optional_signed_integer(solution.get("netCostRUB"), "netCostRUB")
    removed_recovery = integer(solution.get("removedRecoveryNetRUB"), "removedRecoveryNetRUB")
    known_net = optional_signed_integer(solution.get("knownNetCostRUB"), "knownNetCostRUB")
    actual_cost = declared_net if declared_net is not None else known_net
    if actual_cost is None:
        raise ValueError("solver omitted both complete and known incremental costs")
    if unpriced_routes:
        if (
            not specification.constraints.allow_unpriced
            or declared_net is not None
            or solution.get("purchaseCostRUB") is not None
        ):
            raise ValueError("invalid unpriced purchase")
        known_purchase = sum(row.net_cost_rub for row in batches)
        if (
            known_purchase != solution.get("knownPurchaseCostRUB")
            or known_net != known_purchase - removed_recovery
            or len(unpriced_routes) != solution.get("unpricedBatchCount")
        ):
            raise ValueError("unpriced ledger mismatch")
    elif declared_net is None:
        raise ValueError("priced ledger requires a total")
    if declared_net is not None and declared_net != sum(row.net_cost_rub for row in batches) - removed_recovery:
        raise ValueError("solver net cost does not match the materialized incremental ledger")
    reference_by_path = {row.path: row for row in references}
    nodes = _node_records(tree, reference_by_path)
    retained_baseline_paths: list[str] = []
    retained_tree_paths: list[str] = []
    for row in selections:
        reused = row.get("reuseInstanceId")
        if reused is None:
            continue
        instance_id = _text(reused, "reuseInstanceId")
        if baseline is None:
            raise ValueError("full solution cannot retain a baseline instance")
        retained_baseline_paths.append(baseline.path_by_instance_id[instance_id])
        retained_tree_paths.append(instance_by_item[_text(row.get("itemId"), "itemId")].path)
    storage = _storage(
        source,
        _text(solution.get("solutionId"), "solutionId"),
        tree,
        specification.constraints.budget_max_rub,
        max(actual_cost, 0),
        batch_records,
        nodes,
    )
    summary = tree_summary(tree, actual_cost)
    if unpriced_routes:
        summary.update(
            actualCostRUB=None,
            knownActualCostRUB=known_net,
            unpricedBatchCount=len(unpriced_routes),
            display={"nodes": storage["nodes"], "procurementBatches": storage["procurementBatches"]},
        )
    return MaterializedLoadout(
        tree,
        batches,
        references,
        proofs,
        batch_records,
        nodes,
        storage,
        summary,
        tuple(sorted(retained_baseline_paths)),
        tuple(sorted(retained_tree_paths)),
        unpriced_routes,
    )


def materialize_fixed_tree(
    snapshot: FrozenLoadoutSnapshot,
    tree: InstallationTree,
    *,
    source: str,
    solution_id: str,
    budget_max_rub: int | None,
    parent_result_id: str | None = None,
    allow_violation_save: bool = False,
    include_root: bool = False,
) -> MaterializedLoadout:
    selections: list[dict[str, object]] = []
    for instance in sorted(tree.instances, key=lambda row: row.path):
        if instance.parent_path is None and not include_root:
            continue
        projection = snapshot.economy.project_item(instance.item_id, 1)
        route = selected_complete_route(projection.player)
        if route is None or projection.player.optimality != "proven" or route.cost_rub is None:
            raise data_error(
                "loadout_procurement_unavailable",
                "固定树包含无法在当前 context 中完整定价的物品。",
                itemId=instance.item_id,
                path=instance.path,
            )
        selections.append(
            {
                "path": instance.path,
                "itemId": instance.item_id,
                "procurementBatchId": f"route-batch:{route.route_id}",
                "suppliedInstanceId": f"route-instance:{instance.item_id}:{route.route_id}",
                "routeId": route.route_id,
            }
        )
    batches: list[ProcurementBatch] = []
    references: list[ProcurementNodeReference] = []
    proofs: list[FixedBatchProof] = []
    records: list[ProcurementBatchRecord] = []
    by_batch: dict[str, list[dict[str, object]]] = {}
    for row in selections:
        by_batch.setdefault(cast(str, row["procurementBatchId"]), []).append(row)
    for batch_id, rows in sorted(by_batch.items()):
        item_ids = {cast(str, row["itemId"]) for row in rows}
        route_ids = {cast(str, row["routeId"]) for row in rows}
        if len(item_ids) != 1 or len(route_ids) != 1:
            raise ValueError("fixed route batch scope is invalid")
        item_id, route_id = next(iter(item_ids)), next(iter(route_ids))
        projection = snapshot.economy.project_item(item_id, len(rows))
        route = selected_route(projection.player, route_id)
        if route.cost_rub is None or projection.player.optimality != "proven":
            raise ValueError("fixed route proof is incomplete")
        batch = ProcurementBatch(batch_id, "route", item_id, route.cost_rub, 0, route.cost_rub, ())
        batches.append(batch)
        proof_complete = route.complete and route.available
        proofs.append(
            FixedBatchProof(
                batch_id,
                snapshot.context_identity,
                proof_complete,
                route.capacity_usage,
                proof_complete,
                projection,
                route_id,
            )
        )
        evidence = {
            "routeId": route_id,
            "contextIdentity": snapshot.context_identity,
            "capacityUsage": [
                {"capacityId": capacity_id, "units": units} for capacity_id, units in route.capacity_usage
            ],
            "complete": proof_complete,
        }
        records.append(ProcurementBatchRecord(batch_id, "route", len(rows), route.cost_rub, 0, evidence))
        for row in rows:
            references.append(
                ProcurementNodeReference(
                    cast(str, row["path"]),
                    item_id,
                    cast(str, row["suppliedInstanceId"]),
                    batch_id,
                )
            )
    reference_by_path = {row.path: row for row in references}
    nodes = _node_records(tree, reference_by_path)
    cost = sum(row.net_cost_rub for row in batches)
    storage = _storage(
        source,
        solution_id,
        tree,
        budget_max_rub,
        cost,
        tuple(records),
        nodes,
        parent_result_id=parent_result_id,
        allow_violation_save=allow_violation_save,
    )
    summary = tree_summary(tree, cost)
    if include_root:
        storage["rootProcurementPolicy"] = "include"
        summary["rootProcurementPolicy"] = "include"
    return MaterializedLoadout(
        tree,
        tuple(batches),
        tuple(references),
        tuple(proofs),
        tuple(records),
        nodes,
        storage,
        summary,
        (),
        (),
    )


def build_tree_from_records(
    snapshot: FrozenLoadoutSnapshot,
    root_item_id: str,
    nodes: tuple[LoadoutNodeRecord, ...],
) -> InstallationTree:
    if not nodes:
        raise ValueError("loadout tree has no nodes")
    by_instance = {row.instance_id: row for row in nodes}
    roots = tuple(row for row in nodes if row.parent_instance_id is None)
    if len(roots) != 1 or roots[0].item_id != root_item_id:
        raise ValueError("loadout tree root is invalid")
    item_map = {row.item_id: row for row in snapshot.catalog.projection.items}
    edges: list[InstallationEdge] = []
    for row in nodes:
        if row.parent_instance_id is None:
            continue
        parent = by_instance.get(row.parent_instance_id)
        if parent is None or row.slot_id is None:
            raise ValueError("loadout tree parent is invalid")
        edges.append(
            InstallationEdge(
                parent.path_key,
                row.path_key,
                row.slot_id,
                row.item_id,
                row.occurrence,
                item_map[row.item_id].attributes,
            )
        )
    tree = build_installation_tree(
        root_item_id,
        tuple(edges),
        root_ref=roots[0].path_key,
        root_attributes=item_map[root_item_id].attributes,
    )
    declared = tuple(sorted((row.path_key, row.item_id, row.occurrence) for row in nodes))
    rebuilt = tuple(sorted((row.path, row.item_id, row.occurrence) for row in tree.instances))
    if declared != rebuilt:
        raise ValueError("loadout durable paths do not match the canonical tree")
    return tree


def recovery_allocations(
    baseline: ProductionBaseline,
    removed_instance_ids: tuple[str, ...],
    *,
    flea_resale_item_limit: int,
) -> tuple[PresetRecoveryAllocation, ...]:
    removed = tuple(baseline.recovery_by_instance_id[value] for value in removed_instance_ids)
    allocation = allocate_removed_recovery(removed, flea_resale_item_limit=flea_resale_item_limit)
    return tuple(
        PresetRecoveryAllocation(
            row.instance_id,
            row.path,
            row.source,
            row.recovery_rub,
            row.advantage_rub,
            row.reason,
        )
        for row in allocation.allocations
    )


def attribute_bounds(constraints: LoadoutConstraints) -> tuple[AttributeBound, ...]:
    return tuple(
        AttributeBound(row.name, row.minimum_milli, row.maximum_milli) for row in constraints.attribute_constraints
    )


def application_diagnostics(
    diagnostics: tuple[RevalidationDiagnostic, ...],
) -> tuple[ApplicationDiagnostic, ...]:
    return tuple(
        ApplicationDiagnostic(
            row.code,
            FrozenJsonObject.from_mapping(
                {
                    "paths": list(row.paths),
                    "itemIds": list(row.item_ids),
                    "relatedIds": list(row.related_ids),
                }
            ),
        )
        for row in diagnostics
    )


def selected_complete_route(selection: RouteSelection) -> RouteCandidate | None:
    routes = (selection.best, *selection.alternatives)
    return next((row for row in routes if row.available and row.complete and row.cost_rub is not None), None)


def selected_route(selection: RouteSelection, route_id: str) -> RouteCandidate:
    matches = tuple(
        row for row in (selection.best, *selection.alternatives, *selection.diagnostics) if row.route_id == route_id
    )
    if len(matches) != 1:
        raise ValueError("selected route is absent from the frozen frontier")
    return matches[0]


def proof_payload(
    status: str,
    best_bound: int | None,
    all_stages_optimal: bool,
    candidate_complete: bool,
    procurement_complete: bool,
) -> dict[str, object]:
    return {
        "status": status,
        "bestBoundMicro": best_bound,
        "allStagesOptimal": all_stages_optimal,
        "candidateComplete": candidate_complete,
        "procurementComplete": procurement_complete,
    }


def tree_summary(tree: InstallationTree, actual_cost_rub: int | None) -> dict[str, object]:
    return {
        "rootItemId": tree.root_item_id,
        "solutionId": tree.solution_id,
        "items": [
            {"path": row.path, "itemId": row.item_id, "slotId": row.slot_id}
            for row in sorted(tree.instances, key=lambda value: value.path)
        ],
        "attributes": {name: value for name, value in tree.attributes.values},
        "attributeScale": tree.attributes.scale,
        "actualCostRUB": actual_cost_rub,
    }


def mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{field} must be an object")
    return cast(Mapping[str, object], value)


def strings(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(row, str) for row in value):
        raise ValueError(f"{field} must be a string list")
    return tuple(cast(list[str], value))


def integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def optional_integer(value: object, field: str) -> int | None:
    return None if value is None else integer(value, field)


def optional_signed_integer(value: object, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value


def _materialize_batches(
    snapshot: FrozenLoadoutSnapshot,
    solution: Mapping[str, object],
    selections: tuple[Mapping[str, object], ...],
    instance_by_item: Mapping[str, InstallationInstance],
    *,
    baseline: ProductionBaseline | None,
) -> tuple[
    tuple[ProcurementBatch, ...],
    tuple[ProcurementNodeReference, ...],
    tuple[FixedBatchProof, ...],
    tuple[ProcurementBatchRecord, ...],
    tuple[tuple[str, str], ...],
]:
    unpriced_routes: list[tuple[str, str]] = []
    batches: list[ProcurementBatch] = []
    references: list[ProcurementNodeReference] = []
    proofs: list[FixedBatchProof] = []
    records: list[ProcurementBatchRecord] = []
    batch_rows = tuple(sorted(_sequence(solution.get("procurementBatches"), "procurementBatches"), key=_batch_row_key))
    for batch_row in batch_rows:
        batch_id = _text(batch_row.get("batchId"), "batchId")
        source_kind = _text(batch_row.get("sourceKind"), "sourceKind")
        source_id = _text(batch_row.get("sourceId"), "sourceId")
        supplied = tuple(row for row in selections if row.get("procurementBatchId") == batch_id)
        if not supplied:
            raise ValueError("procurement batch is unreferenced")
        cost = optional_integer(batch_row.get("costRUB"), "costRUB")
        usage = _capacity_usage(batch_row.get("capacityUsage"))
        if cost is None:
            if source_kind != "route" or len(supplied) != 1 or batch_id != f"route-batch:{source_id}":
                raise ValueError("invalid unpriced route")
            unit = supplied[0]
            key = _text(unit.get("itemId"), "itemId")
            projection = snapshot.economy.project_item(key, 1)
            route = selected_route(projection.player, source_id)
            supply = f"route-instance:{key}:{source_id}"
            if (
                not route.available
                or route.complete
                or route.cost_rub is not None
                or route.capacity_usage != usage
                or unit.get("suppliedInstanceId") != supply
                or unit.get("procurementChoiceId") != f"route-choice:{source_id}"
                or batch_row.get("complete") is not False
                or batch_row.get("missingPriceReason") != ",".join(route.missing_reasons or ("route_price_missing",))
            ):
                raise ValueError("unpriced route differs from frozen evidence")
            unpriced_routes.append((batch_id, key))
            proofs.append(
                FixedBatchProof(batch_id, snapshot.context_identity, False, usage, True, projection, source_id)
            )
            references.append(ProcurementNodeReference(instance_by_item[key].path, key, supply, batch_id))
            continue
        if source_kind == "route":
            item_ids = {_text(row.get("itemId"), "itemId") for row in supplied}
            if len(item_ids) != 1:
                raise ValueError("route batch must supply one item identity")
            item_id = next(iter(item_ids))
            projection = snapshot.economy.project_item(item_id, len(supplied))
            route = selected_route(projection.player, source_id)
            if route.cost_rub != cost or route.capacity_usage != usage:
                raise ValueError("solver route batch differs from the frozen route")
            proof_complete = projection.player.optimality == "proven" and route.complete and route.available
            batch = ProcurementBatch(batch_id, "route", item_id, cost, 0, cost, ())
            proof = FixedBatchProof(
                batch_id,
                snapshot.context_identity,
                proof_complete,
                usage,
                proof_complete,
                projection,
                source_id,
            )
            evidence: dict[str, object] = {
                "routeId": source_id,
                "contextIdentity": snapshot.context_identity,
                "capacityUsage": [{"capacityId": key, "units": value} for key, value in usage],
                "complete": proof_complete,
            }
            gross, recovery = cost, 0
        elif source_kind == "default_preset":
            if baseline is None or source_id != baseline.hydrated.preset_id or baseline.direct_purchase_rub is None:
                raise ValueError("solver preset batch is not bound to the frozen default preset")
            if usage != baseline.direct_capacity_usage:
                raise ValueError("solver preset capacity differs from the frozen direct route")
            gross = baseline.direct_purchase_rub
            recovery = gross - cost
            if recovery < 0:
                raise ValueError("preset batch net exceeds its direct purchase cost")
            warnings = ("preset_recovery_exceeds_purchase",) if recovery > gross else ()
            batch = ProcurementBatch(
                batch_id,
                "default_preset",
                source_id,
                gross,
                recovery,
                max(gross - recovery, 0),
                warnings,
            )
            proof = FixedBatchProof(
                batch_id,
                snapshot.context_identity,
                baseline.direct_proof_complete,
                usage,
                baseline.direct_proof_complete,
            )
            evidence = {
                "presetId": source_id,
                "directRouteId": baseline.direct_route_id,
                "contextIdentity": snapshot.context_identity,
                "eligibleRecoveryRUB": recovery,
                "capacityUsage": [{"capacityId": key, "units": value} for key, value in usage],
                "complete": baseline.direct_proof_complete,
            }
        else:
            raise ValueError("unsupported procurement source kind")
        batches.append(batch)
        proofs.append(proof)
        records.append(ProcurementBatchRecord(batch_id, source_kind, len(supplied), gross, recovery, evidence))
        for row in supplied:
            item_id = _text(row.get("itemId"), "itemId")
            instance = instance_by_item[item_id]
            references.append(
                ProcurementNodeReference(
                    instance.path,
                    item_id,
                    _text(row.get("suppliedInstanceId"), "suppliedInstanceId"),
                    batch_id,
                )
            )
    purchased = tuple(row for row in selections if row.get("reuseInstanceId") is None)
    if len(references) != len(purchased):
        raise ValueError("every purchased attachment requires one procurement reference")
    return (
        tuple(sorted(batches, key=lambda row: row.batch_id)),
        tuple(sorted(references, key=lambda row: row.path)),
        tuple(sorted(proofs, key=lambda row: row.batch_id)),
        tuple(sorted(records, key=lambda row: row.batch_id)),
        tuple(unpriced_routes),
    )


def _node_records(
    tree: InstallationTree,
    reference_by_path: Mapping[str, ProcurementNodeReference],
) -> tuple[LoadoutNodeRecord, ...]:
    by_path = {row.path: row for row in tree.instances}
    return tuple(
        sorted(
            (
                LoadoutNodeRecord(
                    row.instance_id,
                    row.item_id,
                    row.path,
                    row.occurrence,
                    None if row.parent_path is None else by_path[row.parent_path].instance_id,
                    row.slot_id,
                    None if row.path not in reference_by_path else reference_by_path[row.path].procurement_batch_id,
                )
                for row in tree.instances
            ),
            key=lambda row: (row.path_key, row.instance_id),
        )
    )


def _storage(
    source: str,
    solution_id: str,
    tree: InstallationTree,
    budget_max_rub: int | None,
    actual_cost_rub: int,
    batches: tuple[ProcurementBatchRecord, ...],
    nodes: tuple[LoadoutNodeRecord, ...],
    *,
    parent_result_id: str | None = None,
    allow_violation_save: bool = False,
) -> dict[str, object]:
    return {
        "source": source,
        "solutionId": solution_id,
        "structureId": tree.solution_id,
        "budgetMaxRUB": budget_max_rub,
        "actualCostRUB": actual_cost_rub,
        "completeTree": True,
        "allowViolationSave": allow_violation_save,
        "parentResultId": parent_result_id,
        "procurementBatches": [
            {
                "batchId": row.batch_id,
                "sourceKind": row.source_kind,
                "quantity": row.quantity,
                "grossCostRUB": row.gross_cost_rub,
                "recoveryRUB": row.recovery_rub,
                "evidence": dict(row.evidence),
            }
            for row in batches
        ],
        "nodes": [
            {
                "instanceId": row.instance_id,
                "itemId": row.item_id,
                "pathKey": row.path_key,
                "occurrence": row.occurrence,
                "parentInstanceId": row.parent_instance_id,
                "slotId": row.slot_id,
                "procurementBatchId": row.procurement_batch_id,
            }
            for row in nodes
        ],
    }


def _solver_paths(hydrated: HydratedPreset) -> dict[str, str]:
    roots = tuple(row for row in hydrated.nodes if row.parent_path is None)
    if len(roots) != 1:
        raise ValueError("hydrated preset has no unique root")
    result = {roots[0].instance_path: "root"}
    pending = {row.instance_path: row for row in hydrated.nodes if row.parent_path is not None}
    while pending:
        progressed = False
        for path, node in tuple(sorted(pending.items())):
            if node.parent_path not in result or node.slot_id is None:
                continue
            solver_path = f"{result[node.parent_path]}/{node.slot_id}"
            if solver_path in result.values():
                raise ValueError("default preset contains duplicate solver paths")
            result[path] = solver_path
            pending.pop(path)
            progressed = True
        if not progressed:
            raise ValueError("hydrated preset paths are disconnected")
    return result


def _flea_recovery(
    snapshot: FrozenLoadoutSnapshot,
    item_id: str,
    specification: PresetSpec,
    *,
    catalog_base: int | None = None,
) -> tuple[int | None, int | None, bool, str | None]:
    if specification.recovery.flea_resale_item_limit == 0:
        return None, None, False, "flea_limit_zero"
    quote = next((row for row in snapshot.economy.graph.flea_quotes if row.item_id == item_id), None)
    if quote is None:
        return None, None, False, "flea_quote_missing"
    if quote.no_flea:
        return None, None, False, "no_flea"
    if quote.missing_reason == "flea_disabled":
        return None, None, False, "flea_disabled"
    if specification.recovery.flea_price_basis is FleaPriceBasis.LATEST_MARKET:
        gross = quote.last_low_price_rub
        if gross is None or gross <= 0:
            return None, None, False, "latest_market_missing"
        reason = None
    else:
        gross, reason = _robust_24h_mean(snapshot, item_id)
    if gross is None:
        return None, None, False, reason
    fee_rows = snapshot.economy.project_fee_evidence(item_id, count=1)
    exact = next(
        (
            row
            for row in fee_rows
            if row.sell_price_rub == gross and row.fee_rub is not None and row.missing_reason is None
        ),
        None,
    )
    policy = specification.recovery
    fee: int | None
    if exact is not None and exact.fee_rub is not None:
        discount = flea_fee_discount(policy.intelligence_center_level, policy.hideout_management_level)
        fee = int((Decimal(exact.fee_rub) * (1 - discount)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    else:
        base = next(
            (row.base_price_rub for row in fee_rows if row.base_price_rub is not None and row.formula_version == 1),
            catalog_base,
        )
        if base is None:
            return gross, None, False, "flea_fee_evidence_missing"
        fee = calculate_flea_fee(
            base,
            gross,
            intelligence_center_level=policy.intelligence_center_level,
            hideout_management_level=policy.hideout_management_level,
        ).fee_rub
    if fee is None or fee > gross:
        return gross, None, False, "flea_fee_unavailable"
    return gross, fee, True, None


def _robust_24h_mean(snapshot: FrozenLoadoutSnapshot, item_id: str) -> tuple[int | None, str | None]:
    try:
        as_of = _utc(snapshot.source_fetched_at)
    except ValueError:
        return None, "flea_snapshot_time_invalid"
    start = as_of - timedelta(hours=24)
    samples: list[tuple[datetime, int, int | None, int]] = []
    for index, row in enumerate(snapshot.economy.evidence.item_history(item_id, start.isoformat())):
        if row.item_id != item_id or row.source != "flea" or row.unit_price_rub is None or row.unit_price_rub <= 0:
            continue
        try:
            observed = _utc(row.observed_at)
        except ValueError:
            continue
        if start <= observed <= as_of:
            samples.append((observed, row.unit_price_rub, row.offer_count, index))
    samples.sort(key=lambda row: (row[0], row[1], row[3]))
    if not samples:
        return None, "robust_24h_samples_missing"
    prices = [Decimal(row[1]) for row in samples]
    midpoint = Decimal(str(median(prices)))
    deviations = [abs(value - midpoint) for value in prices]
    mad = Decimal(str(median(deviations)))
    positive_depths = [row[2] for row in samples if row[2] is not None and row[2] > 0]
    depth_median = Decimal(str(median(positive_depths))) if positive_depths else Decimal(0)
    candidates: list[bool] = []
    for _observed, price, offer_count, _index in samples:
        deviation = abs(Decimal(price) - midpoint)
        if mad > 0:
            price_outlier = Decimal("0.6745") * deviation / mad > Decimal("3.5")
        else:
            price_outlier = deviation > max(midpoint * Decimal("0.25"), Decimal(1))
        thin = depth_median > 0 and offer_count is not None and Decimal(offer_count) < depth_median * Decimal("0.70")
        candidates.append(len(samples) >= 5 and price_outlier and thin)
    retained = [
        row
        for index, row in enumerate(samples)
        if not (
            candidates[index]
            and (index == 0 or not candidates[index - 1])
            and (index == len(candidates) - 1 or not candidates[index + 1])
        )
    ]
    coverage = sum(row[2] is not None and row[2] >= 0 for row in samples) / len(samples)
    removed_ratio = (len(samples) - len(retained)) / len(samples)
    if len(retained) < 8:
        return None, "robust_24h_retained_samples_low"
    if as_of - retained[-1][0] > timedelta(hours=4):
        return None, "robust_24h_latest_sample_stale"
    if removed_ratio > 0.30:
        return None, "robust_24h_outlier_ratio_high"
    if coverage < 0.70:
        return None, "robust_24h_depth_coverage_low"
    mean = sum((Decimal(row[1]) for row in retained), Decimal(0)) / Decimal(len(retained))
    return int(mean.quantize(Decimal(1), rounding=ROUND_HALF_UP)), None


def _with_joint_preset_choices(
    procurement: tuple[ProjectedItemProcurement, ...],
    baseline: ProductionBaseline,
) -> tuple[ProjectedItemProcurement, ...]:
    if not baseline.direct_proof_complete or baseline.direct_purchase_rub is None:
        return procurement
    supply = baseline.instances
    if len(supply) > _MAX_JOINT_PRESET_INSTANCES:
        raise data_error(
            "loadout_joint_preset_instance_limit",
            "默认预设实例数超过 sensitivity 联合采购的精确枚举边界。",
            maximum=_MAX_JOINT_PRESET_INSTANCES,
        )
    choices_by_item: dict[str, list[ProcurementChoice]] = {}
    for count in range(1, len(supply) + 1):
        for selected in combinations(supply, count):
            selected_ids = {row.instance_id for row in selected}
            recovery = sum(row.trader_recovery_rub or 0 for row in supply if row.instance_id not in selected_ids)
            net = max(baseline.direct_purchase_rub - recovery, 0)
            subset_id = _digest(tuple(sorted(selected_ids)))[:16]
            batch_id = f"preset-batch:{baseline.hydrated.preset_id}:{subset_id}"
            for instance in selected:
                choices_by_item.setdefault(instance.item_id, []).append(
                    ProcurementChoice(
                        f"preset-choice:{subset_id}:{instance.instance_id}",
                        batch_id,
                        ProcurementSourceKind.DEFAULT_PRESET,
                        baseline.hydrated.preset_id,
                        instance.instance_id,
                        net,
                        tuple(CapacityUse(key, value) for key, value in baseline.direct_capacity_usage),
                        sensitivity_only=True,
                    )
                )
    projected = tuple(
        replace(row, choices=tuple((*row.choices, *choices_by_item.get(row.item_id, ())))) for row in procurement
    )
    return _prune_equivalent_preset_batches(projected)


def _prune_equivalent_preset_batches(
    procurement: tuple[ProjectedItemProcurement, ...],
) -> tuple[ProjectedItemProcurement, ...]:
    """Drop same-cost preset subsets when one batch supplies every peer instance."""
    batches: dict[str, list[ProcurementChoice]] = {}
    for row in procurement:
        for choice in row.choices:
            if choice.source_kind is ProcurementSourceKind.DEFAULT_PRESET:
                batches.setdefault(choice.batch_id, []).append(choice)
    grouped: dict[tuple[object, ...], list[tuple[str, frozenset[str]]]] = {}
    for batch_id, choices in batches.items():
        first = choices[0]
        key = (
            first.source_id,
            first.batch_cost_rub,
            tuple((row.capacity_id, row.units) for row in first.capacity_usage),
        )
        grouped.setdefault(key, []).append((batch_id, frozenset(choice.supplied_instance_id for choice in choices)))
    removed: set[str] = set()
    for rows in grouped.values():
        largest = max(rows, key=lambda row: (len(row[1]), row[0]))
        if all(coverage <= largest[1] for _, coverage in rows):
            removed.update(batch_id for batch_id, _ in rows if batch_id != largest[0])
    if not removed:
        return procurement
    return tuple(
        replace(row, choices=tuple(choice for choice in row.choices if choice.batch_id not in removed))
        for row in procurement
    )


def _reachable_item_ids(catalog: LoadoutCatalogProjection, root_item_id: str) -> set[str]:
    item_map = {row.item_id: row for row in catalog.items}
    if root_item_id not in item_map:
        raise data_error("loadout_root_item_missing", "根物品不在当前 Catalog 中。")
    if not item_map[root_item_id].is_weapon_root:
        raise data_error("loadout_root_not_weapon", "根物品必须具有 gun 或 weapon 类型且至少有一个槽位。")
    reachable: set[str] = set()
    pending = [root_item_id]
    while pending:
        item_id = pending.pop()
        if item_id in reachable:
            continue
        reachable.add(item_id)
        for slot in item_map[item_id].slots:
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
    for trader in graph.trader_cash_offers:
        if trader.buy_limit is not None:
            limits[trader.route_id] = trader.buy_limit
    for barter in graph.barters:
        if barter.buy_limit is not None:
            limits[barter.route_id] = barter.buy_limit
    return tuple(CapacityLimit(key, value) for key, value in sorted(limits.items()))


def _selection_routes(selection: RouteSelection) -> tuple[RouteCandidate, ...]:
    return (selection.best, *selection.alternatives, *selection.diagnostics)


def _selection_available(selection: RouteSelection) -> bool:
    return any(row.available for row in _selection_routes(selection))


def _capacity_usage(value: object) -> tuple[tuple[str, int], ...]:
    result = tuple(
        sorted(
            (
                _text(row.get("capacityId"), "capacityId"),
                integer(row.get("units"), "units"),
            )
            for row in _sequence(value, "capacityUsage")
        )
    )
    if len({key for key, _ in result}) != len(result):
        raise ValueError("capacity IDs must be unique")
    return result


def _sequence(value: object, field: str) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")
    result: list[Mapping[str, object]] = []
    for row in value:
        if not isinstance(row, Mapping) or not all(isinstance(key, str) for key in row):
            raise ValueError(f"{field} rows must be objects")
        result.append(cast(Mapping[str, object], row))
    return tuple(result)


def _selection_key(value: Mapping[str, object]) -> tuple[int, str]:
    path = _text(value.get("path"), "path")
    return path.count("/"), path


def _batch_row_key(value: Mapping[str, object]) -> str:
    return _text(value.get("batchId"), "batchId")


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be trimmed nonempty text")
    return value


def _digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include timezone")
    return parsed.astimezone(UTC)


__all__ = [
    "MaterializedLoadout",
    "ProductionBaseline",
    "ProjectedProductionModel",
    "application_diagnostics",
    "attribute_bounds",
    "build_production_baseline",
    "build_tree_from_records",
    "integer",
    "mapping",
    "materialize_fixed_tree",
    "materialize_solver_solution",
    "optional_integer",
    "optional_signed_integer",
    "project_production_model",
    "proof_payload",
    "recovery_allocations",
    "selected_complete_route",
    "selected_route",
    "strings",
    "tree_summary",
]
