"""Pure structural simulation for deterministic loadout substitutions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from tarkov_optimizer_cli.loadout_tree import (
    InstallationEdge,
    InstallationInstance,
    InstallationTree,
    ResolvedInstallationEdge,
    ScaledAttributes,
    TreeValidationError,
    build_installation_tree,
)
from tarkov_optimizer_cli.loadout_validation import (
    LoadoutCatalogProjection,
    ValidationDiagnostic,
    validate_loadout_tree,
)

_ATTRIBUTE_STATUS = "source_aggregate_not_recomputed"


class SubstituteRequestError(ValueError):
    """Invalid substitute request with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class SubstituteCandidateResult:
    candidate_item_id: str
    structural_compatible: bool
    selectable: bool
    requires_attribute_revalidation: bool
    attribute_status: str
    simulated_tree: InstallationTree | None
    replacement_path: str | None
    path_changes: tuple[tuple[str, str], ...]
    diagnostics: tuple[ValidationDiagnostic, ...]


@dataclass(frozen=True, slots=True)
class SubstituteEvaluation:
    source_solution_id: str
    catalog_revision_id: str
    target_instance_id: str
    target_path: str
    target_item_id: str
    parent_path: str
    slot_id: str
    candidates: tuple[SubstituteCandidateResult, ...]


def _request_id(value: object) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise SubstituteRequestError(
            "candidate_item_id_invalid",
            "candidate item IDs must be non-empty strings without surrounding whitespace",
        )
    return value


def _target_instance(tree: InstallationTree, target_path: str) -> InstallationInstance:
    matches = tuple(instance for instance in tree.instances if instance.path == target_path)
    if len(matches) != 1:
        raise SubstituteRequestError(
            "target_path_missing",
            f"target path {target_path!r} does not identify exactly one installation instance",
        )
    target = matches[0]
    if target.parent_path is None or target.slot_id is None:
        raise SubstituteRequestError(
            "target_root_not_replaceable",
            "the root installation cannot be replaced as a child-slot substitute",
        )
    return target


def _candidate_ids(
    tree: InstallationTree,
    projection: LoadoutCatalogProjection,
    target: InstallationInstance,
    requested: tuple[str, ...] | None,
) -> tuple[str, ...]:
    if requested is not None:
        if not isinstance(requested, tuple) or not requested:
            raise SubstituteRequestError(
                "candidate_items_empty",
                "candidate_item_ids must be a non-empty tuple when supplied",
            )
        checked = tuple(_request_id(item_id) for item_id in requested)
        if len(set(checked)) != len(checked):
            raise SubstituteRequestError(
                "candidate_item_duplicate",
                "candidate_item_ids contains a duplicate",
            )
        return tuple(sorted(checked))

    item_map = {item.item_id: item for item in projection.items}
    target_item = item_map.get(target.item_id)
    if target_item is None:
        raise SubstituteRequestError(
            "target_catalog_item_missing",
            f"target item {target.item_id!r} is absent from the Catalog projection",
        )
    installed_elsewhere = {
        instance.item_id for instance in tree.instances if instance.instance_id != target.instance_id
    }
    target_categories = set(target_item.category_ids)
    if target_categories:
        candidates = {
            item.item_id
            for item in projection.items
            if item.item_id != target.item_id
            and item.item_id not in installed_elsewhere
            and target_categories.intersection(item.category_ids)
        }
    else:
        parent = next(
            (instance for instance in tree.instances if instance.path == target.parent_path),
            None,
        )
        parent_item = item_map.get(parent.item_id) if parent is not None else None
        parent_slot = (
            next((slot for slot in parent_item.slots if slot.slot_id == target.slot_id), None)
            if parent_item is not None
            else None
        )
        candidates = set(parent_slot.allowed_item_ids if parent_slot is not None else ())
        candidates.difference_update(installed_elsewhere)
        candidates.discard(target.item_id)
    if not candidates:
        raise SubstituteRequestError(
            "candidate_items_empty",
            "the Catalog projection contains no substitute candidates for the target",
        )
    return tuple(sorted(candidates))


def _source_root(tree: InstallationTree) -> InstallationInstance:
    roots = tuple(instance for instance in tree.instances if instance.parent_path is None)
    if len(roots) != 1:
        raise SubstituteRequestError(
            "source_tree_root_invalid",
            "source tree must contain exactly one root instance",
        )
    return roots[0]


