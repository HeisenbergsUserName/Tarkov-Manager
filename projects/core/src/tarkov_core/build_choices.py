"""Index structural paths for the local build forms, independently of prices and player settings."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO
from tarkov_optimizer_cli.loadout_validation import is_optic, loadout_filter_scope

MAGAZINE_CATEGORY = "5448bc234bdc2d3c308b4569"


@dataclass(frozen=True)
class BuildChoices:
    parts: frozenset[str]
    root_parts: dict[str, list[int]]
    magazines: dict[str, list[str]]
    root_categories: set[str]
    policy_parts: frozenset[str]
    policy_categories: frozenset[str]


@lru_cache(maxsize=1)
def build_choices(catalog: tuple[CatalogItemDTO, ...], visible_ids: tuple[str, ...]) -> BuildChoices:
    """Return indexes into the same response's items array, avoiding repeated long IDs."""
    positions = {key: i for i, key in enumerate(visible_ids)}
    scope = loadout_filter_scope(catalog)
    roots = scope.item_ids - scope.filter_item_ids
    rows = [row for row in catalog if row.item_id in scope.item_ids]
    parts = frozenset(row.item_id for row in rows if not {"weapon", "gun"}.intersection(row.item_types))
    root_categories = {cat for row in rows if row.item_id in roots for cat in row.category_ids}
    # Each bit denotes one catalog row. Slot candidates and conflicts share the same bit positions.
    bits = {row.item_id: 1 << i for i, row in enumerate(rows)}
    categories: dict[str, int] = defaultdict(int)
    slot_conflicts: dict[str, int] = defaultdict(int)
    conflicts: dict[str, int] = defaultdict(int)
    for row in rows:
        bit = bits[row.item_id]
        for cat in row.category_ids:
            categories[cat] |= bit
        for slot_id in row.conflicting_slot_ids:
            slot_conflicts[slot_id] |= bit

    def ids(mask: int) -> Iterable[str]:
        while mask:
            bit = mask & -mask
            yield rows[bit.bit_length() - 1].item_id
            mask ^= bit

    # Remember both directions of conflicts even when declared only by a descendant.
    slots: list[tuple[int, int]] = []
    edges: dict[str, list[int]] = defaultdict(list)
    required: dict[str, tuple[int, ...]] = {}
    branches = 0
    for row in rows:
        key = row.item_id
        blocked = 0
        for cat in row.conflicting_category_ids:
            blocked |= categories[cat]
        for other in row.conflicting_item_ids:
            blocked |= bits.get(other, 0)
        conflicts[key] |= blocked
        for other in ids(blocked):
            conflicts[other] |= bits[key]
        needed = []
        for slot in row.slots:
            allowed = 0
            for child in slot.allowed_item_ids:
                if child in parts and child not in slot.excluded_item_ids:
                    allowed |= bits[child]
            if slot.required:
                needed.append(len(slots))
            if allowed:
                edges[key].append(len(slots))
                branches |= bits[key]
            slots.append((allowed, slot_conflicts.get(slot.slot_id, 0)))
        required[key] = tuple(sorted(needed, key=lambda i: slots[i][0].bit_count()))

    # A target path is legal iff all unfilled mandatory slots admit one joint completion.
    # Reuse a proven completion only if it fits the new path. A failed attempt is path-specific.
    witnesses: dict[tuple[int, ...], tuple[int, int]] = {}

    def complete(path: int, blocked: int, todo: tuple[int, ...]) -> tuple[int, int] | None:
        if not todo:
            return (0, 0)
        previous = witnesses.get(todo)
        if previous and not (previous[0] & (path | blocked) or previous[1] & path):
            return previous
        allowed, slot_blocked = slots[todo[0]]
        if slot_blocked & path:
            return None
        for child in ids(allowed & ~(path | blocked | slot_blocked)):
            bit = bits[child]
            conflicts_here = conflicts[child] | slot_blocked
            rest = complete(path | bit, blocked | conflicts_here, required[child] + todo[1:])
            if rest is not None:
                witnesses[todo] = (rest[0] | bit, rest[1] | conflicts_here)
                return witnesses[todo]
        return None

    # Upper bounds let shared subtrees stop as soon as all their items were seen.
    # On a cycle use the whole domain as a conservative bound until the DFS unwinds.
    bounds: dict[str, int] = {}

    def descendants(key: str) -> int:
        if key in bounds:
            return bounds[key]
        bounds[key] = -1
        result = 0
        for edge in edges[key]:
            result |= slots[edge][0]
        for child in ids(result & branches):
            result |= descendants(child)
        bounds[key] = result
        return result

    root_parts = {}
    magazines = {}
    for root in sorted(roots):
        descendants(root)
        reached = 0
        direct = 0
        pending: list[tuple[str, int, int, tuple[int, ...]]] = [(root, bits[root], conflicts[root], ())]
        while pending:
            key, path, blocked, open_slots = pending.pop()
            if key != root and not bounds[key] & ~reached:
                continue
            for edge in edges[key]:
                allowed, slot_blocked = slots[edge]
                if path & slot_blocked:
                    continue
                forbidden = blocked | slot_blocked
                children = allowed & ~(path | forbidden)
                todo = tuple(i for i in required[key] if i != edge) + open_slots
                for child in ids(children & (~reached | branches)):
                    bit = bits[child]
                    next_path = path | bit
                    next_blocked = forbidden | conflicts[child]
                    if complete(next_path, next_blocked, required[child] + todo) is None:
                        continue
                    reached |= bit
                    if key == root:
                        direct |= bit
                    # A second path to the same part may admit different descendants.
                    if bit & branches:
                        pending.append((child, next_path, next_blocked, todo))
        root_parts[root] = [positions[k] for k in ids(reached) if k in positions]
        magazines[root] = [k for k in ids(direct & categories[MAGAZINE_CATEGORY]) if k in positions]

    # Mirror both dedicated pickers across all visible roots, including disabled choices.
    # A magazine reached through an adapter counts only if some root also takes it directly.
    optics = {row.item_id for row in rows if is_optic(row.category_ids)}
    reserved: set[str] = set()
    for root in roots.intersection(positions):
        reserved.update(magazines[root])
        reserved.update(visible_ids[i] for i in root_parts[root] if visible_ids[i] in optics)
    # Category constraints match every member, including those absent from the example text.
    reserved_categories = frozenset(cat for row in rows if row.item_id in reserved for cat in row.category_ids)
    return BuildChoices(parts, root_parts, magazines, root_categories, frozenset(reserved), reserved_categories)
