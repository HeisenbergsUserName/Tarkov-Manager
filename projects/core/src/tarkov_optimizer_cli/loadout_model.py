"""Reachable production model projection for Loadout solving.

The projector consumes only frozen, typed Catalog and Economy facts.  It does
not query storage and it keeps structural-candidate completeness separate from
procurement-route completeness so a downstream solver cannot overstate proof.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import dataclass, replace
from enum import StrEnum

from tarkov_optimizer_cli.economy import EconomyGraph, RouteCandidate, RouteSelection
from tarkov_optimizer_cli.loadout_validation import (
    IRON_SIGHT_CATEGORY,
    SIGHT_CATEGORY,
    LoadoutCatalogProjection,
    ProjectedCatalogItem,
)

MAX_INT64 = 9_223_372_036_854_775_807


class ModelProjectionError(ValueError):
    """Invalid or incomplete projection input with a stable error code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class LoadoutModelMode(StrEnum):
    FULL = "full"
    INCREMENTAL = "incremental"


class ProcurementSourceKind(StrEnum):
    ROUTE = "route"
    DEFAULT_PRESET = "default_preset"


@dataclass(frozen=True, slots=True, order=True)
class CapacityUse:
    capacity_id: str
    units: int

    def __post_init__(self) -> None:
        _stable(self.capacity_id, "capacity_id")
        _integer(self.units, "capacity units", 1, MAX_INT64)


@dataclass(frozen=True, slots=True, order=True)
class CapacityLimit:
    capacity_id: str
    maximum_units: int

    def __post_init__(self) -> None:
        _stable(self.capacity_id, "capacity_id")
        _integer(self.maximum_units, "maximum_units", 0, MAX_INT64)


@dataclass(frozen=True, slots=True)
class ProcurementChoice:
    """One source capable of supplying one selected installation.

    Choices sharing a ``batch_id`` share one batch cost and capacity usage.
    Distinct ``supplied_instance_id`` values prevent one preset instance from
    supplying two tree nodes.
    """

    choice_id: str
    batch_id: str
    source_kind: ProcurementSourceKind
    source_id: str
    supplied_instance_id: str
    batch_cost_rub: int | None
    capacity_usage: tuple[CapacityUse, ...] = ()
    missing_price_reason: str | None = None
    sensitivity_only: bool = False

    def __post_init__(self) -> None:
        for field in ("choice_id", "batch_id", "source_id", "supplied_instance_id"):
            _stable(getattr(self, field), field)
        if not isinstance(self.source_kind, ProcurementSourceKind):
            raise ModelProjectionError("procurement_source_invalid", "source_kind is invalid")
        if not isinstance(self.sensitivity_only, bool):
            raise ModelProjectionError("sensitivity_flag_invalid", "sensitivity_only must be boolean")
        if self.batch_cost_rub is None:
            if self.missing_price_reason is None:
                raise ModelProjectionError(
                    "missing_price_reason_required", "an incomplete procurement choice needs a reason"
                )
            _stable(self.missing_price_reason, "missing_price_reason")
        else:
            _integer(self.batch_cost_rub, "batch_cost_rub", 0, MAX_INT64)
            if self.missing_price_reason is not None:
                raise ModelProjectionError(
                    "procurement_price_conflict", "a priced procurement choice cannot have a missing-price reason"
                )
        if not isinstance(self.capacity_usage, tuple) or not all(
            isinstance(value, CapacityUse) for value in self.capacity_usage
        ):
            raise ModelProjectionError("capacity_usage_invalid", "capacity_usage must contain CapacityUse values")
        canonical = tuple(sorted(self.capacity_usage))
        if len({value.capacity_id for value in canonical}) != len(canonical):
            raise ModelProjectionError("capacity_usage_duplicate", "capacity usage IDs must be unique")
        object.__setattr__(self, "capacity_usage", canonical)

    @property
    def complete(self) -> bool:
        return self.batch_cost_rub is not None