def _rebuild(
    tree: InstallationTree,
    target: InstallationInstance,
    candidate_item_id: str,
) -> InstallationTree:
    root = _source_root(tree)
    zero = ScaledAttributes(tree.attributes.scale, ())
    edges = tuple(
        InstallationEdge(
            edge.parent_path,
            edge.child_path,
            edge.slot_id,
            candidate_item_id if edge.child_path == target.path else edge.child_item_id,
            edge.occurrence,
            zero,
        )
        for edge in tree.edges
    )
    return build_installation_tree(
        tree.root_item_id,
        edges,
        root_ref=root.path,
        root_attributes=tree.attributes,
    )


def _edges_by_parent(
    edges: tuple[ResolvedInstallationEdge, ...],
) -> dict[str, tuple[ResolvedInstallationEdge, ...]]:
    grouped: dict[str, list[ResolvedInstallationEdge]] = {}
    for edge in edges:
        grouped.setdefault(edge.parent_path, []).append(edge)
    return {
        path: tuple(sorted(rows, key=lambda edge: (edge.slot_id, edge.occurrence, edge.child_item_id)))
        for path, rows in grouped.items()
    }


def _path_correspondence(
    source: InstallationTree,
    rebuilt: InstallationTree,
    target: InstallationInstance,
    candidate_item_id: str,
) -> dict[str, str]:
    source_root = _source_root(source)
    rebuilt_root = _source_root(rebuilt)
    mapping = {source_root.path: rebuilt_root.path}
    source_children = _edges_by_parent(source.edges)
    rebuilt_children = _edges_by_parent(rebuilt.edges)
    pending = [source_root.path]
    while pending:
        old_parent = pending.pop()
        new_parent = mapping[old_parent]
        available = list(rebuilt_children.get(new_parent, ()))
        for old_edge in source_children.get(old_parent, ()):
            expected_item = candidate_item_id if old_edge.child_path == target.path else old_edge.child_item_id
            match = next(
                (
                    edge
                    for edge in available
                    if edge.slot_id == old_edge.slot_id
                    and edge.occurrence == old_edge.occurrence
                    and edge.child_item_id == expected_item
                ),
                None,
            )
            if match is None:
                raise SubstituteRequestError(
                    "tree_rebuild_mapping_failed",
                    "rebuilt tree could not be mapped back to the source topology",
                )
            available.remove(match)
            mapping[old_edge.child_path] = match.child_path
            pending.append(old_edge.child_path)
    return mapping


def _tree_error_diagnostic(
    error: TreeValidationError,
    target: InstallationInstance,
    candidate_item_id: str,
) -> ValidationDiagnostic:
    return ValidationDiagnostic(
        error.code,
        (target.path,),
        tuple(sorted((target.item_id, candidate_item_id))),
        (target.slot_id,) if target.slot_id is not None else (),
    )


def evaluate_substitutes(
    tree: InstallationTree,
    projection: LoadoutCatalogProjection,
    target_path: str,
    *,
    candidate_item_ids: tuple[str, ...] | None = None,
) -> SubstituteEvaluation:
    """Apply candidates to the full tree and reuse the canonical validator.

    The current Catalog projection has no per-item property totals.  Therefore a
    structurally compatible candidate remains non-selectable until M3-08 performs
    attribute revalidation with a complete property projection.
    """

    target = _target_instance(tree, target_path)
    candidates = _candidate_ids(tree, projection, target, candidate_item_ids)
    results: list[SubstituteCandidateResult] = []
    for candidate_item_id in candidates:
        try:
            rebuilt = _rebuild(tree, target, candidate_item_id)
        except TreeValidationError as error:
            results.append(
                SubstituteCandidateResult(
                    candidate_item_id,
                    False,
                    False,
                    True,
                    _ATTRIBUTE_STATUS,
                    None,
                    None,
                    (),
                    (_tree_error_diagnostic(error, target, candidate_item_id),),
                )
            )
            continue

        mapping = _path_correspondence(tree, rebuilt, target, candidate_item_id)
        validation = validate_loadout_tree(rebuilt, projection)
        path_changes = tuple(
            sorted((old_path, new_path) for old_path, new_path in mapping.items() if old_path != new_path)
        )
        results.append(
            SubstituteCandidateResult(
                candidate_item_id,
                validation.valid,
                False,
                True,
                _ATTRIBUTE_STATUS,
                rebuilt,
                mapping[target.path],
                path_changes,
                validation.diagnostics,
            )
        )

    return SubstituteEvaluation(
        tree.solution_id,
        projection.revision_id,
        target.instance_id,
        target.path,
        target.item_id,
        cast(str, target.parent_path),
        cast(str, target.slot_id),
        tuple(results),
    )


__all__ = [
    "SubstituteCandidateResult",
    "SubstituteEvaluation",
    "SubstituteRequestError",
    "evaluate_substitutes",
]
