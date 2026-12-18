"""Exact unique-batch accounting for sensitivity-only official preset breakdown."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations

MAX_RUB = 9_223_372_036_854_775_807
MAX_ENUMERATED_PRESETS = 16


class ProcurementError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class TargetInstance:
    path: str
    item_id: str


@dataclass(frozen=True, slots=True)
class PresetSupplyInstance:
    instance_id: str
    item_id: str
    ammunition: bool = False
    highest_legal_trader_rub: int | None = None


@dataclass(frozen=True, slots=True)
class OfficialPresetOffer:
    preset_id: str
    batch_id: str
    purchase_cost_rub: int
    instances: tuple[PresetSupplyInstance, ...]


@dataclass(frozen=True, slots=True)
class IndependentRoute:
    item_id: str
    batch_id: str
    unit_cost_rub: int


@dataclass(frozen=True, slots=True)
class ProcurementBatch:
    batch_id: str
    source_kind: str
    source_id: str
    purchase_cost_rub: int
    eligible_recovery_rub: int
    net_cost_rub: int
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProcurementNodeReference:
    path: str
    item_id: str
    supplied_instance_id: str
    procurement_batch_id: str
    node_cost_rub: int = 0


@dataclass(frozen=True, slots=True)
class ProcurementPlan:
    source_policy: str
    batches: tuple[ProcurementBatch, ...]
    node_references: tuple[ProcurementNodeReference, ...]
    new_purchase_pool_rub: int
    baseline_recovery_pool_rub: int
    net_cost_rub: int
    warnings: tuple[str, ...]


def plan_procurement(
    targets: tuple[TargetInstance, ...],
    independent_routes: tuple[IndependentRoute, ...],
    *,
    official_presets: tuple[OfficialPresetOffer, ...] = (),
    allow_joint_preset: bool = False,
    baseline_recovery_pool_rub: int = 0,
) -> ProcurementPlan:
    """Choose exact independent/preset batches; preset sources are opt-in for sensitivity only."""
    checked_targets = tuple(sorted((_target(value) for value in targets), key=lambda value: value.path))
    if len({value.path for value in checked_targets}) != len(checked_targets):
        raise ProcurementError("target_path_duplicate", "target paths must be unique")
    routes = tuple(sorted((_route(value) for value in independent_routes), key=lambda value: value.item_id))
    if len({value.item_id for value in routes}) != len(routes):
        raise ProcurementError("independent_route_duplicate", "independent item routes must be unique")
    if len({value.batch_id for value in routes}) != len(routes):
        raise ProcurementError("independent_batch_duplicate", "independent batch ids must be unique")
    presets = tuple(sorted((_preset(value) for value in official_presets), key=lambda value: value.batch_id))
    if len({value.batch_id for value in presets}) != len(presets):
        raise ProcurementError("preset_batch_duplicate", "preset batch ids must be unique")
    if len(presets) > MAX_ENUMERATED_PRESETS:
        raise ProcurementError("preset_enumeration_limit", "too many preset offers for the exact bounded oracle")
    if {value.batch_id for value in routes}.intersection(value.batch_id for value in presets):
        raise ProcurementError("procurement_batch_duplicate", "batch ids must be unique across all sources")
    route_by_item = {value.item_id: value for value in routes}
    missing = tuple(sorted({value.item_id for value in checked_targets if value.item_id not in route_by_item}))
    preset_supply_items = {
        instance.item_id for preset in presets for instance in preset.instances if not instance.ammunition
    }
    if missing and (not allow_joint_preset or not set(missing) <= preset_supply_items):
        raise ProcurementError("independent_route_missing", f"missing independent routes: {', '.join(missing)}")
    baseline = _rub(baseline_recovery_pool_rub, "baseline_recovery_pool_rub")

    subsets: list[tuple[OfficialPresetOffer, ...]] = [()]
    if allow_joint_preset:
        subsets.extend(
            tuple(combination) for count in range(1, len(presets) + 1) for combination in combinations(presets, count)
        )
    candidates = tuple(
        candidate
        for subset in subsets
        if (candidate := _plan_subset(checked_targets, route_by_item, subset, baseline)) is not None
    )
    if not candidates:
        raise ProcurementError("procurement_unavailable", "no source combination can supply every target instance")
    return min(candidates, key=_plan_key)


def _plan_subset(
    targets: tuple[TargetInstance, ...],
    routes: dict[str, IndependentRoute],
    presets: tuple[OfficialPresetOffer, ...],
    baseline: int,
) -> ProcurementPlan | None:
    available: dict[str, list[tuple[int, PresetSupplyInstance]]] = {}
    for preset_index, preset in enumerate(presets):
        for instance in preset.instances:
            if not instance.ammunition:
                available.setdefault(instance.item_id, []).append((preset_index, instance))
    for values in available.values():
        values.sort(key=lambda value: (value[0], _recovery_rank(value[1])))

    targets_by_item: dict[str, list[TargetInstance]] = {}
    for target in targets:
        targets_by_item.setdefault(target.item_id, []).append(target)
    item_groups = tuple((item_id, tuple(values)) for item_id, values in sorted(targets_by_item.items()))

    best: ProcurementPlan | None = None

    def visit(
        group_index: int,
        references: tuple[ProcurementNodeReference, ...],
        used_instances: frozenset[tuple[str, str]],
        used_preset_indices: frozenset[int],
        independent_counts: tuple[tuple[str, int], ...],
    ) -> None:
        nonlocal best
        if group_index == len(item_groups):
            # A preset that supplies no retained target is not a valid arbitrage-only source.
            if len(used_preset_indices) != len(presets):
                return
            plan = _build_plan(
                presets,
                routes,
                used_instances,
                dict(independent_counts),
                references,
                baseline,
            )
            if best is None or _plan_key(plan) < _plan_key(best):
                best = plan
            return

        item_id, item_targets = item_groups[group_index]
        route = routes.get(item_id)
        for selected, route_count in _item_allocations(
            len(item_targets),
            available.get(item_id, ()),
            presets,
            route is not None,
        ):
            sources: list[tuple[str, str, int | None]] = [
                (presets[preset_index].batch_id, instance.instance_id, preset_index)
                for preset_index, instance in selected
            ]
            if route is not None:
                sources.extend(
                    (route.batch_id, f"independent:{route.item_id}:{occurrence}", None)
                    for occurrence in range(route_count)
                )
            sources.sort(key=lambda value: (value[0], value[1]))
            new_references = tuple(
                ProcurementNodeReference(target.path, item_id, instance_id, batch_id)
                for target, (batch_id, instance_id, _preset_index) in zip(item_targets, sources, strict=True)
            )
            selected_keys = frozenset(
                (presets[preset_index].batch_id, instance.instance_id) for preset_index, instance in selected
            )
            selected_presets = frozenset(preset_index for preset_index, _instance in selected)
            counts = dict(independent_counts)
            if route is not None and route_count:
                counts[route.batch_id] = route_count
            visit(
                group_index + 1,
                references + new_references,
                used_instances | selected_keys,
                used_preset_indices | selected_presets,
                tuple(sorted(counts.items())),
            )

    visit(0, (), frozenset(), frozenset(), ())
    return best


def _item_allocations(
    demand: int,
    available: tuple[tuple[int, PresetSupplyInstance], ...] | list[tuple[int, PresetSupplyInstance]],
    presets: tuple[OfficialPresetOffer, ...],
    has_independent_route: bool,
) -> Iterator[tuple[tuple[tuple[int, PresetSupplyInstance], ...], int]]:
    supplies_by_preset: list[list[PresetSupplyInstance]] = [[] for _preset in presets]
    for preset_index, instance in available:
        supplies_by_preset[preset_index].append(instance)
    for supplies in supplies_by_preset:
        supplies.sort(key=_recovery_rank)

    counts = [0] * len(presets)

    def enumerate_counts(preset_index: int, remaining: int) -> Iterator[tuple[tuple[int, ...], int]]:
        if preset_index == len(presets):
            if has_independent_route or remaining == 0:
                yield tuple(counts), remaining
            return
        for count in range(min(len(supplies_by_preset[preset_index]), remaining) + 1):
            counts[preset_index] = count
            yield from enumerate_counts(preset_index + 1, remaining - count)

    for allocation, route_count in enumerate_counts(0, demand):
        selected = tuple(
            (preset_index, instance)
            for preset_index, count in enumerate(allocation)
            for instance in supplies_by_preset[preset_index][:count]
        )
        yield selected, route_count


def _build_plan(
    presets: tuple[OfficialPresetOffer, ...],
    routes: dict[str, IndependentRoute],
    used_instances: frozenset[tuple[str, str]],
    independent_counts: dict[str, int],
    references: tuple[ProcurementNodeReference, ...],
    baseline: int,
) -> ProcurementPlan:
    used_preset_batches = {batch_id for batch_id, _instance_id in used_instances}

    batches: list[ProcurementBatch] = []
    warnings: set[str] = set()
    preset_by_batch = {preset.batch_id: preset for preset in presets}
    for batch_id in sorted(used_preset_batches):
        preset = preset_by_batch[batch_id]
        retained = {instance_id for source, instance_id in used_instances if source == batch_id}
        recovery = 0
        missing_recovery = False
        for instance in preset.instances:
            if instance.instance_id in retained or instance.ammunition:
                continue
            if instance.highest_legal_trader_rub is None:
                missing_recovery = True
                continue
            recovery = _add_rub(recovery, instance.highest_legal_trader_rub)
        batch_warnings: list[str] = []
        if missing_recovery:
            batch_warnings.append("missing_recovery_quote")
        if recovery > preset.purchase_cost_rub:
            batch_warnings.append("preset_recovery_exceeds_purchase")
        warnings.update(batch_warnings)
        batches.append(
            ProcurementBatch(
                batch_id,
                "default_preset",
                preset.preset_id,
                preset.purchase_cost_rub,
                recovery,
                max(preset.purchase_cost_rub - recovery, 0),
                tuple(batch_warnings),
            )
        )
    route_by_batch = {route.batch_id: route for route in routes.values()}
    for batch_id, count in sorted(independent_counts.items()):
        route = route_by_batch[batch_id]
        purchase = _multiply_rub(route.unit_cost_rub, count)
        batches.append(ProcurementBatch(batch_id, "route", route.item_id, purchase, 0, purchase, ()))
    purchase_pool = 0
    for batch in batches:
        purchase_pool = _add_rub(purchase_pool, batch.net_cost_rub)
    return ProcurementPlan(
        "joint_preset_breakdown" if used_preset_batches else "independent_routes",
        tuple(sorted(batches, key=lambda value: value.batch_id)),
        tuple(sorted(references, key=lambda value: value.path)),
        purchase_pool,
        baseline,
        purchase_pool - baseline,
        tuple(sorted(warnings)),
    )


def _plan_key(
    value: ProcurementPlan,
) -> tuple[int, int, tuple[str, ...], tuple[tuple[str, str, str], ...]]:
    return (
        value.net_cost_rub,
        value.new_purchase_pool_rub,
        tuple(batch.batch_id for batch in value.batches),
        tuple((node.path, node.procurement_batch_id, node.supplied_instance_id) for node in value.node_references),
    )


def _recovery_rank(value: PresetSupplyInstance) -> tuple[int, str]:
    return (value.highest_legal_trader_rub or 0, value.instance_id)


def _target(value: TargetInstance) -> TargetInstance:
    return TargetInstance(_stable(value.path, "target path"), _stable(value.item_id, "target item_id"))


def _route(value: IndependentRoute) -> IndependentRoute:
    return IndependentRoute(
        _stable(value.item_id, "route item_id"),
        _stable(value.batch_id, "route batch_id"),
        _rub(value.unit_cost_rub, "unit_cost_rub"),
    )


def _preset(value: OfficialPresetOffer) -> OfficialPresetOffer:
    instances = tuple(sorted((_supply(row) for row in value.instances), key=lambda row: row.instance_id))
    if not instances or len({row.instance_id for row in instances}) != len(instances):
        raise ProcurementError("preset_instances_invalid", "preset supply instances must be nonempty and unique")
    return OfficialPresetOffer(
        _stable(value.preset_id, "preset_id"),
        _stable(value.batch_id, "batch_id"),
        _rub(value.purchase_cost_rub, "purchase_cost_rub"),
        instances,
    )


def _supply(value: PresetSupplyInstance) -> PresetSupplyInstance:
    if not isinstance(value.ammunition, bool):
        raise ProcurementError("ammunition_flag_invalid", "ammunition must be boolean")
    recovery = (
        None
        if value.highest_legal_trader_rub is None
        else _rub(value.highest_legal_trader_rub, "highest_legal_trader_rub")
    )
    return PresetSupplyInstance(
        _stable(value.instance_id, "supply instance_id"),
        _stable(value.item_id, "supply item_id"),
        value.ammunition,
        recovery,
    )


def _rub(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_RUB:
        raise ProcurementError("rub_invalid", f"{field} must be a nonnegative signed 64-bit integer")
    return value


def _add_rub(left: int, right: int) -> int:
    result = left + right
    if result > MAX_RUB:
        raise ProcurementError("rub_overflow", "RUB sum exceeds signed 64-bit range")
    return result


def _multiply_rub(value: int, count: int) -> int:
    result = value * count
    if result > MAX_RUB:
        raise ProcurementError("rub_overflow", "RUB product exceeds signed 64-bit range")
    return result


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ProcurementError("stable_id_invalid", f"{field} must be a trimmed nonempty string")
    return value
