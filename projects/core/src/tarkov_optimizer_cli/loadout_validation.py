"""Read-only Catalog projection and deterministic full-tree validation."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO
from tarkov_optimizer_cli.loadout_tree import (
    InstallationInstance,
    InstallationTree,
    ResolvedInstallationEdge,
    ScaledAttributes,
    TreeValidationError,
)


class ProjectionValidationError(ValueError):
    """Invalid or incomplete facts supplied to a Catalog projection."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _stable_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ProjectionValidationError(
            "stable_id_invalid",
            f"{field} must be a non-empty string without surrounding whitespace",
        )
    return value


def _canonical_ids(values: tuple[str, ...], field: str) -> tuple[str, ...]:
    checked = tuple(_stable_id(value, field) for value in values)
    if len(set(checked)) != len(checked):
        raise ProjectionValidationError("stable_id_duplicate", f"{field} contains duplicate IDs")
    return tuple(sorted(checked))


@dataclass(frozen=True, slots=True)
class CatalogConflictRule:
    """Typed bridge for conflict facts absent from the current public DTO."""

    item_id: str
    conflicting_category_ids: tuple[str, ...] = ()
    conflicting_slot_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "item_id", _stable_id(self.item_id, "conflict item ID"))
        object.__setattr__(
            self,
            "conflicting_category_ids",
            _canonical_ids(self.conflicting_category_ids, "conflicting category IDs"),
        )
        object.__setattr__(
            self,
            "conflicting_slot_ids",
            _canonical_ids(self.conflicting_slot_ids, "conflicting slot IDs"),
        )


@dataclass(frozen=True, slots=True)
class CatalogConflictExtension:
    """Explicitly sourced completeness declaration for supplemental conflicts."""

    source_id: str
    rules: tuple[CatalogConflictRule, ...] = ()
    category_conflicts_complete: bool = False
    slot_conflicts_complete: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_id", _stable_id(self.source_id, "conflict source ID"))
        if not isinstance(self.category_conflicts_complete, bool) or not isinstance(self.slot_conflicts_complete, bool):
            raise ProjectionValidationError(
                "conflict_completeness_invalid",
                "conflict completeness flags must be booleans",
            )
        if not isinstance(self.rules, tuple) or not all(isinstance(rule, CatalogConflictRule) for rule in self.rules):
            raise ProjectionValidationError(
                "conflict_rules_invalid",
                "conflict rules must be a tuple of CatalogConflictRule values",
            )


@dataclass(frozen=True, slots=True)
class ProjectedSlot:
    slot_id: str
    required: bool
    allowed_item_ids: tuple[str, ...]
    excluded_item_ids: tuple[str, ...]


SIGHT_CATEGORY = "5448fe7a4bdc2d6f028b456b"
IRON_SIGHT_CATEGORY = "55818ac54bdc2d5b648b456e"
OPTIC_CATEGORY = "loadout:optic"


def is_optic(categories: Collection[str]) -> bool:
    return SIGHT_CATEGORY in categories and IRON_SIGHT_CATEGORY not in categories


def is_loadout_root(item_types: Collection[str], *, has_slots: bool) -> bool:
    """Check catalog eligibility before applying request-specific filters."""
    return has_slots and ("gun" in item_types or "weapon" in item_types)


@dataclass(frozen=True, slots=True)
class ProjectedCatalogItem:
    item_id: str
    category_ids: tuple[str, ...]
    slots: tuple[ProjectedSlot, ...]
    conflicting_item_ids: tuple[str, ...]
    conflicting_category_ids: tuple[str, ...]
    conflicting_slot_ids: tuple[str, ...]
    attributes: ScaledAttributes
    item_types: tuple[str, ...] = ()

    @property
    def is_weapon_root(self) -> bool:
        return is_loadout_root(self.item_types, has_slots=bool(self.slots))

    @property
    def filter_category_ids(self) -> tuple[str, ...]:
        """Keep derived filters separate from catalog facts, conflicts and model identities."""
        return (*self.category_ids, OPTIC_CATEGORY) if is_optic(self.category_ids) else self.category_ids


@dataclass(frozen=True, slots=True)
class LoadoutFilterScope:
    item_ids: frozenset[str]
    category_ids: frozenset[str]
    filter_item_ids: frozenset[str]