@dataclass(frozen=True, slots=True)
class ProjectedItemProcurement:
    item_id: str
    choices: tuple[ProcurementChoice, ...]
    routes_complete: bool
    incomplete_reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _stable(self.item_id, "procurement item_id")
        if not isinstance(self.routes_complete, bool):
            raise ModelProjectionError("route_completeness_invalid", "routes_complete must be boolean")
        if not isinstance(self.choices, tuple) or not all(
            isinstance(value, ProcurementChoice) for value in self.choices
        ):
            raise ModelProjectionError("procurement_choices_invalid", "choices must contain ProcurementChoice values")
        choices = tuple(sorted(self.choices, key=lambda value: value.choice_id))
        if len({value.choice_id for value in choices}) != len(choices):
            raise ModelProjectionError("procurement_choice_duplicate", "choice IDs must be unique per item")
        reasons = tuple(sorted({_stable(value, "incomplete reason") for value in self.incomplete_reasons}))
        object.__setattr__(self, "choices", choices)
        object.__setattr__(self, "incomplete_reasons", reasons)


@dataclass(frozen=True, slots=True, order=True)
class ItemAvailability:
    item_id: str
    available: bool
    reason: str | None = None

    def __post_init__(self) -> None:
        _stable(self.item_id, "availability item_id")
        if not isinstance(self.available, bool):
            raise ModelProjectionError("availability_invalid", "available must be boolean")
        if self.reason is not None:
            _stable(self.reason, "availability reason")
        if self.available and self.reason is not None:
            raise ModelProjectionError("availability_reason_conflict", "available items cannot have a rejection reason")
        if not self.available and self.reason is None:
            raise ModelProjectionError("availability_reason_required", "unavailable items need a reason")


@dataclass(frozen=True, slots=True, order=True)
class BaselineModelInstance:
    instance_id: str
    path: str
    item_id: str
    trader_recovery_rub: int | None
    flea_recovery_net_rub: int | None = None

    def __post_init__(self) -> None:
        for field in ("instance_id", "path", "item_id"):
            _stable(getattr(self, field), field)
        for field in ("trader_recovery_rub", "flea_recovery_net_rub"):
            value = getattr(self, field)
            if value is not None:
                _integer(value, field, 0, MAX_INT64)


@dataclass(frozen=True, slots=True, order=True)
class ParentSlotRule:
    parent_item_id: str
    required: bool
    allowed_item_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _stable(self.parent_item_id, "parent_item_id")
        if not isinstance(self.required, bool):
            raise ModelProjectionError("slot_required_invalid", "required must be boolean")
        allowed = _canonical_ids(self.allowed_item_ids, "allowed item_id")
        object.__setattr__(self, "allowed_item_ids", allowed)


@dataclass(frozen=True, slots=True)
class ProductionModelCandidate:
    candidate_id: str
    path: str
    parent_path: str
    slot_id: str
    item_id: str
    category_ids: tuple[str, ...]
    ergonomics_milli: int
    recoil_percentage_milli: int
    conflicting_item_ids: tuple[str, ...]
    conflicting_category_ids: tuple[str, ...]
    conflicting_slot_ids: tuple[str, ...]
    procurement_choices: tuple[ProcurementChoice, ...]
    reuse_instance_id: str | None = None
    available: bool = True
    unavailable_reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for field in ("candidate_id", "path", "parent_path", "slot_id", "item_id"):
            _stable(getattr(self, field), field)
        _integer(self.ergonomics_milli, "ergonomics_milli", -MAX_INT64, MAX_INT64)
        _integer(self.recoil_percentage_milli, "recoil_percentage_milli", -MAX_INT64, MAX_INT64)
        if not isinstance(self.available, bool):
            raise ModelProjectionError("candidate_availability_invalid", "available must be boolean")
        if self.reuse_instance_id is not None:
            _stable(self.reuse_instance_id, "reuse_instance_id")
            if self.procurement_choices:
                raise ModelProjectionError("reuse_procurement_conflict", "reused instances cannot be purchased")
        for field in (
            "category_ids",
            "conflicting_item_ids",
            "conflicting_category_ids",
            "conflicting_slot_ids",
            "unavailable_reasons",
        ):
            object.__setattr__(self, field, _canonical_ids(getattr(self, field), field))
        choices = tuple(sorted(self.procurement_choices, key=lambda value: value.choice_id))
        if len({value.choice_id for value in choices}) != len(choices):
            raise ModelProjectionError("candidate_choice_duplicate", "candidate procurement choices must be unique")
        object.__setattr__(self, "procurement_choices", choices)


