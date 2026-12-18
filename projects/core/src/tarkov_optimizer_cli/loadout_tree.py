"""Deterministic installation-tree identities and scaled attribute totals.

This module deliberately models only the pure domain boundary.  References used
to connect input edges are discarded after resolution and never participate in
the durable installation or solution identities.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

MAX_SCALED_INTEGER = 9_223_372_036_854_775_807
_MIN_SCALED_INTEGER = -MAX_SCALED_INTEGER
_MAX_OCCURRENCE = 2_147_483_647
_IDENTITY_SCHEMA_VERSION = 1


class TreeValidationError(ValueError):
    """Fail-closed validation error with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _stable_id(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise TreeValidationError(
            "stable_id_invalid",
            f"{field_name} must be a non-empty string without surrounding whitespace",
        )
    return value


def _scaled_integer(value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < _MIN_SCALED_INTEGER
        or value > MAX_SCALED_INTEGER
    ):
        raise TreeValidationError(
            "scaled_integer_invalid",
            "scaled attribute values must be signed bounded integers",
        )
    return value


@dataclass(frozen=True, slots=True)
class ScaledAttributes:
    """Canonical integer-scaled attributes (for example, scale 1000)."""

    scale: int
    values: tuple[tuple[str, int], ...]

    def __post_init__(self) -> None:
        if isinstance(self.scale, bool) or not isinstance(self.scale, int) or self.scale <= 0:
            raise TreeValidationError("attribute_scale_invalid", "attribute scale must be positive")
        seen: set[str] = set()
        canonical: list[tuple[str, int]] = []
        for name, value in self.values:
            stable_name = _stable_id(name, "attribute name")
            if stable_name in seen:
                raise TreeValidationError(
                    "duplicate_attribute",
                    f"attribute {stable_name!r} appears more than once",
                )
            seen.add(stable_name)
            canonical.append((stable_name, _scaled_integer(value)))
        object.__setattr__(self, "values", tuple(sorted(canonical)))


@dataclass(frozen=True, slots=True)
class InstallationEdge:
    """An unresolved parent-to-child installation edge supplied by a caller."""

    parent_ref: str
    child_ref: str
    slot_id: str
    child_item_id: str
    occurrence: int = 0
    attributes: ScaledAttributes = ScaledAttributes(1000, ())

    def __post_init__(self) -> None:
        for field_name in ("parent_ref", "child_ref", "slot_id", "child_item_id"):
            _stable_id(getattr(self, field_name), field_name)
        if (
            isinstance(self.occurrence, bool)
            or not isinstance(self.occurrence, int)
            or not 0 <= self.occurrence <= _MAX_OCCURRENCE
        ):
            raise TreeValidationError(
                "occurrence_invalid",
                f"occurrence must be an integer from 0 through {_MAX_OCCURRENCE}",
            )
        if not isinstance(self.attributes, ScaledAttributes):
            raise TreeValidationError(
                "attributes_invalid",
                "edge attributes must be ScaledAttributes",
            )


@dataclass(frozen=True, slots=True)
class InstallationInstance:
    """A resolved installed item with a path-derived stable identity."""

    instance_id: str
    item_id: str
    path: str
    parent_path: str | None
    slot_id: str | None
    occurrence: int


@dataclass(frozen=True, slots=True)
class ResolvedInstallationEdge:
    """A durable structural edge containing no caller-local reference labels."""

    parent_instance_id: str
    child_instance_id: str
    parent_path: str
    child_path: str
    slot_id: str
    child_item_id: str
    occurrence: int


@dataclass(frozen=True, slots=True)
class InstallationTree:
    """A validated, canonical installation tree and its aggregate properties."""

    root_item_id: str
    instances: tuple[InstallationInstance, ...]
    edges: tuple[ResolvedInstallationEdge, ...]
    attributes: ScaledAttributes
    solution_id: str


def _digest(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _escape_path_part(value: str) -> str:
    """Escape separators while preserving readable ordinary stable IDs."""

    return value.replace("%", "%25").replace("/", "%2F").replace(":", "%3A").replace("@", "%40")


def _add_checked(left: int, right: int) -> int:
    result = left + right
    if result < _MIN_SCALED_INTEGER or result > MAX_SCALED_INTEGER:
        raise TreeValidationError(
            "attribute_sum_overflow",
            "scaled attribute aggregation exceeded the supported integer boundary",
        )
    return result


def aggregate_scaled_attributes(
    attribute_sets: tuple[ScaledAttributes, ...],
) -> ScaledAttributes:
    """Sum canonical attributes with exact scale matching and overflow checks."""

    if not attribute_sets:
        raise TreeValidationError(
            "attributes_missing",
            "at least one scaled attribute set is required",
        )
    scale = attribute_sets[0].scale
    totals: dict[str, int] = {}
    for attributes in attribute_sets:
        if attributes.scale != scale:
            raise TreeValidationError(
                "attribute_scale_mismatch",
                "all installed item attributes must use the same integer scale",
            )
        for name, value in attributes.values:
            totals[name] = _add_checked(totals.get(name, 0), value)
    return ScaledAttributes(scale, tuple(totals.items()))


def _assert_acyclic(edge_by_child: dict[str, InstallationEdge]) -> None:
    complete: set[str] = set()
    for start in sorted(edge_by_child):
        current = start
        active: set[str] = set()
        while current in edge_by_child and current not in complete:
            if current in active:
                raise TreeValidationError(
                    "installation_cycle",
                    "installation references contain a cycle",
                )
            active.add(current)
            current = edge_by_child[current].parent_ref
        complete.update(active)


def build_installation_tree(
    root_item_id: str,
    edges: tuple[InstallationEdge, ...],
    *,
    root_ref: str,
    root_attributes: ScaledAttributes,
) -> InstallationTree:
    """Validate and canonicalize one complete installation tree."""

    root_item_id = _stable_id(root_item_id, "root_item_id")
    root_ref = _stable_id(root_ref, "root_ref")
    if not isinstance(edges, tuple) or not all(isinstance(edge, InstallationEdge) for edge in edges):
        raise TreeValidationError("edges_invalid", "edges must be a tuple of InstallationEdge values")
    if not isinstance(root_attributes, ScaledAttributes):
        raise TreeValidationError(
            "attributes_invalid",
            "root attributes must be ScaledAttributes",
        )

    seen_edges: set[InstallationEdge] = set()
    edge_by_child: dict[str, InstallationEdge] = {}
    for edge in edges:
        if edge in seen_edges:
            raise TreeValidationError("duplicate_edge", "the same installation edge appears twice")
        seen_edges.add(edge)
        if edge.child_ref in edge_by_child:
            raise TreeValidationError(
                "duplicate_child_ref",
                f"child reference {edge.child_ref!r} has multiple parent edges",
            )
        edge_by_child[edge.child_ref] = edge

    _assert_acyclic(edge_by_child)

    known_parents = set(edge_by_child)
    for edge in edges:
        if edge.parent_ref != root_ref and edge.parent_ref not in known_parents:
            raise TreeValidationError(
                "orphan_parent_path",
                f"parent reference {edge.parent_ref!r} cannot be resolved",
            )

    children_by_parent: dict[str, list[InstallationEdge]] = {}
    for edge in edges:
        children_by_parent.setdefault(edge.parent_ref, []).append(edge)

    root_path = _escape_path_part(root_item_id)
    root_instance_id = _digest(
        {
            "kind": "root-installation-instance",
            "rootItemId": root_item_id,
            "schemaVersion": _IDENTITY_SCHEMA_VERSION,
        }
    )
    instances: list[InstallationInstance] = [
        InstallationInstance(root_instance_id, root_item_id, root_path, None, None, 0)
    ]
    resolved_edges: list[ResolvedInstallationEdge] = []
    attributes: list[ScaledAttributes] = [root_attributes]
    path_by_ref = {root_ref: root_path}
    instance_id_by_ref = {root_ref: root_instance_id}
    item_ids = {root_item_id}
    pending = [root_ref]

    while pending:
        parent_ref = pending.pop()
        parent_path = path_by_ref[parent_ref]
        parent_instance_id = instance_id_by_ref[parent_ref]
        children = sorted(
            children_by_parent.get(parent_ref, ()),
            key=lambda edge: (edge.slot_id, edge.child_item_id, edge.occurrence, edge.child_ref),
        )
        for edge in children:
            child_path = (
                f"{parent_path}/{_escape_path_part(edge.slot_id)}:"
                f"{_escape_path_part(edge.child_item_id)}@{edge.occurrence}"
            )
            if child_path in path_by_ref.values():
                raise TreeValidationError(
                    "duplicate_instance_path",
                    f"multiple installations resolve to path {child_path!r}",
                )
            if edge.child_item_id in item_ids:
                raise TreeValidationError(
                    "duplicate_final_item",
                    f"final tree contains item {edge.child_item_id!r} more than once",
                )
            item_ids.add(edge.child_item_id)
            child_instance_id = _digest(
                {
                    "childItemId": edge.child_item_id,
                    "occurrence": edge.occurrence,
                    "parentPath": parent_path,
                    "rootItemId": root_item_id,
                    "schemaVersion": _IDENTITY_SCHEMA_VERSION,
                    "slotId": edge.slot_id,
                }
            )
            path_by_ref[edge.child_ref] = child_path
            instance_id_by_ref[edge.child_ref] = child_instance_id
            instances.append(
                InstallationInstance(
                    child_instance_id,
                    edge.child_item_id,
                    child_path,
                    parent_path,
                    edge.slot_id,
                    edge.occurrence,
                )
            )
            resolved_edges.append(
                ResolvedInstallationEdge(
                    parent_instance_id,
                    child_instance_id,
                    parent_path,
                    child_path,
                    edge.slot_id,
                    edge.child_item_id,
                    edge.occurrence,
                )
            )
            attributes.append(edge.attributes)
            pending.append(edge.child_ref)

    canonical_instances = tuple(sorted(instances, key=lambda instance: instance.path))
    canonical_edges = tuple(sorted(resolved_edges, key=lambda edge: edge.child_path))
    solution_id = _digest(
        {
            "edges": [
                {
                    "childItemId": edge.child_item_id,
                    "childPath": edge.child_path,
                    "occurrence": edge.occurrence,
                    "parentPath": edge.parent_path,
                    "slotId": edge.slot_id,
                }
                for edge in canonical_edges
            ],
            "rootItemId": root_item_id,
            "schemaVersion": _IDENTITY_SCHEMA_VERSION,
        }
    )
    return InstallationTree(
        root_item_id,
        canonical_instances,
        canonical_edges,
        aggregate_scaled_attributes(tuple(attributes)),
        solution_id,
    )


__all__ = [
    "MAX_SCALED_INTEGER",
    "InstallationEdge",
    "InstallationInstance",
    "InstallationTree",
    "ResolvedInstallationEdge",
    "ScaledAttributes",
    "TreeValidationError",
    "aggregate_scaled_attributes",
    "build_installation_tree",
]
