"""Pure head-equipment compatibility over published Catalog DTO facts."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import product

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO

_MAX_ENUMERATED_ATTACHMENT_PATHS = 4096
_MAX_ATTACHMENT_PATH_COMBINATIONS = 8192


@dataclass(frozen=True, slots=True)
class HeadTaxonomy:
    """Versioned category projection supplied by the Catalog adapter."""

    helmet_categories: frozenset[str]
    attachment_categories: frozenset[str]
    headset_categories: frozenset[str]
    face_cover_categories: frozenset[str]
    night_vision_categories: frozenset[str]
    thermal_categories: frozenset[str]
    eye_coverage_categories: frozenset[str]
    headset_blocking_categories: frozenset[str]

    def __post_init__(self) -> None:
        for field_name in self.__dataclass_fields__:
            values = frozenset(getattr(self, field_name))
            if any(not isinstance(value, str) or not value.strip() or value != value.strip() for value in values):
                raise ValueError(f"{field_name} must contain trimmed, non-empty category IDs")
            object.__setattr__(self, field_name, values)


@dataclass(frozen=True, slots=True, order=True)
class HeadRejection:
    code: str
    item_ids: tuple[str, ...]
    slot_id: str | None = None


@dataclass(frozen=True, slots=True, order=True)
class AttachmentChainEntry:
    depth: int
    parent_item_id: str
    slot_id: str
    item_id: str


@dataclass(frozen=True, slots=True)
class HeadCompatibilityResult:
    compatible: bool
    helmet_id: str
    requested_item_ids: tuple[str, ...]
    resolved_item_ids: tuple[str, ...]
    attachment_chain: tuple[AttachmentChainEntry, ...]
    rejections: tuple[HeadRejection, ...]


@dataclass(frozen=True, slots=True)
class _AllowedPathSearch:
    paths_by_item: dict[str, tuple[tuple[AttachmentChainEntry, ...], ...]]
    truncated: bool


def evaluate_head_loadout(
    items: tuple[CatalogItemDTO, ...],
    taxonomy: HeadTaxonomy,
    *,
    helmet_id: str,
    selected_item_ids: tuple[str, ...],
) -> HeadCompatibilityResult:
    """Resolve helmet attachment closure and report every deterministic rejection."""
    checked_helmet = _stable_id(helmet_id, "helmet_id")
    requested = tuple(sorted(_stable_id(item_id, "selected_item_id") for item_id in selected_item_ids))
    rejections: set[HeadRejection] = set()
    item_map = _item_map(items, rejections)

    duplicates = tuple(sorted(item_id for item_id, count in Counter(requested).items() if count > 1))
    if duplicates:
        rejections.add(HeadRejection("duplicate_selection", duplicates))

    helmet = item_map.get(checked_helmet)
    if helmet is None:
        rejections.add(HeadRejection("item_missing", (checked_helmet,)))
    elif not _has_category(helmet, taxonomy.helmet_categories):
        rejections.add(HeadRejection("helmet_required", (checked_helmet,)))

    for item_id in requested:
        if item_id not in item_map:
            rejections.add(HeadRejection("item_missing", (item_id,)))

    _validate_catalog_references(item_map, rejections)
    path_search = _AllowedPathSearch({}, False)
    if helmet is not None:
        _detect_reachable_cycles(item_map, checked_helmet, rejections)
        path_search = _allowed_paths(item_map, checked_helmet)

    selected_existing = tuple(item_map[item_id] for item_id in sorted(set(requested)) if item_id in item_map)
    headsets = tuple(item for item in selected_existing if _has_category(item, taxonomy.headset_categories))
    vision = tuple(
        item
        for item in selected_existing
        if _has_category(item, taxonomy.night_vision_categories | taxonomy.thermal_categories)
    )
    if len(headsets) > 1:
        rejections.add(HeadRejection("multiple_headsets", tuple(sorted(item.item_id for item in headsets))))
    if len(vision) > 1:
        rejections.add(HeadRejection("multiple_vision_devices", tuple(sorted(item.item_id for item in vision))))

    base_resolved_ids = {checked_helmet} if helmet is not None else set()
    path_choices: list[tuple[str, tuple[tuple[AttachmentChainEntry, ...], ...]]] = []
    unresolved_truncated_path = False
    for item in selected_existing:
        base_resolved_ids.add(item.item_id)
        roles = _roles(item, taxonomy)
        if "helmet" in roles:
            rejections.add(HeadRejection("multiple_helmets", tuple(sorted((checked_helmet, item.item_id)))))
            continue
        if not roles:
            rejections.add(HeadRejection("unsupported_head_item", (item.item_id,)))
            continue
        requires_mount = bool(roles & {"attachment", "night_vision", "thermal"})
        paths = path_search.paths_by_item.get(item.item_id, ())
        if requires_mount and not paths and not path_search.truncated:
            rejections.add(HeadRejection("attachment_not_allowed", (item.item_id,)))
        if requires_mount and not paths and path_search.truncated:
            unresolved_truncated_path = True
        if paths and (requires_mount or "face_cover" in roles):
            path_choices.append((item.item_id, paths))

    chain_entries, resolved_ids, path_rejections, combination_truncated = _choose_attachment_paths(
        item_map,
        taxonomy,
        base_resolved_ids,
        tuple(path_choices),
    )
    rejections.update(path_rejections)
    if path_search.truncated and (path_rejections or unresolved_truncated_path):
        rejections.add(HeadRejection("attachment_path_search_truncated", (checked_helmet,)))
    if combination_truncated:
        rejections.add(HeadRejection("attachment_path_combinations_truncated", (checked_helmet,)))

    ordered_rejections = tuple(sorted(rejections, key=_rejection_key))
    ordered_chain = tuple(sorted(chain_entries))
    return HeadCompatibilityResult(
        compatible=not ordered_rejections,
        helmet_id=checked_helmet,
        requested_item_ids=requested,
        resolved_item_ids=tuple(sorted(resolved_ids)),
        attachment_chain=ordered_chain,
        rejections=ordered_rejections,
    )


def _item_map(items: tuple[CatalogItemDTO, ...], rejections: set[HeadRejection]) -> dict[str, CatalogItemDTO]:
    result: dict[str, CatalogItemDTO] = {}
    for item in sorted(items, key=lambda value: value.item_id):
        item_id = _stable_id(item.item_id, "catalog item_id")
        if item_id in result:
            rejections.add(HeadRejection("catalog_item_duplicate", (item_id,)))
            continue
        result[item_id] = item
    return result


def _validate_catalog_references(
    item_map: dict[str, CatalogItemDTO],
    rejections: set[HeadRejection],
) -> None:
    for item_id, item in sorted(item_map.items()):
        for conflict_id in sorted(item.conflicting_item_ids):
            if conflict_id not in item_map:
                rejections.add(HeadRejection("conflict_item_orphan", (item_id, conflict_id)))
        for slot in sorted(item.slots, key=lambda value: value.slot_id):
            overlap = set(slot.allowed_item_ids) & set(slot.excluded_item_ids)
            for target_id in sorted(overlap):
                rejections.add(HeadRejection("slot_filter_overlap", (item_id, target_id), slot.slot_id))
            for target_id in sorted(slot.allowed_item_ids):
                if target_id not in item_map:
                    rejections.add(HeadRejection("allowed_item_orphan", (item_id, target_id), slot.slot_id))
            for target_id in sorted(slot.excluded_item_ids):
                if target_id not in item_map:
                    rejections.add(HeadRejection("excluded_item_orphan", (item_id, target_id), slot.slot_id))


def _detect_reachable_cycles(
    item_map: dict[str, CatalogItemDTO],
    root_id: str,
    rejections: set[HeadRejection],
) -> None:
    visited: set[str] = set()
    active: list[str] = []

    def visit(item_id: str) -> None:
        if item_id in active:
            start = active.index(item_id)
            rejections.add(HeadRejection("allowed_items_cycle", (*active[start:], item_id)))
            return
        if item_id in visited or item_id not in item_map:
            return
        active.append(item_id)
        for _, target_id in _allowed_edges(item_map[item_id]):
            visit(target_id)
        active.pop()
        visited.add(item_id)

    visit(root_id)


def _allowed_paths(
    item_map: dict[str, CatalogItemDTO],
    root_id: str,
) -> _AllowedPathSearch:
    """Enumerate deterministic simple paths with an explicit global work bound."""
    collected: dict[str, list[tuple[AttachmentChainEntry, ...]]] = {}
    pending: list[tuple[str, tuple[AttachmentChainEntry, ...], frozenset[str]]] = [(root_id, (), frozenset((root_id,)))]
    enumerated = 0
    truncated = False
    while pending:
        parent_id, parent_path, visited = pending.pop()
        next_states: list[tuple[str, tuple[AttachmentChainEntry, ...], frozenset[str]]] = []
        for slot_id, target_id in _allowed_edges(item_map[parent_id]):
            if target_id not in item_map or target_id in visited:
                continue
            if enumerated >= _MAX_ENUMERATED_ATTACHMENT_PATHS:
                truncated = True
                pending.clear()
                break
            entry = AttachmentChainEntry(len(parent_path) + 1, parent_id, slot_id, target_id)
            target_path = (*parent_path, entry)
            collected.setdefault(target_id, []).append(target_path)
            enumerated += 1
            next_states.append((target_id, target_path, visited | {target_id}))
        pending.extend(reversed(next_states))
    return _AllowedPathSearch(
        paths_by_item={item_id: tuple(sorted(paths)) for item_id, paths in sorted(collected.items())},
        truncated=truncated,
    )


def _choose_attachment_paths(
    item_map: dict[str, CatalogItemDTO],
    taxonomy: HeadTaxonomy,
    base_resolved_ids: set[str],
    path_choices: tuple[tuple[str, tuple[tuple[AttachmentChainEntry, ...], ...]], ...],
) -> tuple[set[AttachmentChainEntry], set[str], set[HeadRejection], bool]:
    """Choose the first complete legal path combination, or explain every tested rejection."""
    option_sets = tuple(paths for _, paths in sorted(path_choices))
    combinations = product(*option_sets) if option_sets else iter(((),))
    all_rejections: set[HeadRejection] = set()
    first_chain: set[AttachmentChainEntry] | None = None
    first_resolved: set[str] | None = None

    for index, combination in enumerate(combinations):
        if index >= _MAX_ATTACHMENT_PATH_COMBINATIONS:
            return (
                first_chain or set(),
                first_resolved or set(base_resolved_ids),
                all_rejections,
                True,
            )
        chain = {entry for path in combination for entry in path}
        resolved = set(base_resolved_ids)
        resolved.update(entry.item_id for entry in chain)
        candidate_rejections: set[HeadRejection] = set()
        occupied_slots: dict[tuple[str, str], set[str]] = {}
        for entry in chain:
            occupied_slots.setdefault((entry.parent_item_id, entry.slot_id), set()).add(entry.item_id)
        for (parent_item_id, slot_id), child_ids in occupied_slots.items():
            if len(child_ids) > 1:
                candidate_rejections.add(
                    HeadRejection("slot_occupied", (parent_item_id, *tuple(sorted(child_ids))), slot_id)
                )
        _reject_catalog_conflicts(item_map, resolved, chain, candidate_rejections)
        _reject_eye_coverage(item_map, resolved, taxonomy, candidate_rejections)
        _reject_headset_blocks(item_map, resolved, taxonomy, candidate_rejections)
        if first_chain is None:
            first_chain = chain
            first_resolved = resolved
        if not candidate_rejections:
            return chain, resolved, set(), False
        all_rejections.update(candidate_rejections)

    return (
        first_chain or set(),
        first_resolved or set(base_resolved_ids),
        all_rejections,
        False,
    )


def _allowed_edges(item: CatalogItemDTO) -> tuple[tuple[str, str], ...]:
    edges: list[tuple[str, str]] = []
    for slot in sorted(item.slots, key=lambda value: value.slot_id):
        excluded = set(slot.excluded_item_ids)
        edges.extend((slot.slot_id, target) for target in sorted(slot.allowed_item_ids) if target not in excluded)
    return tuple(edges)


def _roles(item: CatalogItemDTO, taxonomy: HeadTaxonomy) -> frozenset[str]:
    roles: set[str] = set()
    categories = set(item.category_ids)
    for role, role_categories in (
        ("helmet", taxonomy.helmet_categories),
        ("attachment", taxonomy.attachment_categories),
        ("headset", taxonomy.headset_categories),
        ("face_cover", taxonomy.face_cover_categories),
        ("night_vision", taxonomy.night_vision_categories),
        ("thermal", taxonomy.thermal_categories),
    ):
        if categories & role_categories:
            roles.add(role)
    return frozenset(roles)


def _reject_catalog_conflicts(
    item_map: dict[str, CatalogItemDTO],
    resolved_ids: set[str],
    chain: set[AttachmentChainEntry],
    rejections: set[HeadRejection],
) -> None:
    installed_slots = tuple(sorted((entry.slot_id, entry.item_id) for entry in chain))
    for left_id in sorted(resolved_ids):
        left = item_map[left_id]
        for right_id in sorted(resolved_ids):
            if left_id >= right_id:
                continue
            right = item_map[right_id]
            if right_id in left.conflicting_item_ids or left_id in right.conflicting_item_ids:
                rejections.add(HeadRejection("item_conflict", (left_id, right_id)))
            if set(right.category_ids).intersection(left.conflicting_category_ids) or set(
                left.category_ids
            ).intersection(right.conflicting_category_ids):
                rejections.add(HeadRejection("category_conflict", (left_id, right_id)))
        for slot_id, child_id in installed_slots:
            if slot_id in left.conflicting_slot_ids:
                rejections.add(HeadRejection("slot_conflict", tuple(sorted((left_id, child_id))), slot_id))


def _reject_eye_coverage(
    item_map: dict[str, CatalogItemDTO],
    resolved_ids: set[str],
    taxonomy: HeadTaxonomy,
    rejections: set[HeadRejection],
) -> None:
    covering = tuple(
        item_id
        for item_id in sorted(resolved_ids)
        if _has_category(item_map[item_id], taxonomy.eye_coverage_categories)
    )
    if len(covering) > 1:
        rejections.add(HeadRejection("eye_coverage_conflict", covering))


def _reject_headset_blocks(
    item_map: dict[str, CatalogItemDTO],
    resolved_ids: set[str],
    taxonomy: HeadTaxonomy,
    rejections: set[HeadRejection],
) -> None:
    headsets = tuple(
        item_id for item_id in sorted(resolved_ids) if _has_category(item_map[item_id], taxonomy.headset_categories)
    )
    blockers = tuple(
        item_id
        for item_id in sorted(resolved_ids)
        if _has_category(item_map[item_id], taxonomy.headset_blocking_categories)
    )
    for blocker in blockers:
        for headset in headsets:
            if blocker != headset:
                rejections.add(HeadRejection("headset_blocked", tuple(sorted((blocker, headset)))))


def _has_category(item: CatalogItemDTO, categories: frozenset[str]) -> bool:
    return bool(set(item.category_ids) & categories)


def _stable_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be a trimmed, non-empty string")
    return value


def _rejection_key(reason: HeadRejection) -> tuple[object, ...]:
    return reason.code, reason.item_ids, reason.slot_id or ""
