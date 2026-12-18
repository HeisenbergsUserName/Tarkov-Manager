"""Pure domain contracts for deterministic default-preset trees.

This module intentionally has no persistence, pricing, CLI, or solver dependency.  It
turns an API default-preset multiset into a stable instance tree that later milestone
layers can consume without reconstructing identity.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from urllib.parse import quote, unquote

from .errors import validation_error


class BaselineType(StrEnum):
    DEFAULT_PRESET = "default_preset"
    CUSTOM = "custom"


@dataclass(frozen=True, slots=True)
class SlotDefinition:
    slot_id: str
    required: bool = False
    allowed_item_ids: tuple[str, ...] = ()
    excluded_item_ids: tuple[str, ...] = ()
    allowed_category_ids: tuple[str, ...] = ()
    excluded_category_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ItemDefinition:
    item_id: str
    types: tuple[str, ...] = ()
    category_ids: tuple[str, ...] = ()
    slots: tuple[SlotDefinition, ...] = ()
    conflicting_item_ids: tuple[str, ...] = ()
    conflicting_category_ids: tuple[str, ...] = ()
    conflicting_slot_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PresetContent:
    item_id: str
    count: int


@dataclass(frozen=True, slots=True)
class PresetDefinition:
    preset_id: str
    types: tuple[str, ...]
    base_item_id: str
    contents: tuple[PresetContent, ...]


@dataclass(frozen=True, slots=True, order=True)
class PresetInstance:
    item_id: str
    ordinal: int


@dataclass(frozen=True, slots=True)
class PathSegment:
    slot_index: int
    slot_id: str
    item_id: str
    ordinal: int


@dataclass(frozen=True, slots=True)
class ParsedInstancePath:
    root_item_id: str
    segments: tuple[PathSegment, ...]


@dataclass(frozen=True, slots=True)
class PresetNode:
    instance: PresetInstance
    instance_path: str
    parent_path: str | None
    slot_index: int | None
    slot_id: str | None

    @property
    def item_id(self) -> str:
        return self.instance.item_id

    @property
    def ordinal(self) -> int:
        return self.instance.ordinal


@dataclass(frozen=True, slots=True)
class PresetEdge:
    parent_path: str
    child_path: str
    slot_index: int
    slot_id: str


@dataclass(frozen=True, slots=True)
class HydratedPreset:
    root_item_id: str
    preset_id: str
    nodes: tuple[PresetNode, ...]
    edges: tuple[PresetEdge, ...]

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(node.instance_path for node in self.nodes)

    @property
    def nodes_by_path(self) -> Mapping[str, PresetNode]:
        return MappingProxyType({node.instance_path: node for node in self.nodes})


@dataclass(frozen=True, slots=True)
class BaselineSelection:
    must_remove_paths: tuple[str, ...]
    locked_paths: tuple[str, ...]


class TreeChangeKind(StrEnum):
    KEPT = "kept"
    REPLACED = "replaced"
    MOVED = "moved"
    REMOVED = "removed"
    ADDED = "added"


@dataclass(frozen=True, slots=True)
class TreeChange:
    kind: TreeChangeKind
    item_id: str
    baseline_path: str | None = None
    final_path: str | None = None
    other_item_id: str | None = None
    caused_by_ancestor_path: str | None = None


@dataclass(frozen=True, slots=True)
class _Placement:
    parent: PresetInstance
    child: PresetInstance
    slot_index: int
    slot_id: str


def _encoded(value: str) -> str:
    if not value:
        raise ValueError("path identifiers must not be empty")
    return quote(value, safe="-._~")


def format_root_path(root_item_id: str) -> str:
    return f"root:{_encoded(root_item_id)}"


def format_child_path(parent_path: str, slot_index: int, slot_id: str, item_id: str, ordinal: int) -> str:
    if slot_index < 0 or ordinal < 0:
        raise ValueError("path indexes must be non-negative")
    parse_instance_path(parent_path)
    return f"{parent_path}/{slot_index}:{_encoded(slot_id)}:{_encoded(item_id)}:{ordinal}"


def parse_instance_path(path: str) -> ParsedInstancePath:
    parts = path.split("/")
    if not parts or not parts[0].startswith("root:"):
        raise ValueError("instance path must start with root:")
    encoded_root = parts[0][5:]
    root = unquote(encoded_root)
    if not root or _encoded(root) != encoded_root:
        raise ValueError("instance path root is not canonical")
    segments: list[PathSegment] = []
    for raw in parts[1:]:
        fields = raw.split(":")
        if len(fields) != 4:
            raise ValueError("instance path segment must contain four fields")
        slot_index_raw, encoded_slot, encoded_item, ordinal_raw = fields
        if not slot_index_raw.isdigit() or not ordinal_raw.isdigit():
            raise ValueError("instance path indexes must be decimal integers")
        if (slot_index_raw != "0" and slot_index_raw.startswith("0")) or (
            ordinal_raw != "0" and ordinal_raw.startswith("0")
        ):
            raise ValueError("instance path indexes must be canonical")
        slot_id, item_id = unquote(encoded_slot), unquote(encoded_item)
        if _encoded(slot_id) != encoded_slot or _encoded(item_id) != encoded_item:
            raise ValueError("instance path identifiers are not canonical")
        segments.append(PathSegment(int(slot_index_raw), slot_id, item_id, int(ordinal_raw)))
    return ParsedInstancePath(root, tuple(segments))


def hydrate_default_preset(
    root_item_id: str,
    requested_preset_id: str,
    preset: PresetDefinition,
    items: Mapping[str, ItemDefinition],
    *,
    baseline_type: BaselineType = BaselineType.DEFAULT_PRESET,
) -> HydratedPreset:
    """Validate and deterministically hydrate one API default preset."""
    if baseline_type is not BaselineType.DEFAULT_PRESET:
        raise validation_error(
            "unsupported_baseline_type",
            "Only the API default preset baseline is supported.",
            baselineType=str(baseline_type),
        )
    if requested_preset_id != preset.preset_id:
        raise validation_error(
            "default_preset_mismatch",
            "The requested preset is not the root item's API default preset.",
            requestedPresetId=requested_preset_id,
            defaultPresetId=preset.preset_id,
        )
    if "preset" not in preset.types:
        raise validation_error("preset_type_invalid", "The referenced item is not a preset.", presetId=preset.preset_id)
    if preset.base_item_id != root_item_id:
        raise validation_error(
            "preset_base_item_mismatch",
            "The preset base item does not match the requested root.",
            rootItemId=root_item_id,
            baseItemId=preset.base_item_id,
        )

    counts: Counter[str] = Counter()
    for content in preset.contents:
        if isinstance(content.count, bool) or not isinstance(content.count, int) or content.count <= 0:
            raise validation_error(
                "preset_count_invalid",
                "Preset item counts must be positive integers.",
                itemId=content.item_id,
                count=content.count,
            )
        counts[content.item_id] += content.count
    if counts[root_item_id] != 1:
        raise validation_error(
            "preset_root_count_invalid",
            "A default preset must contain exactly one root instance.",
            rootItemId=root_item_id,
            count=counts[root_item_id],
        )

    missing = tuple(sorted(item_id for item_id in counts if item_id not in items))
    if missing:
        raise validation_error(
            "preset_item_missing", "Preset items are missing from the local compatibility graph.", itemIds=missing
        )
    filtered_counts = {item_id: count for item_id, count in counts.items() if "ammo" not in items[item_id].types}
    instances = tuple(
        PresetInstance(item_id, ordinal)
        for item_id in sorted(filtered_counts)
        for ordinal in range(filtered_counts[item_id])
    )
    root = PresetInstance(root_item_id, 0)
    _validate_global_conflicts(instances, items)
    placements = _find_placements(root, instances, items)
    if placements is None:
        raise validation_error(
            "preset_hydration_invalid",
            "The preset multiset cannot be reconstructed as one complete legal tree.",
            rootItemId=root_item_id,
            orphanInstances=tuple(
                {"itemId": instance.item_id, "ordinal": instance.ordinal} for instance in instances if instance != root
            ),
        )
    return _build_tree(root, preset.preset_id, placements)


def _validate_global_conflicts(instances: tuple[PresetInstance, ...], items: Mapping[str, ItemDefinition]) -> None:
    for index, left in enumerate(instances):
        left_item = items[left.item_id]
        for right in instances[index + 1 :]:
            right_item = items[right.item_id]
            if _items_conflict(left_item, right_item):
                raise validation_error(
                    "preset_hydration_invalid",
                    "The preset contains mutually conflicting items.",
                    conflict={"leftItemId": left.item_id, "rightItemId": right.item_id},
                )


def _items_conflict(left: ItemDefinition, right: ItemDefinition) -> bool:
    return (
        right.item_id in left.conflicting_item_ids
        or left.item_id in right.conflicting_item_ids
        or bool(set(right.category_ids).intersection(left.conflicting_category_ids))
        or bool(set(left.category_ids).intersection(right.conflicting_category_ids))
    )


def _slot_accepts(slot: SlotDefinition, child: ItemDefinition) -> bool:
    if child.item_id in slot.excluded_item_ids or set(child.category_ids).intersection(slot.excluded_category_ids):
        return False
    return child.item_id in slot.allowed_item_ids or bool(
        set(child.category_ids).intersection(slot.allowed_category_ids)
    )


def _find_placements(
    root: PresetInstance, instances: tuple[PresetInstance, ...], items: Mapping[str, ItemDefinition]
) -> tuple[_Placement, ...] | None:
    placed = {root}
    depths = {root: 0}
    placements: list[_Placement] = []
    occupied: set[tuple[PresetInstance, int]] = set()

    def complete_is_valid() -> bool:
        for instance in placed:
            definition = items[instance.item_id]
            for slot_index, slot in enumerate(definition.slots):
                if slot.required and (instance, slot_index) not in occupied:
                    return False
        for placement in placements:
            child = items[placement.child.item_id]
            other_slots = {edge.slot_id for edge in placements if edge != placement}
            if other_slots.intersection(child.conflicting_slot_ids):
                return False
        return True

    def search() -> tuple[_Placement, ...] | None:
        if len(placed) == len(instances):
            return tuple(placements) if complete_is_valid() else None
        candidates: list[tuple[tuple[object, ...], _Placement]] = []
        for parent in placed:
            parent_item = items[parent.item_id]
            for slot_index, slot in enumerate(parent_item.slots):
                if (parent, slot_index) in occupied:
                    continue
                for child in instances:
                    if child in placed or not _slot_accepts(slot, items[child.item_id]):
                        continue
                    key = (
                        depths[parent],
                        parent.item_id,
                        parent.ordinal,
                        slot_index,
                        slot.slot_id,
                        child.item_id,
                        child.ordinal,
                    )
                    candidates.append((key, _Placement(parent, child, slot_index, slot.slot_id)))
        for _, placement in sorted(candidates, key=lambda value: value[0]):
            placed.add(placement.child)
            depths[placement.child] = depths[placement.parent] + 1
            placements.append(placement)
            occupied.add((placement.parent, placement.slot_index))
            result = search()
            if result is not None:
                return result
            occupied.remove((placement.parent, placement.slot_index))
            placements.pop()
            depths.pop(placement.child)
            placed.remove(placement.child)
        return None

    return search()


def _build_tree(root: PresetInstance, preset_id: str, placements: tuple[_Placement, ...]) -> HydratedPreset:
    children: dict[PresetInstance, list[_Placement]] = {}
    for placement in placements:
        children.setdefault(placement.parent, []).append(placement)
    nodes: list[PresetNode] = []
    edges: list[PresetEdge] = []

    def visit(instance: PresetInstance, path: str, parent_path: str | None, incoming: _Placement | None) -> None:
        nodes.append(
            PresetNode(
                instance,
                path,
                parent_path,
                incoming.slot_index if incoming else None,
                incoming.slot_id if incoming else None,
            )
        )
        ordered_children = sorted(
            children.get(instance, ()), key=lambda edge: (edge.slot_index, edge.slot_id, edge.child)
        )
        for placement in ordered_children:
            child_path = format_child_path(
                path, placement.slot_index, placement.slot_id, placement.child.item_id, placement.child.ordinal
            )
            edges.append(PresetEdge(path, child_path, placement.slot_index, placement.slot_id))
            visit(placement.child, child_path, path, placement)

    visit(root, format_root_path(root.item_id), None, None)
    return HydratedPreset(root.item_id, preset_id, tuple(nodes), tuple(edges))


def validate_baseline_selection(
    tree: HydratedPreset,
    *,
    disabled_item_ids: tuple[str, ...] = (),
    excluded_item_ids: tuple[str, ...] = (),
    locked_paths: tuple[str, ...] = (),
    locked_subtree_paths: tuple[str, ...] = (),
) -> BaselineSelection:
    nodes = tree.nodes_by_path
    requested_locks = tuple(dict.fromkeys((*locked_paths, *locked_subtree_paths)))
    missing = tuple(path for path in requested_locks if path not in nodes)
    if missing:
        raise validation_error(
            "locked_path_not_found", "A locked path does not exist in the current baseline.", paths=missing
        )
    must_remove_ids = set(disabled_item_ids).union(excluded_item_ids)
    must_remove = tuple(node.instance_path for node in tree.nodes if node.item_id in must_remove_ids)
    expanded = {format_root_path(tree.root_item_id)}
    for path in locked_paths:
        expanded.update(_path_ancestors(path))
    for path in locked_subtree_paths:
        expanded.update(_path_ancestors(path))
        expanded.update(candidate for candidate in nodes if candidate == path or candidate.startswith(f"{path}/"))
    locked_by_item = Counter(nodes[path].item_id for path in expanded)
    duplicates = tuple(sorted(item_id for item_id, count in locked_by_item.items() if count > 1))
    if duplicates:
        raise validation_error(
            "duplicate_locked_instances",
            "Multiple locked baseline instances have the same item id.",
            itemIds=duplicates,
            paths=tuple(path for path in tree.paths if path in expanded and nodes[path].item_id in duplicates),
        )
    conflicts = tuple(path for path in tree.paths if path in expanded and path in must_remove)
    if conflicts:
        raise validation_error(
            "locked_excluded_conflict",
            "A retained instance is also disabled or excluded.",
            paths=conflicts,
            itemIds=tuple(nodes[path].item_id for path in conflicts),
        )
    return BaselineSelection(must_remove, tuple(path for path in tree.paths if path in expanded))


def _path_ancestors(path: str) -> tuple[str, ...]:
    parse_instance_path(path)
    parts = path.split("/")
    return tuple("/".join(parts[:index]) for index in range(1, len(parts) + 1))


def diff_preset_trees(baseline: HydratedPreset, final: HydratedPreset) -> tuple[TreeChange, ...]:
    """Return structural changes without attaching price or reuse-cost semantics."""
    baseline_by_path = dict(baseline.nodes_by_path)
    final_by_path = dict(final.nodes_by_path)
    unmatched_baseline = set(baseline_by_path)
    unmatched_final = set(final_by_path)
    changes: list[TreeChange] = []

    for path in baseline.paths:
        before = baseline_by_path[path]
        after = final_by_path.get(path)
        if after is not None and after.item_id == before.item_id:
            changes.append(TreeChange(TreeChangeKind.KEPT, before.item_id, path, path))
            unmatched_baseline.remove(path)
            unmatched_final.remove(path)

    baseline_locations = {_location(baseline_by_path[path]): path for path in unmatched_baseline}
    final_locations = {_location(final_by_path[path]): path for path in unmatched_final}
    replaced_paths: list[tuple[str, str]] = []
    for location in sorted(set(baseline_locations).intersection(final_locations), key=str):
        before_path, after_path = baseline_locations[location], final_locations[location]
        before, after = baseline_by_path[before_path], final_by_path[after_path]
        changes.append(
            TreeChange(TreeChangeKind.REPLACED, before.item_id, before_path, after_path, other_item_id=after.item_id)
        )
        replaced_paths.append((before_path, after_path))
        unmatched_baseline.remove(before_path)
        unmatched_final.remove(after_path)

    baseline_counts = Counter(node.item_id for node in baseline.nodes)
    for before_path in tuple(path for path in baseline.paths if path in unmatched_baseline):
        before = baseline_by_path[before_path]
        candidates = [
            path for path in final.paths if path in unmatched_final and final_by_path[path].item_id == before.item_id
        ]
        if baseline_counts[before.item_id] == 1 and len(candidates) == 1:
            after_path = candidates[0]
            changes.append(TreeChange(TreeChangeKind.MOVED, before.item_id, before_path, after_path))
            unmatched_baseline.remove(before_path)
            unmatched_final.remove(after_path)

    for path in baseline.paths:
        if path in unmatched_baseline:
            changes.append(
                TreeChange(
                    TreeChangeKind.REMOVED,
                    baseline_by_path[path].item_id,
                    baseline_path=path,
                    caused_by_ancestor_path=_changed_ancestor(path, [before for before, _ in replaced_paths]),
                )
            )
    for path in final.paths:
        if path in unmatched_final:
            changes.append(
                TreeChange(
                    TreeChangeKind.ADDED,
                    final_by_path[path].item_id,
                    final_path=path,
                    caused_by_ancestor_path=_changed_ancestor(path, [after for _, after in replaced_paths]),
                )
            )
    return tuple(changes)


def _location(node: PresetNode) -> tuple[str | None, int | None, str | None]:
    return node.parent_path, node.slot_index, node.slot_id


def _changed_ancestor(path: str, changed_paths: list[str]) -> str | None:
    ancestors = [candidate for candidate in changed_paths if path.startswith(f"{candidate}/")]
    return max(ancestors, key=len) if ancestors else None