@dataclass(frozen=True, slots=True)
class ProductionModelSlot:
    path: str
    parent_path: str
    slot_id: str
    rules: tuple[ParentSlotRule, ...]
    candidate_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        for field in ("path", "parent_path", "slot_id"):
            _stable(getattr(self, field), field)
        rules = tuple(sorted(self.rules))
        if not rules or len({value.parent_item_id for value in rules}) != len(rules):
            raise ModelProjectionError("slot_rules_invalid", "slot rules must be nonempty and parent-unique")
        candidates = _canonical_ids(self.candidate_ids, "candidate_id")
        object.__setattr__(self, "rules", rules)
        object.__setattr__(self, "candidate_ids", candidates)


@dataclass(frozen=True, slots=True)
class ProjectionLimits:
    max_depth: int = 8
    max_slots: int = 4_096
    max_candidates: int = 65_536

    def __post_init__(self) -> None:
        _integer(self.max_depth, "max_depth", 1, 32)
        _integer(self.max_slots, "max_slots", 1, 100_000)
        _integer(self.max_candidates, "max_candidates", 1, 1_000_000)


@dataclass(frozen=True, slots=True)
class ProductionLoadoutModel:
    schema_version: int
    mode: LoadoutModelMode
    catalog_revision_id: str
    root_item_id: str
    root_category_ids: tuple[str, ...]
    root_ergonomics_milli: int
    root_recoil_percentage_milli: int
    root_conflicting_item_ids: tuple[str, ...]
    root_conflicting_category_ids: tuple[str, ...]
    root_conflicting_slot_ids: tuple[str, ...]
    slots: tuple[ProductionModelSlot, ...]
    candidates: tuple[ProductionModelCandidate, ...]
    baseline_instances: tuple[BaselineModelInstance, ...]
    capacity_limits: tuple[CapacityLimit, ...]
    candidate_complete: bool
    procurement_complete: bool
    incomplete_reasons: tuple[str, ...]
    unexpanded_required_parents: tuple[tuple[str, str], ...] = ()
    item_graph: bool = False
    blocked_purchase_items: tuple[str, ...] = ()

    @property
    def only_price_gaps(self) -> bool:
        """No missing candidates, route sets, or unknown kinds of incomplete evidence."""
        if self.procurement_complete or not self.candidate_complete:
            return False
        gaps = False
        for code in self.incomplete_reasons:
            if code.startswith("procurement_price_incomplete:"):
                gaps = True
            elif not (
                code.startswith("procurement:")
                and code.rsplit(":", 1)[-1]
                in {
                    "upstream_price_missing",
                    "market_price_missing",
                    "quote_missing",
                    "flea_prices_missing",
                    "quote_unavailable",
                    "no_flea",
                    "flea_prohibited",
                }
            ):
                return False
        return gaps


@dataclass(slots=True)
class _SlotBuilder:
    parent_path: str
    slot_id: str
    rules: dict[str, ParentSlotRule]
    candidate_ids: set[str]


def procurement_from_route_selection(
    item_id: str,
    selection: RouteSelection,
    *,
    routes_complete: bool,
) -> ProjectedItemProcurement:
    """Translate one frozen Economy selection without inventing completeness."""
    _stable(item_id, "item_id")
    if not isinstance(selection, RouteSelection):
        raise ModelProjectionError("route_selection_invalid", "selection must be a RouteSelection")
    if not isinstance(routes_complete, bool):
        raise ModelProjectionError("route_completeness_invalid", "routes_complete must be boolean")
    candidates = (selection.best, *selection.alternatives, *selection.diagnostics)
    choices: dict[str, ProcurementChoice] = {}
    reasons: set[str] = set()
    for route in candidates:
        if route.output_item_id != item_id:
            raise ModelProjectionError("route_item_mismatch", "route output does not match projected item")
        reasons.update(route.missing_reasons)
        if not route.available:
            continue
        choice = _choice_from_route(route)
        choices.setdefault(choice.choice_id, choice)
    if selection.optimality != "proven":
        reasons.add("route_search_not_proven")
        routes_complete = False
    return ProjectedItemProcurement(item_id, tuple(choices.values()), routes_complete, tuple(reasons))


MOUNT_CATEGORY = "55818b224bdc2dde698b456f"


def sight_items(catalog: LoadoutCatalogProjection) -> frozenset[str]:
    """Catalog-only policy. Follow mount-to-mount edges, not arbitrary ancestors."""
    blocked = {item.item_id for item in catalog.items if SIGHT_CATEGORY in item.category_ids}
    mounts = {
        item.item_id: {key for slot in item.slots for key in slot.allowed_item_ids if key not in slot.excluded_item_ids}
        for item in catalog.items
        if MOUNT_CATEGORY in item.category_ids
    }
    while True:
        additions = {key for key, children in mounts.items() if key not in blocked and children & blocked}
        if not additions:
            return frozenset(blocked)
        blocked.update(additions)


