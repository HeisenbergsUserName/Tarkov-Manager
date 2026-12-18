"""Unified fail-closed validation of a fixed tree and procurement ledger."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .economy import RouteCandidate
from .economy_repository import ComputationContext
from .loadout_economy import ItemRouteProjection, LoadoutEconomyProjection
from .loadout_procurement import ProcurementBatch, ProcurementNodeReference
from .loadout_tree import MAX_SCALED_INTEGER, InstallationTree, ScaledAttributes
from .loadout_validation import LoadoutCatalogProjection, ValidationDiagnostic, validate_loadout_tree


class RevalidationInputError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class BudgetBasis(StrEnum):
    FULL = "full"
    INCREMENTAL = "incremental"


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise RevalidationInputError("stable_id_invalid", f"{field} must be a trimmed nonempty string")
    return value


def _integer(value: object, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= MAX_SCALED_INTEGER:
        raise RevalidationInputError("integer_invalid", f"{field} is outside its supported integer range")
    return value


@dataclass(frozen=True, slots=True)
class AttributeBound:
    name: str
    minimum: int | None = None
    maximum: int | None = None
    scale: int = 1000

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _stable(self.name, "attribute name"))
        _integer(self.scale, "attribute scale", minimum=1)
        if self.minimum is None and self.maximum is None:
            raise RevalidationInputError("attribute_bound_empty", "a bound requires a minimum or maximum")
        if self.minimum is not None:
            _integer(self.minimum, "attribute minimum", minimum=-MAX_SCALED_INTEGER)
        if self.maximum is not None:
            _integer(self.maximum, "attribute maximum", minimum=-MAX_SCALED_INTEGER)
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise RevalidationInputError("attribute_bound_inverted", "minimum cannot exceed maximum")


@dataclass(frozen=True, slots=True)
class FixedBatchProof:
    """Context-bound proof accompanying one unique procurement batch."""

    batch_id: str
    context_identity: str
    procurement_proof_complete: bool
    capacity_usage: tuple[tuple[str, int], ...]
    capacity_usage_complete: bool
    route_projection: ItemRouteProjection | None = None
    route_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "batch_id", _stable(self.batch_id, "batch ID"))
        object.__setattr__(self, "context_identity", _stable(self.context_identity, "context identity"))
        if not isinstance(self.procurement_proof_complete, bool) or not isinstance(self.capacity_usage_complete, bool):
            raise RevalidationInputError("proof_flag_invalid", "proof completeness flags must be booleans")
        usage = tuple(sorted(self.capacity_usage))
        if len({row[0] for row in usage}) != len(usage):
            raise RevalidationInputError("capacity_usage_duplicate", "capacity IDs must be unique within a batch")
        for capacity_id, amount in usage:
            _stable(capacity_id, "capacity ID")
            _integer(amount, "capacity usage", minimum=1)
        object.__setattr__(self, "capacity_usage", usage)
        if (self.route_projection is None) != (self.route_id is None):
            raise RevalidationInputError("route_proof_incomplete", "route projection and route ID must appear together")
        if self.route_projection is not None and not isinstance(self.route_projection, ItemRouteProjection):
            raise RevalidationInputError("route_projection_invalid", "route projection has the wrong type")
        if self.route_id is not None:
            object.__setattr__(self, "route_id", _stable(self.route_id, "route ID"))


@dataclass(frozen=True, slots=True)
class IncrementalBudgetFacts:
    baseline_identity: str
    recovery_quote_set_identity: str
    kept_paths: tuple[str, ...]
    removed_instance_ids: tuple[str, ...]
    removed_recovery_net_rub: int
    complete: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "baseline_identity", _stable(self.baseline_identity, "baseline identity"))
        object.__setattr__(
            self,
            "recovery_quote_set_identity",
            _stable(self.recovery_quote_set_identity, "recovery quote-set identity"),
        )
        kept = tuple(sorted(_stable(row, "kept path") for row in self.kept_paths))
        removed = tuple(sorted(_stable(row, "removed instance ID") for row in self.removed_instance_ids))
        if len(set(kept)) != len(kept) or len(set(removed)) != len(removed):
            raise RevalidationInputError("incremental_identity_duplicate", "incremental identities must be unique")
        _integer(self.removed_recovery_net_rub, "removed recovery")
        if not isinstance(self.complete, bool):
            raise RevalidationInputError("incremental_complete_invalid", "complete must be boolean")
        object.__setattr__(self, "kept_paths", kept)
        object.__setattr__(self, "removed_instance_ids", removed)


@dataclass(frozen=True, slots=True)
class LoadoutRevalidationRequest:
    tree: InstallationTree
    catalog: LoadoutCatalogProjection
    economy: LoadoutEconomyProjection
    source_context: ComputationContext
    target_context: ComputationContext
    budget_basis: BudgetBasis
    batches: tuple[ProcurementBatch, ...]
    node_references: tuple[ProcurementNodeReference, ...]
    batch_proofs: tuple[FixedBatchProof, ...]
    budget_max_rub: int | None = None
    attribute_bounds: tuple[AttributeBound, ...] = ()
    incremental: IncrementalBudgetFacts | None = None
    include_root: bool = False
    unpriced_routes: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.tree, InstallationTree):
            raise RevalidationInputError("tree_invalid", "tree has the wrong type")
        if not isinstance(self.catalog, LoadoutCatalogProjection):
            raise RevalidationInputError("catalog_projection_invalid", "catalog has the wrong type")
        if not isinstance(self.economy, LoadoutEconomyProjection):
            raise RevalidationInputError("economy_projection_invalid", "economy has the wrong type")
        if not isinstance(self.source_context, ComputationContext) or not isinstance(
            self.target_context, ComputationContext
        ):
            raise RevalidationInputError("context_invalid", "contexts have the wrong type")
        if not isinstance(self.budget_basis, BudgetBasis):
            raise RevalidationInputError("budget_basis_invalid", "budget basis has the wrong type")
        if not _typed_tuple(self.batches, ProcurementBatch):
            raise RevalidationInputError("batches_invalid", "batches must be a typed tuple")
        if not _typed_tuple(self.node_references, ProcurementNodeReference):
            raise RevalidationInputError("node_references_invalid", "node references must be a typed tuple")
        if not _typed_tuple(self.batch_proofs, FixedBatchProof):
            raise RevalidationInputError("batch_proofs_invalid", "batch proofs must be a typed tuple")
        if not _typed_tuple(self.attribute_bounds, AttributeBound):
            raise RevalidationInputError("attribute_bounds_invalid", "attribute bounds must be a typed tuple")
        if self.budget_max_rub is not None:
            _integer(self.budget_max_rub, "budget maximum")
        if not isinstance(self.include_root, bool) or (self.include_root and self.budget_basis is not BudgetBasis.FULL):
            raise RevalidationInputError("root_procurement_invalid", "root procurement requires a full budget")
        names = tuple(row.name for row in self.attribute_bounds)
        if len(set(names)) != len(names):
            raise RevalidationInputError("attribute_bound_duplicate", "attribute names must be unique")


@dataclass(frozen=True, slots=True, order=True)
class RevalidationDiagnostic:
    code: str
    paths: tuple[str, ...] = ()
    item_ids: tuple[str, ...] = ()
    related_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LoadoutRevalidationResult:
    valid: bool
    target_constraints_valid: bool
    context_fresh: bool
    read_only: bool
    may_claim_current_valid: bool
    purchase_cost_rub: int | None
    removed_recovery_net_rub: int
    budget_cost_rub: int | None
    capacity_usage: tuple[tuple[str, int, int | None], ...]
    attributes: ScaledAttributes
    diagnostics: tuple[RevalidationDiagnostic, ...]


def _typed_tuple(values: object, kind: type[object]) -> bool:
    return isinstance(values, tuple) and all(isinstance(row, kind) for row in values)


def _diagnostic(
    code: str,
    *,
    paths: tuple[str, ...] = (),
    item_ids: tuple[str, ...] = (),
    related_ids: tuple[str, ...] = (),
) -> RevalidationDiagnostic:
    return RevalidationDiagnostic(
        code,
        tuple(sorted(set(paths))),
        tuple(sorted(set(item_ids))),
        tuple(sorted(set(related_ids))),
    )


def _catalog_diagnostic(row: ValidationDiagnostic) -> RevalidationDiagnostic:
    return _diagnostic(row.code, paths=row.paths, item_ids=row.item_ids, related_ids=(*row.slot_ids, *row.related_ids))


def _changed_context_fields(left: ComputationContext, right: ComputationContext) -> tuple[str, ...]:
    left_values, right_values = left.as_dict(), right.as_dict()
    return tuple(sorted(key for key in left_values if left_values[key] != right_values[key]))


def _capacity_limits(economy: LoadoutEconomyProjection) -> dict[str, int]:
    limits: dict[str, int] = {}
    for trader_offer in economy.graph.trader_cash_offers:
        if trader_offer.buy_limit is not None:
            limits[trader_offer.route_id] = trader_offer.buy_limit
    for barter_offer in economy.graph.barters:
        if barter_offer.buy_limit is not None:
            limits[barter_offer.route_id] = barter_offer.buy_limit
    return limits


def _route(proof: FixedBatchProof) -> RouteCandidate | None:
    if proof.route_projection is None or proof.route_id is None:
        return None
    player = proof.route_projection.player
    choices = (player.best, *player.alternatives, *player.diagnostics)
    matches = tuple(row for row in choices if row.route_id == proof.route_id)
    return matches[0] if len(matches) == 1 else None


def _validate_batch(batch: ProcurementBatch, diagnostics: set[RevalidationDiagnostic]) -> bool:
    try:
        _stable(batch.batch_id, "batch ID")
        _stable(batch.source_kind, "batch source kind")
        _stable(batch.source_id, "batch source ID")
        purchase = _integer(batch.purchase_cost_rub, "batch purchase")
        recovery = _integer(batch.eligible_recovery_rub, "batch recovery")
        net = _integer(batch.net_cost_rub, "batch net")
    except RevalidationInputError:
        diagnostics.add(_diagnostic("procurement_batch_invalid", related_ids=(str(batch.batch_id),)))
        return False
    if batch.source_kind not in {"route", "default_preset"}:
        diagnostics.add(_diagnostic("procurement_source_unsupported", related_ids=(batch.batch_id,)))
        return False
    expected_net = purchase if batch.source_kind == "route" else max(purchase - recovery, 0)
    if (batch.source_kind == "route" and recovery != 0) or net != expected_net:
        diagnostics.add(_diagnostic("procurement_batch_amount_mismatch", related_ids=(batch.batch_id,)))
        return False
    return True


def revalidate_fixed_loadout(request: LoadoutRevalidationRequest) -> LoadoutRevalidationResult:
    if not isinstance(request, LoadoutRevalidationRequest):
        raise RevalidationInputError("request_invalid", "request has the wrong type")
    diagnostics = {_catalog_diagnostic(row) for row in validate_loadout_tree(request.tree, request.catalog).diagnostics}
    if request.catalog.revision_id != request.target_context.catalog_revision:
        diagnostics.add(_diagnostic("catalog_context_mismatch"))
    if request.economy.context != request.target_context:
        diagnostics.add(
            _diagnostic(
                "economy_context_mismatch",
                related_ids=_changed_context_fields(request.economy.context, request.target_context),
            )
        )
    changed = _changed_context_fields(request.source_context, request.target_context)
    stale = _diagnostic("source_context_stale", related_ids=changed)
    if changed:
        diagnostics.add(stale)

    instances = {row.path: row for row in request.tree.instances}
    root_paths = {row.path for row in request.tree.instances if row.parent_path is None}
    ledger_complete = True
    batch_ids = tuple(row.batch_id for row in request.batches)
    if len(set(batch_ids)) != len(batch_ids):
        diagnostics.add(_diagnostic("procurement_batch_duplicate"))
        ledger_complete = False
    batches = {row.batch_id: row for row in request.batches}
    ledger_complete = all(_validate_batch(row, diagnostics) for row in request.batches) and ledger_complete

    # Unknown purchases have full identity and route evidence, but cannot
    # be represented by a priced ProcurementBatch or enter persistence.
    unknown = dict(request.unpriced_routes)
    if len(unknown) != len(request.unpriced_routes) or unknown.keys() & batches.keys():
        diagnostics.add(_diagnostic("procurement_batch_duplicate"))
        ledger_complete = False
    batch_keys = batches.keys() | unknown.keys()
    proof_ids = tuple(row.batch_id for row in request.batch_proofs)
    if len(set(proof_ids)) != len(proof_ids):
        diagnostics.add(_diagnostic("batch_proof_duplicate"))
        ledger_complete = False
    proofs = {row.batch_id: row for row in request.batch_proofs}
    for batch_id in sorted(batch_keys - set(proofs)):
        diagnostics.add(_diagnostic("batch_proof_missing", related_ids=(batch_id,)))
        ledger_complete = False
    for batch_id in sorted(set(proofs) - batch_keys):
        diagnostics.add(_diagnostic("batch_proof_orphan", related_ids=(batch_id,)))
        ledger_complete = False

    required_paths: set[str] | None
    removed_recovery = 0
    if request.budget_basis is BudgetBasis.FULL:
        required_paths = set(instances) if request.include_root else set(instances) - root_paths
        if request.incremental is not None:
            diagnostics.add(_diagnostic("incremental_facts_forbidden"))
            ledger_complete = False
    elif request.incremental is None:
        diagnostics.add(_diagnostic("incremental_facts_missing"))
        required_paths = None
        ledger_complete = False
    elif not request.incremental.complete:
        diagnostics.add(_diagnostic("incremental_facts_incomplete"))
        required_paths = None
        ledger_complete = False
    else:
        kept = set(request.incremental.kept_paths)
        for path in sorted(kept - set(instances)):
            diagnostics.add(_diagnostic("kept_path_orphan", paths=(path,)))
            ledger_complete = False
        if not root_paths <= kept:
            diagnostics.add(_diagnostic("incremental_root_not_kept", paths=tuple(root_paths - kept)))
            ledger_complete = False
        required_paths = set(instances) - kept - root_paths
        removed_recovery = request.incremental.removed_recovery_net_rub

    references_by_path: dict[str, list[ProcurementNodeReference]] = {}
    used_supply: set[tuple[str, str]] = set()
    used_batches: set[str] = set()
    for row in request.node_references:
        references_by_path.setdefault(row.path, []).append(row)
        if row.node_cost_rub != 0:
            diagnostics.add(_diagnostic("procurement_node_cost_nonzero", paths=(row.path,)))
            ledger_complete = False
        instance = instances.get(row.path)
        if instance is None:
            diagnostics.add(_diagnostic("procurement_node_orphan", paths=(row.path,)))
            ledger_complete = False
        elif instance.item_id != row.item_id:
            diagnostics.add(_diagnostic("procurement_node_item_mismatch", paths=(row.path,)))
            ledger_complete = False
        if row.path in root_paths and not request.include_root:
            diagnostics.add(_diagnostic("root_procurement_forbidden", paths=(row.path,)))
            ledger_complete = False
        if row.procurement_batch_id not in batch_keys:
            diagnostics.add(_diagnostic("procurement_batch_reference_missing", paths=(row.path,)))
            ledger_complete = False
        else:
            used_batches.add(row.procurement_batch_id)
        supply_key = (row.procurement_batch_id, row.supplied_instance_id)
        if supply_key in used_supply:
            diagnostics.add(_diagnostic("supplied_instance_reused", paths=(row.path,)))
            ledger_complete = False
        used_supply.add(supply_key)

    if required_paths is not None:
        for path in sorted(required_paths):
            count = len(references_by_path.get(path, ()))
            if count == 0:
                diagnostics.add(_diagnostic("procurement_node_missing", paths=(path,)))
                ledger_complete = False
            elif count > 1:
                diagnostics.add(_diagnostic("procurement_node_duplicate", paths=(path,)))
                ledger_complete = False
        for path in sorted(set(references_by_path) - required_paths - root_paths):
            diagnostics.add(_diagnostic("procurement_node_not_required", paths=(path,)))
            ledger_complete = False
    for batch_id in sorted(batch_keys - used_batches):
        diagnostics.add(_diagnostic("procurement_batch_unreferenced", related_ids=(batch_id,)))
        ledger_complete = False

    capacity_totals: dict[str, int] = {}
    for batch_id in sorted(batch_keys & set(proofs)):
        batch, proof = batches.get(batch_id), proofs[batch_id]
        if proof.context_identity != request.target_context.identity:
            diagnostics.add(_diagnostic("batch_context_mismatch", related_ids=(batch_id,)))
            ledger_complete = False
        if batch is not None and not proof.procurement_proof_complete:
            diagnostics.add(_diagnostic("procurement_proof_incomplete", related_ids=(batch_id,)))
            ledger_complete = False
        if not proof.capacity_usage_complete:
            diagnostics.add(_diagnostic("capacity_proof_incomplete", related_ids=(batch_id,)))
            ledger_complete = False
        selected = _route(proof)
        if batch is None or batch.source_kind == "route":
            if selected is None or proof.route_projection is None:
                diagnostics.add(_diagnostic("route_proof_missing", related_ids=(batch_id,)))
                ledger_complete = False
            else:
                projection = proof.route_projection
                reference_count = sum(row.procurement_batch_id == batch_id for row in request.node_references)
                if projection.context_identity != request.target_context.identity:
                    diagnostics.add(_diagnostic("route_context_mismatch", related_ids=(batch_id,)))
                    ledger_complete = False
                source_id = batch.source_id if batch is not None else unknown[batch_id]
                if projection.item_id != source_id or projection.quantity != reference_count:
                    diagnostics.add(_diagnostic("route_batch_scope_mismatch", related_ids=(batch_id,)))
                    ledger_complete = False
                if batch is None:
                    if (
                        not selected.available
                        or selected.complete
                        or selected.cost_rub is not None
                        or selected.output_item_id != source_id
                        or batch_id != f"route-batch:{selected.route_id}"
                        or any(
                            ref.item_id != source_id
                            for ref in request.node_references
                            if ref.procurement_batch_id == batch_id
                        )
                    ):
                        diagnostics.add(_diagnostic("unpriced_route_invalid", related_ids=(batch_id,)))
                        ledger_complete = False
                elif (
                    projection.player.optimality != "proven"
                    or not selected.complete
                    or not selected.available
                    or selected.cost_rub is None
                ):
                    diagnostics.add(_diagnostic("route_proof_incomplete", related_ids=(batch_id,)))
                    ledger_complete = False
                elif selected.cost_rub != batch.purchase_cost_rub:
                    diagnostics.add(_diagnostic("route_batch_cost_mismatch", related_ids=(batch_id,)))
                    ledger_complete = False
                if selected.capacity_usage != proof.capacity_usage:
                    diagnostics.add(_diagnostic("route_capacity_proof_mismatch", related_ids=(batch_id,)))
                    ledger_complete = False
        elif proof.route_projection is not None:
            diagnostics.add(_diagnostic("preset_route_projection_forbidden", related_ids=(batch_id,)))
            ledger_complete = False
        if proof.capacity_usage_complete:
            for capacity_id, amount in proof.capacity_usage:
                capacity_totals[capacity_id] = capacity_totals.get(capacity_id, 0) + amount

    limits = _capacity_limits(request.economy)
    capacity_projection: list[tuple[str, int, int | None]] = []
    for capacity_id, used in sorted(capacity_totals.items()):
        limit = limits.get(capacity_id)
        capacity_projection.append((capacity_id, used, limit))
        if limit is None:
            diagnostics.add(_diagnostic("route_capacity_limit_missing", related_ids=(capacity_id,)))
            ledger_complete = False
        elif used > limit:
            diagnostics.add(_diagnostic("route_capacity_exceeded", related_ids=(capacity_id,)))

    purchase: int | None = 0 if ledger_complete else None
    if purchase is not None:
        for batch in sorted(request.batches, key=lambda row: row.batch_id):
            candidate = purchase + batch.net_cost_rub
            if candidate > MAX_SCALED_INTEGER:
                diagnostics.add(_diagnostic("procurement_cost_overflow"))
                purchase = None
                break
            purchase = candidate
    budget_cost = None if purchase is None else purchase - removed_recovery
    if request.budget_max_rub is not None and budget_cost is not None and budget_cost > request.budget_max_rub:
        diagnostics.add(_diagnostic("budget_exceeded"))

    attributes = dict(request.tree.attributes.values)
    for bound in request.attribute_bounds:
        if bound.scale != request.tree.attributes.scale:
            diagnostics.add(_diagnostic("attribute_scale_mismatch", related_ids=(bound.name,)))
        elif bound.name not in attributes:
            diagnostics.add(_diagnostic("attribute_fact_missing", related_ids=(bound.name,)))
        else:
            value = attributes[bound.name]
            if bound.minimum is not None and value < bound.minimum:
                diagnostics.add(_diagnostic("attribute_below_minimum", related_ids=(bound.name,)))
            if bound.maximum is not None and value > bound.maximum:
                diagnostics.add(_diagnostic("attribute_above_maximum", related_ids=(bound.name,)))

    ordered = tuple(sorted(diagnostics))
    target_diagnostics = tuple(row for row in ordered if row != stale)
    target_valid = not target_diagnostics
    fresh = not changed
    valid = target_valid and fresh
    return LoadoutRevalidationResult(
        valid,
        target_valid,
        fresh,
        not valid,
        valid and not unknown,
        None if unknown else purchase,
        removed_recovery,
        None if unknown else budget_cost,
        tuple(capacity_projection),
        request.tree.attributes,
        ordered,
    )


__all__ = [
    "AttributeBound",
    "BudgetBasis",
    "FixedBatchProof",
    "IncrementalBudgetFacts",
    "LoadoutRevalidationRequest",
    "LoadoutRevalidationResult",
    "RevalidationDiagnostic",
    "RevalidationInputError",
    "revalidate_fixed_loadout",
]