def loadout_filter_scope(items: Iterable[CatalogItemDTO | ProjectedCatalogItem]) -> LoadoutFilterScope:
    """Global structural domain before any particular request, mode or price policy."""
    catalog = {item.item_id: item for item in items}
    pending = [k for k, item in catalog.items() if is_loadout_root(item.item_types, has_slots=bool(item.slots))]
    roots = frozenset(pending)
    reached: set[str] = set()
    categories: set[str] = set()
    while pending:
        key = pending.pop()
        if key in reached:
            continue
        reached.add(key)
        parent = catalog[key]
        categories.update(parent.category_ids)
        for slot in parent.slots:
            if slot.slot_id in parent.conflicting_slot_ids:
                continue
            excluded = set(slot.excluded_item_ids)
            for child_id in slot.allowed_item_ids:
                if child_id in reached or child_id in excluded or child_id not in catalog:
                    continue
                child = catalog[child_id]
                if (
                    child_id in parent.conflicting_item_ids
                    or key in child.conflicting_item_ids
                    or slot.slot_id in child.conflicting_slot_ids
                    or set(child.category_ids).intersection(parent.conflicting_category_ids)
                    or set(parent.category_ids).intersection(child.conflicting_category_ids)
                ):
                    continue
                pending.append(child_id)
    if SIGHT_CATEGORY in categories:
        categories.add(OPTIC_CATEGORY)
    return LoadoutFilterScope(frozenset(reached), frozenset(categories), frozenset(reached - roots))


@dataclass(frozen=True, slots=True, order=True)
class ProjectionCapability:
    capability: str
    complete: bool
    source_id: str


@dataclass(frozen=True, slots=True)
class LoadoutCatalogProjection:
    """Frozen read model containing only facts needed by tree validation."""

    revision_id: str
    items: tuple[ProjectedCatalogItem, ...]
    disabled_item_ids: tuple[str, ...]
    capabilities: tuple[ProjectionCapability, ...]

    @classmethod
    def from_catalog_items(
        cls,
        revision_id: str,
        items: tuple[CatalogItemDTO, ...],
        *,
        disabled_item_ids: tuple[str, ...],
        conflict_extension: CatalogConflictExtension | None = None,
        attribute_scale: int = 1000,
        loadout_attributes_complete: bool = False,
        attribute_source_id: str = "missing",
    ) -> LoadoutCatalogProjection:
        revision_id = _stable_id(revision_id, "Catalog revision ID")
        if isinstance(attribute_scale, bool) or not isinstance(attribute_scale, int) or attribute_scale <= 0:
            raise ProjectionValidationError("attribute_scale_invalid", "attribute scale must be a positive integer")
        if not isinstance(loadout_attributes_complete, bool):
            raise ProjectionValidationError(
                "attribute_completeness_invalid",
                "loadout attribute completeness must be boolean",
            )
        attribute_source_id = _stable_id(attribute_source_id, "attribute source ID")
        if not isinstance(items, tuple) or not all(isinstance(item, CatalogItemDTO) for item in items):
            raise ProjectionValidationError(
                "catalog_items_invalid",
                "Catalog items must be a tuple of CatalogItemDTO values",
            )

        item_map: dict[str, CatalogItemDTO] = {}
        for item in items:
            item_id = _stable_id(item.item_id, "Catalog item ID")
            if item_id in item_map:
                raise ProjectionValidationError(
                    "catalog_item_duplicate",
                    f"Catalog item {item_id!r} appears more than once",
                )
            item_map[item_id] = item

        disabled = _canonical_ids(disabled_item_ids, "disabled item IDs")
        for item_id in disabled:
            if item_id not in item_map:
                raise ProjectionValidationError(
                    "disabled_item_orphan",
                    f"disabled item {item_id!r} is absent from the Catalog revision",
                )

        extension_rules: dict[str, CatalogConflictRule] = {}
        if conflict_extension is not None:
            for rule in conflict_extension.rules:
                if rule.item_id not in item_map:
                    raise ProjectionValidationError(
                        "conflict_rule_item_orphan",
                        f"conflict rule item {rule.item_id!r} is absent from the Catalog revision",
                    )
                if rule.item_id in extension_rules:
                    raise ProjectionValidationError(
                        "conflict_rule_duplicate",
                        f"conflict rule item {rule.item_id!r} appears more than once",
                    )
                extension_rules[rule.item_id] = rule

        projected: list[ProjectedCatalogItem] = []
        for item_id, item in sorted(item_map.items()):
            category_ids = _canonical_ids(item.category_ids, f"categories for {item_id}")
            conflict_ids = _canonical_ids(item.conflicting_item_ids, f"item conflicts for {item_id}")
            for target_id in conflict_ids:
                if target_id not in item_map:
                    raise ProjectionValidationError(
                        "catalog_reference_orphan",
                        f"item conflict target {target_id!r} is absent from the Catalog revision",
                    )

            slots: list[ProjectedSlot] = []
            seen_slots: set[str] = set()
            for raw_slot in item.slots:
                slot_id = _stable_id(raw_slot.slot_id, f"slot ID on {item_id}")
                if slot_id in seen_slots:
                    raise ProjectionValidationError(
                        "slot_duplicate",
                        f"item {item_id!r} declares slot {slot_id!r} more than once",
                    )
                seen_slots.add(slot_id)
                if not isinstance(raw_slot.required, bool):
                    raise ProjectionValidationError(
                        "slot_required_invalid",
                        f"required flag for {item_id!r}/{slot_id!r} must be boolean",
                    )
                allowed = _canonical_ids(
                    raw_slot.allowed_item_ids,
                    f"allowed items for {item_id}/{slot_id}",
                )
                excluded = _canonical_ids(
                    raw_slot.excluded_item_ids,
                    f"excluded items for {item_id}/{slot_id}",
                )
                for target_id in (*allowed, *excluded):
                    if target_id not in item_map:
                        raise ProjectionValidationError(
                            "catalog_reference_orphan",
                            f"slot target {target_id!r} is absent from the Catalog revision",
                        )
                slots.append(ProjectedSlot(slot_id, raw_slot.required, allowed, excluded))

            extra = extension_rules.get(item_id, CatalogConflictRule(item_id))
            try:
                attributes = ScaledAttributes(attribute_scale, item.scaled_attributes)
            except TreeValidationError as error:
                raise ProjectionValidationError(error.code, str(error)) from error
            projected.append(
                ProjectedCatalogItem(
                    item_id,
                    category_ids,
                    tuple(sorted(slots, key=lambda slot: slot.slot_id)),
                    conflict_ids,
                    extra.conflicting_category_ids,
                    extra.conflicting_slot_ids,
                    attributes,
                    item.item_types,
                )
            )

        extra_source = conflict_extension.source_id if conflict_extension is not None else "missing"
        capabilities = (
            ProjectionCapability(
                "category_conflicts",
                conflict_extension is not None and conflict_extension.category_conflicts_complete,
                extra_source,
            ),
            ProjectionCapability("item_conflicts", True, "CatalogItemDTO.conflicting_item_ids"),
            ProjectionCapability("loadout_attributes", loadout_attributes_complete, attribute_source_id),
            ProjectionCapability(
                "slot_conflicts",
                conflict_extension is not None and conflict_extension.slot_conflicts_complete,
                extra_source,
            ),
            ProjectionCapability("slot_filters", True, "CatalogItemDTO.slots"),
        )
        return cls(revision_id, tuple(projected), disabled, capabilities)