def without_sights(catalog: LoadoutCatalogProjection, *, iron_only: bool = False) -> LoadoutCatalogProjection:
    """Filter before route projection. Omitted choices cannot make the proof incomplete."""
    blocked = (
        frozenset(item.item_id for item in catalog.items if IRON_SIGHT_CATEGORY in item.category_ids)
        if iron_only
        else sight_items(catalog)
    )
    if not blocked:
        return catalog
    rows = []
    for item in catalog.items:
        slots = tuple(
            replace(slot, allowed_item_ids=tuple(k for k in slot.allowed_item_ids if k not in blocked))
            if blocked.intersection(slot.allowed_item_ids)
            else slot
            for slot in item.slots
        )
        rows.append(replace(item, slots=slots) if slots != item.slots else item)
    return replace(catalog, items=tuple(rows))


def blocked_purchase_ids(graph: EconomyGraph) -> frozenset[str]:
    """Prove non-purchasability within a single frozen mixed-source economy.

    Missing quotes alone never block. A barter is ruled out only if one of its
    inputs is already proven blocked. Cycles cannot establish their own proof.
    """
    candidates = {q.item_id for q in graph.flea_quotes if q.no_flea}
    candidates.difference_update(q.item_id for q in graph.flea_quotes if not q.no_flea)
    candidates.difference_update(q.item_id for q in graph.trader_cash_offers)
    recipes: dict[str, list[set[str]]] = {}
    for offer in graph.barters:
        if offer.output_item_id in candidates:
            recipes.setdefault(offer.output_item_id, []).append({part.item_id for part in offer.requirements})
    blocked = candidates.difference(recipes)
    while recipes:
        resolved = {key for key, alternatives in recipes.items() if all(inputs & blocked for inputs in alternatives)}
        if not resolved:
            break
        blocked.update(resolved)
        for key in resolved:
            del recipes[key]
    return frozenset(blocked)