@dataclass(frozen=True, slots=True, order=True)
class ValidationDiagnostic:
    """Stable, path-localized validation evidence."""

    code: str
    paths: tuple[str, ...] = ()
    item_ids: tuple[str, ...] = ()
    slot_ids: tuple[str, ...] = ()
    related_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LoadoutValidationResult:
    valid: bool
    diagnostics: tuple[ValidationDiagnostic, ...]
    catalog_revision_id: str
    capabilities: tuple[ProjectionCapability, ...]


def _diagnostic(
    code: str,
    *,
    paths: tuple[str, ...] = (),
    item_ids: tuple[str, ...] = (),
    slot_ids: tuple[str, ...] = (),
    related_ids: tuple[str, ...] = (),
) -> ValidationDiagnostic:
    return ValidationDiagnostic(
        code,
        tuple(sorted(set(paths))),
        tuple(sorted(set(item_ids))),
        tuple(sorted(set(slot_ids))),
        tuple(sorted(set(related_ids))),
    )


def _validate_structure(tree: InstallationTree, diagnostics: set[ValidationDiagnostic]) -> None:
    paths: dict[str, InstallationInstance] = {}
    instance_ids: set[str] = set()
    roots = []
    item_paths: dict[str, list[str]] = {}
    for instance in tree.instances:
        if instance.path in paths:
            diagnostics.add(_diagnostic("tree_path_duplicate", paths=(instance.path,)))
        paths[instance.path] = instance
        if instance.instance_id in instance_ids:
            diagnostics.add(_diagnostic("tree_instance_id_duplicate", paths=(instance.path,)))
        instance_ids.add(instance.instance_id)
        if instance.parent_path is None:
            roots.append(instance)
        item_paths.setdefault(instance.item_id, []).append(instance.path)

    if len(roots) != 1:
        diagnostics.add(_diagnostic("tree_root_count_invalid", paths=tuple(row.path for row in roots)))
    elif roots[0].item_id != tree.root_item_id:
        diagnostics.add(
            _diagnostic(
                "tree_root_item_mismatch",
                paths=(roots[0].path,),
                item_ids=(tree.root_item_id, roots[0].item_id),
            )
        )
    for item_id, repeated_paths in item_paths.items():
        if len(repeated_paths) > 1:
            diagnostics.add(
                _diagnostic(
                    "duplicate_final_item",
                    paths=tuple(repeated_paths),
                    item_ids=(item_id,),
                )
            )

    incoming: dict[str, int] = {}
    edge_keys: set[tuple[str, str, str]] = set()
    parent_of: dict[str, str] = {}
    for edge in tree.edges:
        key = (edge.parent_path, edge.slot_id, edge.child_path)
        if key in edge_keys:
            diagnostics.add(
                _diagnostic(
                    "tree_edge_duplicate",
                    paths=(edge.parent_path, edge.child_path),
                    slot_ids=(edge.slot_id,),
                )
            )
        edge_keys.add(key)
        parent = paths.get(edge.parent_path)
        child = paths.get(edge.child_path)
        if parent is None:
            diagnostics.add(_diagnostic("tree_edge_parent_missing", paths=(edge.parent_path,)))
        if child is None:
            diagnostics.add(_diagnostic("tree_edge_child_missing", paths=(edge.child_path,)))
        if parent is None or child is None:
            continue
        if parent.instance_id != edge.parent_instance_id or child.instance_id != edge.child_instance_id:
            diagnostics.add(
                _diagnostic(
                    "tree_edge_instance_mismatch",
                    paths=(edge.parent_path, edge.child_path),
                )
            )
        if (
            child.parent_path != edge.parent_path
            or child.slot_id != edge.slot_id
            or child.item_id != edge.child_item_id
            or child.occurrence != edge.occurrence
        ):
            diagnostics.add(
                _diagnostic(
                    "tree_edge_child_metadata_mismatch",
                    paths=(edge.parent_path, edge.child_path),
                    slot_ids=(edge.slot_id,),
                )
            )
        incoming[edge.child_path] = incoming.get(edge.child_path, 0) + 1
        parent_of[edge.child_path] = edge.parent_path

    root_paths = {row.path for row in roots}
    for instance in tree.instances:
        count = incoming.get(instance.path, 0)
        if instance.path not in root_paths and count != 1:
            diagnostics.add(_diagnostic("tree_orphan_instance", paths=(instance.path,)))
        if count > 1:
            diagnostics.add(_diagnostic("tree_multiple_parents", paths=(instance.path,)))

    for start in sorted(parent_of):
        active: set[str] = set()
        current = start
        while current in parent_of:
            if current in active:
                diagnostics.add(_diagnostic("tree_cycle", paths=tuple(active)))
                break
            active.add(current)
            current = parent_of[current]


def validate_loadout_tree(
    tree: InstallationTree,
    projection: LoadoutCatalogProjection,
) -> LoadoutValidationResult:
    """Validate a complete fixed tree against one immutable Catalog projection."""

    diagnostics: set[ValidationDiagnostic] = set()
    _validate_structure(tree, diagnostics)

    missing_capabilities = tuple(
        capability.capability for capability in projection.capabilities if not capability.complete
    )
    if missing_capabilities:
        diagnostics.add(_diagnostic("catalog_capability_missing", related_ids=missing_capabilities))

    item_map = {item.item_id: item for item in projection.items}
    root_item = item_map.get(tree.root_item_id)
    if root_item is not None and not root_item.is_weapon_root:
        diagnostics.add(_diagnostic("root_not_weapon", item_ids=(tree.root_item_id,)))
    instance_by_path = {instance.path: instance for instance in tree.instances}
    disabled = set(projection.disabled_item_ids)
    for instance in tree.instances:
        if instance.item_id not in item_map:
            diagnostics.add(
                _diagnostic(
                    "catalog_item_missing",
                    paths=(instance.path,),
                    item_ids=(instance.item_id,),
                )
            )
        if instance.item_id in disabled:
            diagnostics.add(
                _diagnostic(
                    "item_disabled",
                    paths=(instance.path,),
                    item_ids=(instance.item_id,),
                )
            )

    edges_by_parent: dict[str, list[ResolvedInstallationEdge]] = {}
    for edge in tree.edges:
        edges_by_parent.setdefault(edge.parent_path, []).append(edge)
        parent = instance_by_path.get(edge.parent_path)
        child = instance_by_path.get(edge.child_path)
        if parent is None or child is None:
            continue
        parent_item = item_map.get(parent.item_id)
        if parent_item is None:
            continue
        slot = next((row for row in parent_item.slots if row.slot_id == edge.slot_id), None)
        if slot is None:
            diagnostics.add(
                _diagnostic(
                    "parent_slot_missing",
                    paths=(edge.parent_path, edge.child_path),
                    item_ids=(parent.item_id, child.item_id),
                    slot_ids=(edge.slot_id,),
                )
            )
            continue
        if child.item_id in slot.excluded_item_ids:
            diagnostics.add(
                _diagnostic(
                    "parent_slot_excluded",
                    paths=(edge.parent_path, edge.child_path),
                    item_ids=(child.item_id,),
                    slot_ids=(edge.slot_id,),
                )
            )
        elif child.item_id not in slot.allowed_item_ids:
            diagnostics.add(
                _diagnostic(
                    "parent_slot_not_allowed",
                    paths=(edge.parent_path, edge.child_path),
                    item_ids=(child.item_id,),
                    slot_ids=(edge.slot_id,),
                )
            )

    for instance in tree.instances:
        item = item_map.get(instance.item_id)
        if item is None:
            continue
        occupied = [edge.slot_id for edge in edges_by_parent.get(instance.path, ())]
        for slot_id in sorted(set(occupied)):
            if occupied.count(slot_id) > 1:
                diagnostics.add(
                    _diagnostic(
                        "slot_occupied_multiple",
                        paths=(instance.path,),
                        item_ids=(instance.item_id,),
                        slot_ids=(slot_id,),
                    )
                )
        for slot in item.slots:
            if slot.required and slot.slot_id not in occupied:
                diagnostics.add(
                    _diagnostic(
                        "required_child_missing",
                        paths=(instance.path,),
                        item_ids=(instance.item_id,),
                        slot_ids=(slot.slot_id,),
                    )
                )

    installed = [(instance, item_map[instance.item_id]) for instance in tree.instances if instance.item_id in item_map]
    for left_index, (left_instance, left_item) in enumerate(installed):
        for right_instance, right_item in installed[left_index + 1 :]:
            paths = (left_instance.path, right_instance.path)
            item_ids = (left_item.item_id, right_item.item_id)
            if (
                right_item.item_id in left_item.conflicting_item_ids
                or left_item.item_id in right_item.conflicting_item_ids
            ):
                diagnostics.add(_diagnostic("item_conflict", paths=paths, item_ids=item_ids))
            if set(right_item.category_ids).intersection(left_item.conflicting_category_ids) or set(
                left_item.category_ids
            ).intersection(right_item.conflicting_category_ids):
                diagnostics.add(_diagnostic("category_conflict", paths=paths, item_ids=item_ids))

    for instance, item in installed:
        for conflicting_slot in item.conflicting_slot_ids:
            for edge in tree.edges:
                if edge.slot_id == conflicting_slot:
                    diagnostics.add(
                        _diagnostic(
                            "slot_conflict",
                            paths=(instance.path, edge.child_path),
                            item_ids=(instance.item_id, edge.child_item_id),
                            slot_ids=(conflicting_slot,),
                        )
                    )

    ordered = tuple(sorted(diagnostics))
    return LoadoutValidationResult(
        not ordered,
        ordered,
        projection.revision_id,
        projection.capabilities,
    )


__all__ = [
    "IRON_SIGHT_CATEGORY",
    "OPTIC_CATEGORY",
    "SIGHT_CATEGORY",
    "CatalogConflictExtension",
    "CatalogConflictRule",
    "LoadoutCatalogProjection",
    "LoadoutFilterScope",
    "LoadoutValidationResult",
    "ProjectedCatalogItem",
    "ProjectedSlot",
    "ProjectionCapability",
    "ProjectionValidationError",
    "ValidationDiagnostic",
    "is_loadout_root",
    "is_optic",
    "loadout_filter_scope",
    "validate_loadout_tree",
]