def project_reachable_model(
    catalog: LoadoutCatalogProjection,
    root_item_id: str,
    procurement: tuple[ProjectedItemProcurement, ...],
    *,
    mode: LoadoutModelMode = LoadoutModelMode.FULL,
    baseline_instances: tuple[BaselineModelInstance, ...] = (),
    availability: tuple[ItemAvailability, ...] = (),
    capacity_limits: tuple[CapacityLimit, ...] = (),
    limits: ProjectionLimits | None = None,
    item_graph: bool = False,
    blocked_purchases: frozenset[str] = frozenset(),
    priced_only: bool = False,
) -> ProductionLoadoutModel:
    """Project a compact item graph in production or an explicitly bounded path fixture."""
    if not isinstance(catalog, LoadoutCatalogProjection):
        raise ModelProjectionError("catalog_projection_invalid", "catalog has the wrong type")
    if not isinstance(mode, LoadoutModelMode):
        raise ModelProjectionError("model_mode_invalid", "mode has the wrong type")
    if item_graph and limits is not None:
        raise ValueError("Explicit path limits require a path projection")
    limits = limits if limits is not None else ProjectionLimits()
    if not isinstance(limits, ProjectionLimits):
        raise ModelProjectionError("projection_limits_invalid", "limits has the wrong type")
    _stable(root_item_id, "root_item_id")
    missing_capabilities = tuple(sorted(value.capability for value in catalog.capabilities if not value.complete))
    if missing_capabilities:
        raise ModelProjectionError(
            "catalog_capability_missing",
            f"Catalog projection is incomplete: {', '.join(missing_capabilities)}",
        )
    item_map = {value.item_id: value for value in catalog.items}
    disabled_items = set(catalog.disabled_item_ids)
    root = item_map.get(root_item_id)
    if root is None:
        raise ModelProjectionError("root_item_missing", "root item is absent from the Catalog projection")
    if not root.is_weapon_root:
        raise ModelProjectionError("root_not_weapon", "root requires a gun or weapon type and at least one slot")
    if root_item_id in disabled_items:
        raise ModelProjectionError("root_item_disabled", "root item is globally disabled")

    procurement_map = _unique_by_item(procurement, "procurement")
    availability_map = _unique_by_item(availability, "availability")
    owned = {row.item_id for row in baseline_instances}
    # A purchase restriction must not prevent keeping an owned instance or
    # using a verified shared preset batch. Never suppress unknown routes.
    for item_id in blocked_purchases.difference(owned).intersection(procurement_map):
        projection = procurement_map[item_id]
        if projection.routes_complete and not projection.choices:
            availability_map.setdefault(item_id, ItemAvailability(item_id, False, "purchase_blocked_by_rules"))
    # Exclude missing prices before traversing the graph. Incomplete searches
    # still affect proof. Baseline instances remain available for reuse.
    excluded_unpriced: set[str] = set()
    if priced_only:
        for key, projection in procurement_map.items():
            priced = tuple(c for c in projection.choices if c.complete)
            if len(priced) != len(projection.choices):
                procurement_map[key] = replace(projection, choices=priced)
                if not priced and projection.routes_complete and key not in owned:
                    excluded_unpriced.add(key)
    baseline_by_id = {value.instance_id: value for value in baseline_instances}
    if len(baseline_by_id) != len(baseline_instances) or len({value.path for value in baseline_instances}) != len(
        baseline_instances
    ):
        raise ModelProjectionError("baseline_identity_duplicate", "baseline IDs and paths must be unique")
    if mode is LoadoutModelMode.FULL and baseline_instances:
        raise ModelProjectionError("baseline_forbidden", "full models cannot contain baseline instances")
    limits_by_id = {value.capacity_id: value for value in capacity_limits}
    if len(limits_by_id) != len(capacity_limits):
        raise ModelProjectionError("capacity_limit_duplicate", "capacity limits must be unique")

    slots: dict[str, _SlotBuilder] = {}
    candidates: dict[str, ProductionModelCandidate] = {}
    incomplete: set[str] = set()
    candidate_complete = True
    procurement_complete = True
    expanded: set[tuple[str, str, tuple[str, ...]]] = set()
    unexpanded_required: set[tuple[str, str]] = set()
    queue: deque[tuple[str, str, int, tuple[str, ...]]] = deque([("root", root_item_id, 0, (root_item_id,))])

    while queue:
        parent_path, parent_item_id, depth, ancestry = queue.popleft()
        state_key = (parent_path, parent_item_id, ancestry)
        if state_key in expanded:
            continue
        expanded.add(state_key)
        parent = item_map[parent_item_id]
        if not item_graph and depth >= limits.max_depth:
            if parent.slots:
                candidate_complete = False
                incomplete.add(f"model_depth_limit:{parent_path}")
                if any(slot.required for slot in parent.slots):
                    unexpanded_required.add((parent_path, parent_item_id))
            continue
        for projected_slot in parent.slots:
            slot_path = f"{parent_path}/{projected_slot.slot_id}"
            if slot_path not in slots:
                if not item_graph and len(slots) >= limits.max_slots:
                    candidate_complete = False
                    incomplete.add("model_slot_limit")
                    if projected_slot.required:
                        unexpanded_required.add((parent_path, parent_item_id))
                    continue
                slots[slot_path] = _SlotBuilder(parent_path, projected_slot.slot_id, {}, set())
            builder = slots[slot_path]
            allowed_items = tuple(
                item_id
                for item_id in projected_slot.allowed_item_ids
                if item_id not in excluded_unpriced
                and item_id not in set(projected_slot.excluded_item_ids)
                and item_id not in ancestry
            )
            previous_rule = builder.rules.get(parent_item_id)
            if previous_rule is not None:
                # The same owner can be reached through different ancestors at
                # this path. Only the selected tree decides which IDs repeat.
                merged = tuple(sorted(set(previous_rule.allowed_item_ids).union(allowed_items)))
            else:
                merged = allowed_items
            builder.rules[parent_item_id] = ParentSlotRule(parent_item_id, projected_slot.required, merged)
            for child_item_id in allowed_items:
                child = item_map.get(child_item_id)
                if child is None:  # The Catalog projection normally rejects this before this boundary.
                    candidate_complete = False
                    incomplete.add(f"catalog_child_missing:{child_item_id}")
                    continue
                reusable = [value for value in baseline_instances if value.item_id == child_item_id]
                variants: tuple[BaselineModelInstance | None, ...] = (
                    tuple(reusable) if mode is LoadoutModelMode.INCREMENTAL and reusable else (None,)
                )
                # Baseline variants reuse an owned instance without a purchase.
                # Its slots still need expansion, including any required purchases.
                item_availability = None if reusable else availability_map.get(child_item_id)
                for reused in variants:
                    candidate = _model_candidate(
                        slot_path,
                        parent_path,
                        projected_slot.slot_id,
                        child,
                        procurement_map.get(child_item_id),
                        reused,
                        child_item_id in disabled_items,
                        item_availability,
                    )
                    if (
                        not item_graph
                        and candidate.candidate_id not in candidates
                        and len(candidates) >= limits.max_candidates
                    ):
                        candidate_complete = False
                        incomplete.add("model_candidate_limit")
                        continue
                    candidates.setdefault(candidate.candidate_id, candidate)
                    builder.candidate_ids.add(candidate.candidate_id)
                projected_routes = procurement_map.get(child_item_id)
                purchase_can_be_selected = (
                    not reusable
                    and child_item_id not in disabled_items
                    and (item_availability is None or item_availability.available)
                )
                if purchase_can_be_selected:
                    if projected_routes is None:
                        procurement_complete = False
                        incomplete.add(f"procurement_missing:{child_item_id}")
                    else:
                        if not projected_routes.choices:
                            procurement_complete = False
                            incomplete.add(f"procurement_choice_missing:{child_item_id}")
                        if not projected_routes.routes_complete:
                            procurement_complete = False
                            incomplete.add(f"procurement_routes_incomplete:{child_item_id}")
                        if any(not choice.complete for choice in projected_routes.choices):
                            procurement_complete = False
                            incomplete.add(f"procurement_price_incomplete:{child_item_id}")
                        incomplete.update(
                            f"procurement:{child_item_id}:{reason}" for reason in projected_routes.incomplete_reasons
                        )
                if child_item_id not in disabled_items and (item_availability is None or item_availability.available):
                    if item_graph:
                        # Each game item can occur only once. Expand its outgoing edges once,
                        # then materialize paths only for the selected connected solution.
                        queue.append((f"node:{child_item_id}", child_item_id, 0, (root_item_id, child_item_id)))
                    else:
                        queue.append((slot_path, child_item_id, depth + 1, (*ancestry, child_item_id)))

    for candidate in candidates.values():
        for choice in candidate.procurement_choices:
            for usage in choice.capacity_usage:
                if usage.capacity_id not in limits_by_id:
                    raise ModelProjectionError(
                        "capacity_limit_missing",
                        f"procurement choice references capacity {usage.capacity_id!r} without a limit",
                    )
    _validate_shared_batches(tuple(candidates.values()))
    root_attributes = dict(root.attributes.values)
    return ProductionLoadoutModel(
        schema_version=1,
        mode=mode,
        catalog_revision_id=catalog.revision_id,
        root_item_id=root_item_id,
        root_category_ids=root.category_ids,
        root_ergonomics_milli=root_attributes.get("ergonomics", 0),
        root_recoil_percentage_milli=root_attributes.get("recoil", 0),
        root_conflicting_item_ids=root.conflicting_item_ids,
        root_conflicting_category_ids=root.conflicting_category_ids,
        root_conflicting_slot_ids=root.conflicting_slot_ids,
        slots=tuple(
            ProductionModelSlot(
                path, value.parent_path, value.slot_id, tuple(value.rules.values()), tuple(value.candidate_ids)
            )
            for path, value in sorted(slots.items(), key=lambda row: (_depth(row[0]), row[0]))
        ),
        candidates=tuple(sorted(candidates.values(), key=lambda value: value.candidate_id)),
        baseline_instances=tuple(sorted(baseline_instances)),
        capacity_limits=tuple(sorted(capacity_limits)),
        candidate_complete=candidate_complete,
        procurement_complete=procurement_complete,
        incomplete_reasons=tuple(sorted(incomplete)),
        unexpanded_required_parents=tuple(sorted(unexpanded_required)),
        item_graph=item_graph,
        # Keep the whole reachable audit, including descendants pruned with a blocked parent.
        blocked_purchase_items=tuple(
            sorted(key for key, state in availability_map.items() if state.reason == "purchase_blocked_by_rules")
        ),
    )


def _choice_from_route(route: RouteCandidate) -> ProcurementChoice:
    partial_reason = None if route.complete else ",".join(route.missing_reasons or ("route_price_missing",))
    return ProcurementChoice(
        choice_id=f"route-choice:{route.route_id}",
        batch_id=f"route-batch:{route.route_id}",
        source_kind=ProcurementSourceKind.ROUTE,
        source_id=route.route_id,
        supplied_instance_id=f"route-instance:{route.output_item_id}:{route.route_id}",
        batch_cost_rub=route.cost_rub,
        capacity_usage=tuple(CapacityUse(capacity_id, units) for capacity_id, units in route.capacity_usage),
        missing_price_reason=partial_reason,
    )


def _model_candidate(
    path: str,
    parent_path: str,
    slot_id: str,
    item: ProjectedCatalogItem,
    procurement: ProjectedItemProcurement | None,
    reused: BaselineModelInstance | None,
    disabled: bool,
    availability: ItemAvailability | None,
) -> ProductionModelCandidate:
    variant = f"reuse:{reused.instance_id}" if reused is not None else "purchase"
    candidate_id = _digest((path, item.item_id, variant))
    attributes = dict(item.attributes.values)
    unavailable: set[str] = set()
    if disabled:
        unavailable.add("item_disabled")
    if availability is not None and not availability.available:
        assert availability.reason is not None
        unavailable.add(availability.reason)
    return ProductionModelCandidate(
        candidate_id=f"candidate:{candidate_id}",
        path=path,
        parent_path=parent_path,
        slot_id=slot_id,
        item_id=item.item_id,
        category_ids=item.category_ids,
        ergonomics_milli=attributes.get("ergonomics", 0),
        recoil_percentage_milli=attributes.get("recoil", 0),
        conflicting_item_ids=item.conflicting_item_ids,
        conflicting_category_ids=item.conflicting_category_ids,
        conflicting_slot_ids=item.conflicting_slot_ids,
        procurement_choices=() if reused is not None or procurement is None else procurement.choices,
        reuse_instance_id=None if reused is None else reused.instance_id,
        available=not unavailable,
        unavailable_reasons=tuple(unavailable),
    )


def _validate_shared_batches(candidates: tuple[ProductionModelCandidate, ...]) -> None:
    fingerprints: dict[str, tuple[object, ...]] = {}
    supplied: set[tuple[str, str]] = set()
    for candidate in candidates:
        for choice in candidate.procurement_choices:
            fingerprint = (
                choice.source_kind,
                choice.source_id,
                choice.batch_cost_rub,
                choice.capacity_usage,
                choice.missing_price_reason,
                choice.sensitivity_only,
            )
            previous = fingerprints.setdefault(choice.batch_id, fingerprint)
            if previous != fingerprint:
                raise ModelProjectionError(
                    "procurement_batch_inconsistent", "shared batch facts must be identical on every choice"
                )
            supply_key = (choice.batch_id, choice.supplied_instance_id)
            if supply_key in supplied:
                continue
            supplied.add(supply_key)


def _unique_by_item[T: ProjectedItemProcurement | ItemAvailability](values: tuple[T, ...], field: str) -> dict[str, T]:
    result: dict[str, T] = {}
    for value in values:
        if value.item_id in result:
            raise ModelProjectionError(f"{field}_duplicate", f"{field} item IDs must be unique")
        result[value.item_id] = value
    return result


def _canonical_ids(values: tuple[str, ...], field: str) -> tuple[str, ...]:
    checked = tuple(_stable(value, field) for value in values)
    if len(set(checked)) != len(checked):
        raise ModelProjectionError("stable_id_duplicate", f"{field} values must be unique")
    return tuple(sorted(checked))


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ModelProjectionError("stable_id_invalid", f"{field} must be a trimmed nonempty string")
    return value


def _integer(value: object, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ModelProjectionError("integer_invalid", f"{field} is outside its supported range")
    return value


def _digest(payload: object) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def _depth(path: str) -> int:
    return path.count("/")


__all__ = [
    "SIGHT_CATEGORY",
    "BaselineModelInstance",
    "CapacityLimit",
    "CapacityUse",
    "ItemAvailability",
    "LoadoutModelMode",
    "ModelProjectionError",
    "ParentSlotRule",
    "ProcurementChoice",
    "ProcurementSourceKind",
    "ProductionLoadoutModel",
    "ProductionModelCandidate",
    "ProductionModelSlot",
    "ProjectedItemProcurement",
    "ProjectionLimits",
    "blocked_purchase_ids",
    "procurement_from_route_selection",
    "project_reachable_model",
    "sight_items",
    "without_sights",
]
