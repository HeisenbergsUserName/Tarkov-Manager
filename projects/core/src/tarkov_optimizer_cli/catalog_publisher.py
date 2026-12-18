"""Catalog DTO normalization, validation, staging, and atomic publication."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from tarkov_optimizer_cli.database import DatabaseManager, utc_now
from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.head_taxonomy_contract import (
    HEAD_TAXONOMY_ROLE_SET,
    head_taxonomy_content_sha256,
)

MAX_SIGNED_32: Final = 2_147_483_647
MAX_SCALED_INTEGER: Final = 9_223_372_036_854_775_807


@dataclass(frozen=True, slots=True)
class CatalogTextDTO:
    locale: str
    name: str
    short_name: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogSlotDTO:
    slot_id: str
    required: bool
    allowed_item_ids: tuple[str, ...] = ()
    excluded_item_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CatalogItemDTO:
    item_id: str
    width: int
    height: int
    stack_max_size: int
    texts: tuple[CatalogTextDTO, ...]
    aliases: tuple[str, ...] = ()
    category_ids: tuple[str, ...] = ()
    slots: tuple[CatalogSlotDTO, ...] = ()
    contains_item_ids: tuple[str, ...] = ()
    conflicting_item_ids: tuple[str, ...] = ()
    allowed_ammo_item_ids: tuple[str, ...] = ()
    conflicting_category_ids: tuple[str, ...] = ()
    conflicting_slot_ids: tuple[str, ...] = ()
    scaled_attributes: tuple[tuple[str, int], ...] = ()
    item_types: tuple[str, ...] = ()
    base_price_rub: int | None = None


@dataclass(frozen=True, slots=True)
class CatalogPresetContentDTO:
    item_id: str
    quantity: int


@dataclass(frozen=True, slots=True)
class CatalogPresetDTO:
    preset_id: str
    base_item_id: str
    is_default: bool
    contents: tuple[CatalogPresetContentDTO, ...]


@dataclass(frozen=True, slots=True)
class CatalogCategoryDTO:
    category_id: str
    parent_category_id: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogHeadTaxonomyRoleDTO:
    role: str
    category_id: str


@dataclass(frozen=True, slots=True)
class CatalogHeadTaxonomyDTO:
    taxonomy_version: str | None = None
    complete: bool = False
    roles: tuple[CatalogHeadTaxonomyRoleDTO, ...] = ()


@dataclass(frozen=True, slots=True)
class CatalogRevisionDTO:
    revision_id: str
    items: tuple[CatalogItemDTO, ...]
    categories: tuple[CatalogCategoryDTO, ...] = ()
    source_label: str = "catalog-refresh"
    category_conflicts_complete: bool = False
    slot_conflicts_complete: bool = False
    loadout_attributes_complete: bool = False
    attribute_scale: int = 1000
    presets_complete: bool = False
    presets: tuple[CatalogPresetDTO, ...] = ()
    head_taxonomy: CatalogHeadTaxonomyDTO = CatalogHeadTaxonomyDTO()

    @classmethod
    def from_mapping(cls, value: Mapping[str, object], *, source_label: str | None = None) -> CatalogRevisionDTO:
        """Parse the signed M2 camel-case fixture shape without guessing fields."""
        revision_id = _required_string(value, "revisionId", "catalog_revision_id_invalid")
        raw_items = _required_sequence(value, "items", "catalog_items_invalid")
        items = tuple(_item_from_mapping(_mapping(item, "catalog_item_invalid")) for item in raw_items)
        raw_categories = _optional_sequence(value, "categories")
        categories = tuple(
            _category_from_mapping(_mapping(category, "catalog_category_invalid")) for category in raw_categories
        )
        raw_presets = _optional_sequence(value, "presets")
        presets = tuple(_preset_from_mapping(_mapping(preset, "catalog_preset_invalid")) for preset in raw_presets)
        head_taxonomy = _head_taxonomy_from_mapping(value.get("headTaxonomy"))
        label_value = source_label if source_label is not None else value.get("sourceLabel", "catalog-refresh")
        if not isinstance(label_value, str) or not label_value.strip():
            raise validation_error("catalog_source_label_invalid", "Catalog source label 必须是非空字符串。")
        return cls(
            revision_id,
            items,
            categories,
            label_value,
            _optional_boolean(value, "categoryConflictsComplete"),
            _optional_boolean(value, "slotConflictsComplete"),
            _optional_boolean(value, "loadoutAttributesComplete"),
            _optional_positive_integer(value, "attributeScale", 1000),
            _optional_boolean(value, "presetsComplete"),
            presets,
            head_taxonomy,
        )


@dataclass(frozen=True, slots=True)
class StagedCatalogText:
    locale: str
    name: str
    short_name: str | None


@dataclass(frozen=True, slots=True)
class StagedCatalogAlias:
    alias: str
    normalized_alias: str


@dataclass(frozen=True, slots=True)
class StagedCatalogSlot:
    slot_id: str
    required: bool
    allowed_item_ids: tuple[str, ...]
    excluded_item_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StagedCatalogItem:
    item_id: str
    width: int
    height: int
    stack_max_size: int
    texts: tuple[StagedCatalogText, ...]
    aliases: tuple[StagedCatalogAlias, ...]
    category_ids: tuple[str, ...]
    slots: tuple[StagedCatalogSlot, ...]
    contains_item_ids: tuple[str, ...]
    conflicting_item_ids: tuple[str, ...]
    allowed_ammo_item_ids: tuple[str, ...]
    conflicting_category_ids: tuple[str, ...]
    conflicting_slot_ids: tuple[str, ...]
    scaled_attributes: tuple[tuple[str, int], ...]
    item_types: tuple[str, ...]
    content_sha256: str
    canonical_json: str
    base_price_rub: int | None = None


@dataclass(frozen=True, slots=True)
class StagedCatalogPresetContent:
    item_id: str
    quantity: int


@dataclass(frozen=True, slots=True)
class StagedCatalogPreset:
    preset_id: str
    base_item_id: str
    is_default: bool
    contents: tuple[StagedCatalogPresetContent, ...]
    content_sha256: str
    canonical_json: str


@dataclass(frozen=True, slots=True)
class StagedCatalogCategory:
    category_id: str
    parent_category_id: str | None
    canonical_json: str


@dataclass(frozen=True, slots=True)
class CatalogRelationship:
    source_item_id: str
    relation_type: str
    target_kind: str
    target_id: str
    slot_id: str = ""


@dataclass(frozen=True, slots=True, order=True)
class StagedHeadTaxonomyRole:
    role: str
    category_id: str


@dataclass(frozen=True, slots=True)
class StagedCatalog:
    revision_id: str
    source_label: str
    content_sha256: str
    numeric_content_sha256: str
    items: tuple[StagedCatalogItem, ...]
    categories: tuple[StagedCatalogCategory, ...]
    relationships: tuple[CatalogRelationship, ...]
    category_conflicts_complete: bool
    slot_conflicts_complete: bool
    loadout_attributes_complete: bool
    attribute_scale: int
    presets_complete: bool
    presets: tuple[StagedCatalogPreset, ...]
    head_taxonomy_version: str | None
    head_taxonomy_complete: bool
    head_taxonomy_roles: tuple[StagedHeadTaxonomyRole, ...]
    head_taxonomy_content_sha256: str | None


@dataclass(frozen=True, slots=True)
class CatalogPublication:
    revision_id: str
    requested_revision_id: str
    content_sha256: str
    numeric_content_sha256: str
    item_count: int
    relationship_count: int
    published: bool
    activated: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "revisionId": self.revision_id,
            "requestedRevisionId": self.requested_revision_id,
            "contentSha256": self.content_sha256,
            "numericContentSha256": self.numeric_content_sha256,
            "itemCount": self.item_count,
            "relationshipCount": self.relationship_count,
            "published": self.published,
            "activated": self.activated,
        }


@dataclass(frozen=True, slots=True)
class LegacyCatalogItem:
    """Fully inspected legacy item handed to the Catalog-owned writer."""

    item_id: str
    content_sha256: str
    source_path: str
    raw_json: str
    data: Mapping[str, Any]
    width: int | None
    height: int | None
    stack_max_size: int | None


@dataclass(frozen=True, slots=True)
class LegacyCatalogRevision:
    revision_id: str
    manifest_hash: str
    source_label: str
    content_sha256: str
    numeric_content_sha256: str | None
    m2_eligible: bool
    items: tuple[LegacyCatalogItem, ...]
    categories: tuple[tuple[str, str], ...]


class CatalogWriteRepository:
    """Catalog table ownership boundary, usable inside a caller-owned transaction."""

    @staticmethod
    def active_for_source_manifest(connection: sqlite3.Connection, manifest_hash: str) -> bool | None:
        row = connection.execute(
            "SELECT active FROM catalog_revisions WHERE source_manifest_hash = ?",
            (manifest_hash,),
        ).fetchone()
        return None if row is None else bool(row[0])

    @staticmethod
    def publish_legacy(
        connection: sqlite3.Connection,
        catalog: LegacyCatalogRevision,
        *,
        created_at: str,
    ) -> None:
        """Insert and activate one inspected legacy revision without transaction control."""
        connection.execute("UPDATE catalog_revisions SET active = 0 WHERE active = 1")
        connection.execute(
            "INSERT INTO catalog_revisions"
            "(revision_id, migration_legacy_hash, source_manifest_hash, content_sha256, "
            "numeric_content_sha256, m2_eligible, source_label, created_at, active) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (
                catalog.revision_id,
                catalog.manifest_hash,
                catalog.manifest_hash,
                catalog.content_sha256,
                catalog.numeric_content_sha256,
                int(catalog.m2_eligible),
                catalog.source_label,
                created_at,
            ),
        )
        for item in catalog.items:
            connection.execute(
                "INSERT INTO catalog_items"
                "(revision_id, item_id, content_sha256, source_path, raw_json, "
                "width, height, stack_max_size) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    catalog.revision_id,
                    item.item_id,
                    item.content_sha256,
                    item.source_path,
                    item.raw_json,
                    item.width if item.width is not None else 1,
                    item.height if item.height is not None else 1,
                    item.stack_max_size if item.stack_max_size is not None else 1,
                ),
            )
            _insert_legacy_projection(connection, catalog.revision_id, item)
        connection.executemany(
            "INSERT INTO catalog_categories(revision_id, category_id, raw_json) VALUES (?, ?, ?)",
            ((catalog.revision_id, category_id, raw_json) for category_id, raw_json in catalog.categories),
        )
        _activate(connection, catalog.revision_id)


def stage_catalog(
    value: CatalogRevisionDTO | Mapping[str, object], *, source_label: str | None = None
) -> StagedCatalog:
    """Normalize and completely validate a Catalog before any database write."""
    dto = (
        value
        if isinstance(value, CatalogRevisionDTO)
        else CatalogRevisionDTO.from_mapping(value, source_label=source_label)
    )
    normalized = normalize_catalog(dto)
    validate_catalog(normalized)
    return normalized


def validate_catalog(catalog: StagedCatalog) -> None:
    """Validate reference closure and deterministic uniqueness for a staged Catalog."""
    if not isinstance(catalog.loadout_attributes_complete, bool):
        raise validation_error(
            "catalog_boolean_invalid",
            "Catalog loadoutAttributesComplete 必须是布尔值。",
            field="loadoutAttributesComplete",
        )
    _positive_scale(catalog.attribute_scale)
    if not isinstance(catalog.presets_complete, bool):
        raise validation_error(
            "catalog_boolean_invalid",
            "Catalog presetsComplete 必须是布尔值。",
            field="presetsComplete",
        )
    if not isinstance(catalog.head_taxonomy_complete, bool):
        raise validation_error(
            "catalog_boolean_invalid",
            "Catalog headTaxonomy.complete 必须是布尔值。",
            field="headTaxonomy.complete",
        )
    for item in catalog.items:
        if _normalize_scaled_attributes(item.scaled_attributes) != item.scaled_attributes:
            raise validation_error(
                "scaled_attributes_not_canonical",
                "Catalog staged scaled attributes 必须按稳定名称规范排序。",
                itemId=item.item_id,
            )
    item_ids = {item.item_id for item in catalog.items}
    category_ids = {category.category_id for category in catalog.categories}
    slot_ids = {slot.slot_id for item in catalog.items for slot in item.slots}
    diagnostics: list[dict[str, str]] = []

    taxonomy_by_role: dict[str, list[str]] = {}
    for row in catalog.head_taxonomy_roles:
        taxonomy_by_role.setdefault(row.role, []).append(row.category_id)
        if row.category_id not in category_ids:
            diagnostics.append(_diagnostic("head_taxonomy", row.role, "category", row.category_id))
    declared_roles = frozenset(taxonomy_by_role)
    if catalog.head_taxonomy_complete and declared_roles != HEAD_TAXONOMY_ROLE_SET:
        raise validation_error(
            "head_taxonomy_roles_incomplete",
            "完整的头部 taxonomy 必须显式覆盖全部语义角色。",
            missingRoles=tuple(sorted(HEAD_TAXONOMY_ROLE_SET - declared_roles)),
            unknownRoles=tuple(sorted(declared_roles - HEAD_TAXONOMY_ROLE_SET)),
        )
    if catalog.head_taxonomy_version is None:
        if catalog.head_taxonomy_roles or catalog.head_taxonomy_complete:
            raise validation_error(
                "head_taxonomy_version_required",
                "发布头部 taxonomy 事实时必须提供稳定 taxonomy version。",
            )
        if catalog.head_taxonomy_content_sha256 is not None:
            raise validation_error(
                "head_taxonomy_hash_invalid",
                "未发布 taxonomy version 时不能声明 taxonomy 内容身份。",
            )
    else:
        expected_taxonomy_hash = head_taxonomy_content_sha256(
            catalog_revision=catalog.revision_id,
            catalog_content_sha256=catalog.content_sha256,
            taxonomy_version=catalog.head_taxonomy_version,
            categories_by_role={role: tuple(values) for role, values in sorted(taxonomy_by_role.items())},
        )
        if catalog.head_taxonomy_content_sha256 != expected_taxonomy_hash:
            raise validation_error(
                "head_taxonomy_hash_mismatch",
                "头部 taxonomy 内容身份与规范关系事实不一致。",
            )

    defaults_by_base: dict[str, str] = {}
    for preset in catalog.presets:
        if preset.base_item_id not in item_ids:
            diagnostics.append(_diagnostic("preset_base", preset.preset_id, "item", preset.base_item_id))
        root_quantity = 0
        for content in preset.contents:
            if content.item_id not in item_ids:
                diagnostics.append(_diagnostic("preset_contains", preset.preset_id, "item", content.item_id))
            if content.item_id == preset.base_item_id:
                root_quantity = content.quantity
        if root_quantity != 1:
            raise validation_error(
                "preset_root_quantity_invalid",
                "Catalog preset 必须恰好包含一个 base item。",
                presetId=preset.preset_id,
                baseItemId=preset.base_item_id,
                quantity=root_quantity,
            )
        if preset.is_default:
            previous = defaults_by_base.get(preset.base_item_id)
            if previous is not None:
                raise validation_error(
                    "default_preset_duplicate",
                    "同一 base item 只能声明一个默认预设。",
                    baseItemId=preset.base_item_id,
                    presetIds=(previous, preset.preset_id),
                )
            defaults_by_base[preset.base_item_id] = preset.preset_id

    for category in catalog.categories:
        if category.parent_category_id is not None and category.parent_category_id not in category_ids:
            diagnostics.append(
                _diagnostic("category_parent", category.category_id, "category", category.parent_category_id)
            )
    for relation in catalog.relationships:
        targets = {
            "item": item_ids,
            "category": category_ids,
            "slot": slot_ids,
        }.get(relation.target_kind, set())
        if relation.target_id not in targets:
            diagnostics.append(
                _diagnostic(
                    relation.relation_type,
                    relation.source_item_id,
                    relation.target_kind,
                    relation.target_id,
                    relation.slot_id,
                )
            )
    if diagnostics:
        diagnostics.sort(
            key=lambda row: (
                row["relationType"],
                row["sourceId"],
                row["targetKind"],
                row["targetId"],
                row.get("slotId", ""),
            )
        )
        raise validation_error(
            "catalog_orphan_reference",
            "Catalog staging 包含未闭合引用。",
            count=len(diagnostics),
            diagnostics=diagnostics,
        )


class CatalogRevisionPublisher:
    """The sole writer for an already normalized and validated Catalog revision."""

    def __init__(self, database: DatabaseManager, *, clock: Callable[[], str] = utc_now) -> None:
        self.database = database
        self.clock = clock

    def publish(
        self,
        catalog: StagedCatalog,
        *,
        before_active_switch: Callable[[], None] | None = None,
    ) -> CatalogPublication:
        """Publish all Catalog rows and switch active in one short transaction."""
        validate_catalog(catalog)
        with self.database.write_session() as connection, connection:
            revision_row = connection.execute(
                "SELECT content_sha256, numeric_content_sha256, m2_eligible, active "
                "FROM catalog_revisions WHERE revision_id = ?",
                (catalog.revision_id,),
            ).fetchone()
            if revision_row is not None and (
                str(revision_row[0]) != catalog.content_sha256
                or str(revision_row[1]) != catalog.numeric_content_sha256
                or not bool(revision_row[2])
            ):
                raise validation_error(
                    "catalog_revision_conflict",
                    "Catalog revision ID 已绑定到不同内容。",
                    revisionId=catalog.revision_id,
                )
            if revision_row is not None:
                is_active = bool(revision_row[3])
                if not is_active:
                    if before_active_switch is not None:
                        before_active_switch()
                    _activate(connection, catalog.revision_id)
                return CatalogPublication(
                    catalog.revision_id,
                    catalog.revision_id,
                    catalog.content_sha256,
                    catalog.numeric_content_sha256,
                    len(catalog.items),
                    len(catalog.relationships),
                    False,
                    not is_active,
                )

            connection.execute(
                "INSERT INTO catalog_revisions"
                "(revision_id, migration_legacy_hash, source_manifest_hash, content_sha256, "
                "numeric_content_sha256, m2_eligible, source_label, created_at, active, "
                "category_conflicts_complete, slot_conflicts_complete, "
                "loadout_attributes_complete, attribute_scale, presets_complete) "
                "VALUES (?, ?, NULL, ?, ?, 1, ?, ?, 0, ?, ?, ?, ?, ?)",
                (
                    catalog.revision_id,
                    _migration_legacy_hash(catalog.revision_id),
                    catalog.content_sha256,
                    catalog.numeric_content_sha256,
                    catalog.source_label,
                    self.clock(),
                    int(catalog.category_conflicts_complete),
                    int(catalog.slot_conflicts_complete),
                    int(catalog.loadout_attributes_complete),
                    catalog.attribute_scale,
                    int(catalog.presets_complete),
                ),
            )
            self._insert_rows(connection, catalog)
            if before_active_switch is not None:
                before_active_switch()
            _activate(connection, catalog.revision_id)
        return CatalogPublication(
            catalog.revision_id,
            catalog.revision_id,
            catalog.content_sha256,
            catalog.numeric_content_sha256,
            len(catalog.items),
            len(catalog.relationships),
            True,
            True,
        )

    @staticmethod
    def _insert_rows(connection: sqlite3.Connection, catalog: StagedCatalog) -> None:
        connection.executemany(
            "INSERT INTO catalog_categories(revision_id, category_id, raw_json) VALUES (?, ?, ?)",
            ((catalog.revision_id, category.category_id, category.canonical_json) for category in catalog.categories),
        )
        declared_roles = tuple(sorted({row.role for row in catalog.head_taxonomy_roles}))
        connection.execute(
            "INSERT INTO catalog_head_taxonomies"
            "(revision_id, taxonomy_version, catalog_content_sha256, content_sha256, "
            "declared_roles_json, complete) VALUES (?, ?, ?, ?, ?, ?)",
            (
                catalog.revision_id,
                catalog.head_taxonomy_version,
                catalog.content_sha256,
                catalog.head_taxonomy_content_sha256,
                _canonical_json(declared_roles),
                int(catalog.head_taxonomy_complete),
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_head_taxonomy_roles(revision_id, role, category_id) VALUES (?, ?, ?)",
            ((catalog.revision_id, row.role, row.category_id) for row in catalog.head_taxonomy_roles),
        )
        connection.executemany(
            "INSERT INTO catalog_items"
            "(revision_id, item_id, content_sha256, source_path, raw_json, width, height, stack_max_size) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    catalog.revision_id,
                    item.item_id,
                    item.content_sha256,
                    "catalog-publisher",
                    item.canonical_json,
                    item.width,
                    item.height,
                    item.stack_max_size,
                )
                for item in catalog.items
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_texts"
            "(revision_id, item_id, locale, name, short_name, description) VALUES (?, ?, ?, ?, ?, NULL)",
            (
                (catalog.revision_id, item.item_id, text.locale, text.name, text.short_name)
                for item in catalog.items
                for text in item.texts
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_aliases"
            "(revision_id, item_id, locale, alias, normalized_alias) VALUES (?, ?, 'und', ?, ?)",
            (
                (catalog.revision_id, item.item_id, alias.alias, alias.normalized_alias)
                for item in catalog.items
                for alias in item.aliases
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_slots(revision_id, item_id, slot_id, raw_json, required) VALUES (?, ?, ?, ?, ?)",
            (
                (
                    catalog.revision_id,
                    item.item_id,
                    slot.slot_id,
                    _canonical_json(_slot_value(slot)),
                    int(slot.required),
                )
                for item in catalog.items
                for slot in item.slots
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_item_attributes"
            "(revision_id, item_id, attribute_name, value_scaled) VALUES (?, ?, ?, ?)",
            (
                (catalog.revision_id, item.item_id, attribute_name, value_scaled)
                for item in catalog.items
                for attribute_name, value_scaled in item.scaled_attributes
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_item_types(revision_id, item_id, item_type) VALUES (?, ?, ?)",
            ((catalog.revision_id, item.item_id, item_type) for item in catalog.items for item_type in item.item_types),
        )
        connection.executemany(
            "INSERT INTO catalog_presets"
            "(revision_id, preset_id, base_item_id, is_default, content_sha256) VALUES (?, ?, ?, ?, ?)",
            (
                (
                    catalog.revision_id,
                    preset.preset_id,
                    preset.base_item_id,
                    int(preset.is_default),
                    preset.content_sha256,
                )
                for preset in catalog.presets
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_preset_contents(revision_id, preset_id, item_id, quantity) VALUES (?, ?, ?, ?)",
            (
                (catalog.revision_id, preset.preset_id, content.item_id, content.quantity)
                for preset in catalog.presets
                for content in preset.contents
            ),
        )
        connection.executemany(
            "INSERT INTO catalog_relationships"
            "(revision_id, source_item_id, relation_type, target_kind, target_id, slot_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                (
                    catalog.revision_id,
                    relation.source_item_id,
                    relation.relation_type,
                    relation.target_kind,
                    relation.target_id,
                    relation.slot_id,
                )
                for relation in catalog.relationships
            ),
        )


def _insert_legacy_projection(
    connection: sqlite3.Connection,
    revision_id: str,
    item: LegacyCatalogItem,
) -> None:
    data = item.data
    localizations = data.get("localizations")
    locale_values: dict[str, Mapping[str, Any]] = {}
    if isinstance(localizations, dict):
        locale_values.update(
            (locale, value)
            for locale, value in localizations.items()
            if isinstance(locale, str) and isinstance(value, dict)
        )
    locale_values.setdefault(
        "und",
        {"name": data.get("name"), "shortName": data.get("shortName"), "description": data.get("description")},
    )
    for locale in sorted(locale_values):
        value = locale_values[locale]
        name = value.get("name")
        short_name = value.get("shortName")
        description = value.get("description")
        if not isinstance(name, str) or not name:
            if locale == "und":
                continue
            raise validation_error(
                "localization_name_invalid",
                "本地化名称必须是非空字符串。",
                itemId=item.item_id,
                locale=locale,
            )
        connection.execute(
            "INSERT INTO catalog_texts"
            "(revision_id, item_id, locale, name, short_name, description) VALUES (?, ?, ?, ?, ?, ?)",
            (
                revision_id,
                item.item_id,
                locale,
                name,
                short_name if isinstance(short_name, str) else None,
                description if isinstance(description, str) else None,
            ),
        )
        aliases = {name}
        if isinstance(short_name, str) and short_name:
            aliases.add(short_name)
        connection.executemany(
            "INSERT INTO catalog_aliases(revision_id, item_id, locale, alias, normalized_alias) VALUES (?, ?, ?, ?, ?)",
            ((revision_id, item.item_id, locale, alias, _normalize_legacy_alias(alias)) for alias in sorted(aliases)),
        )

    properties = data.get("properties")
    if isinstance(properties, dict):
        slots = properties.get("slots", [])
        if isinstance(slots, list):
            connection.executemany(
                "INSERT INTO catalog_slots(revision_id, item_id, slot_id, raw_json) VALUES (?, ?, ?, ?)",
                (
                    (revision_id, item.item_id, slot["id"], _canonical_json(slot))
                    for slot in slots
                    if isinstance(slot, dict) and isinstance(slot.get("id"), str) and slot["id"]
                ),
            )
    connection.executemany(
        "INSERT OR IGNORE INTO catalog_relationships"
        "(revision_id, source_item_id, relation_type, target_kind, target_id, slot_id) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            (revision_id, item.item_id, relation_type, target_kind, target_id, slot_id)
            for relation_type, target_kind, target_id, slot_id in _legacy_relationships(data)
        ),
    )


def _legacy_relationships(item: Mapping[str, Any]) -> Sequence[tuple[str, str, str, str]]:
    relationships: list[tuple[str, str, str, str]] = []
    for field, relation in (("containsItems", "contains"), ("conflictingItems", "conflicts")):
        relationships.extend((relation, "item", target, "") for target in _legacy_target_ids(item.get(field)))
    properties = item.get("properties")
    if not isinstance(properties, dict):
        return relationships
    relationships.extend(
        ("allows_ammo", "item", target, "") for target in _legacy_target_ids(properties.get("allowedAmmo"))
    )
    slots = properties.get("slots")
    if not isinstance(slots, list):
        return relationships
    for slot in slots:
        if not isinstance(slot, dict) or not isinstance(slot.get("id"), str) or not slot["id"]:
            continue
        filters = slot.get("filters")
        if not isinstance(filters, dict):
            continue
        for field, relation, kind in (
            ("allowedItems", "slot_allows", "item"),
            ("excludedItems", "slot_excludes", "item"),
            ("allowedCategories", "slot_allows", "category"),
            ("excludedCategories", "slot_excludes", "category"),
        ):
            relationships.extend(
                (relation, kind, target, slot["id"]) for target in _legacy_target_ids(filters.get(field))
            )
    return relationships


def _legacy_target_ids(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    targets: list[str] = []
    for target in value:
        if isinstance(target, str) and target:
            targets.append(target)
        elif isinstance(target, dict):
            target_id = target.get("id", target.get("item"))
            if isinstance(target_id, str) and target_id:
                targets.append(target_id)
    return tuple(targets)


def _normalize_legacy_alias(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(normalized.split())


def normalize_catalog(dto: CatalogRevisionDTO) -> StagedCatalog:
    """Create a canonical, order-independent staging representation from a DTO."""
    revision_id = _stable_id(dto.revision_id, "revisionId")
    source_label = dto.source_label.strip()
    if not isinstance(dto.loadout_attributes_complete, bool):
        raise validation_error(
            "catalog_boolean_invalid",
            "Catalog loadoutAttributesComplete 必须是布尔值。",
            field="loadoutAttributesComplete",
        )
    for field, value in (
        ("categoryConflictsComplete", dto.category_conflicts_complete),
        ("slotConflictsComplete", dto.slot_conflicts_complete),
        ("presetsComplete", dto.presets_complete),
        ("headTaxonomy.complete", dto.head_taxonomy.complete),
    ):
        if not isinstance(value, bool):
            raise validation_error(
                "catalog_boolean_invalid",
                f"Catalog {field} 必须是布尔值。",
                field=field,
            )
    attribute_scale = _positive_scale(dto.attribute_scale)
    categories = _normalize_categories(dto.categories)
    items = _normalize_items(dto.items)
    presets = _normalize_presets(dto.presets)
    taxonomy_version, taxonomy_roles = _normalize_head_taxonomy(dto.head_taxonomy)
    relationships = tuple(sorted(_relationships(items), key=_relationship_key))
    head_taxonomy_value = {
        "taxonomyVersion": taxonomy_version,
        "complete": dto.head_taxonomy.complete,
        "roles": [{"role": row.role, "categoryId": row.category_id} for row in taxonomy_roles],
    }
    content = {
        "schemaVersion": 1,
        "categoryConflictsComplete": dto.category_conflicts_complete,
        "slotConflictsComplete": dto.slot_conflicts_complete,
        "loadoutAttributesComplete": dto.loadout_attributes_complete,
        "attributeScale": attribute_scale,
        "presetsComplete": dto.presets_complete,
        "categories": [json.loads(category.canonical_json) for category in categories],
        "items": [json.loads(item.canonical_json) for item in items],
        "presets": [json.loads(preset.canonical_json) for preset in presets],
        "headTaxonomy": head_taxonomy_value,
    }
    numeric_content = {
        "schemaVersion": 1,
        "categoryConflictsComplete": dto.category_conflicts_complete,
        "slotConflictsComplete": dto.slot_conflicts_complete,
        "loadoutAttributesComplete": dto.loadout_attributes_complete,
        "attributeScale": attribute_scale,
        "presetsComplete": dto.presets_complete,
        "categories": [json.loads(category.canonical_json) for category in categories],
        "items": [_numeric_item_value(item) for item in items],
        "presets": [json.loads(preset.canonical_json) for preset in presets],
        "headTaxonomy": head_taxonomy_value,
    }
    content_sha256 = _sha256(_canonical_json(content))
    taxonomy_by_role: dict[str, list[str]] = {}
    for row in taxonomy_roles:
        taxonomy_by_role.setdefault(row.role, []).append(row.category_id)
    taxonomy_content_sha256 = (
        head_taxonomy_content_sha256(
            catalog_revision=revision_id,
            catalog_content_sha256=content_sha256,
            taxonomy_version=taxonomy_version,
            categories_by_role={role: tuple(values) for role, values in sorted(taxonomy_by_role.items())},
        )
        if taxonomy_version is not None
        else None
    )
    return StagedCatalog(
        revision_id,
        source_label,
        content_sha256,
        _sha256(_canonical_json(numeric_content)),
        items,
        categories,
        relationships,
        dto.category_conflicts_complete,
        dto.slot_conflicts_complete,
        dto.loadout_attributes_complete,
        attribute_scale,
        dto.presets_complete,
        presets,
        taxonomy_version,
        dto.head_taxonomy.complete,
        taxonomy_roles,
        taxonomy_content_sha256,
    )


def _normalize_head_taxonomy(
    taxonomy: CatalogHeadTaxonomyDTO,
) -> tuple[str | None, tuple[StagedHeadTaxonomyRole, ...]]:
    if not isinstance(taxonomy.complete, bool):
        raise validation_error(
            "catalog_boolean_invalid",
            "Catalog headTaxonomy.complete 必须是布尔值。",
            field="headTaxonomy.complete",
        )
    version = (
        _strict_stable_text(taxonomy.taxonomy_version, "headTaxonomy.taxonomyVersion")
        if taxonomy.taxonomy_version is not None
        else None
    )
    normalized: set[StagedHeadTaxonomyRole] = set()
    for value in taxonomy.roles:
        role = _strict_stable_text(value.role, "headTaxonomy.role")
        if role not in HEAD_TAXONOMY_ROLE_SET:
            raise validation_error(
                "head_taxonomy_role_unknown",
                "头部 taxonomy 包含未知语义角色。",
                role=role,
            )
        category_id = _strict_stable_text(value.category_id, "headTaxonomy.categoryId")
        row = StagedHeadTaxonomyRole(role, category_id)
        if row in normalized:
            raise validation_error(
                "head_taxonomy_duplicate",
                "头部 taxonomy 不能包含重复 role/category 映射。",
                role=role,
                categoryId=category_id,
            )
        normalized.add(row)
    rows = tuple(sorted(normalized))
    declared_roles = frozenset(row.role for row in rows)
    if taxonomy.complete and declared_roles != HEAD_TAXONOMY_ROLE_SET:
        raise validation_error(
            "head_taxonomy_roles_incomplete",
            "完整的头部 taxonomy 必须显式覆盖全部语义角色。",
            missingRoles=tuple(sorted(HEAD_TAXONOMY_ROLE_SET - declared_roles)),
            unknownRoles=tuple(sorted(declared_roles - HEAD_TAXONOMY_ROLE_SET)),
        )
    if version is None and (rows or taxonomy.complete):
        raise validation_error(
            "head_taxonomy_version_required",
            "发布头部 taxonomy 事实时必须提供稳定 taxonomy version。",
        )
    return version, rows


def _normalize_presets(presets: Sequence[CatalogPresetDTO]) -> tuple[StagedCatalogPreset, ...]:
    normalized: dict[str, StagedCatalogPreset] = {}
    for preset in presets:
        preset_id = _stable_id(preset.preset_id, "presetId")
        if preset_id in normalized:
            raise validation_error("catalog_preset_duplicate", "Catalog preset ID 必须唯一。", presetId=preset_id)
        base_item_id = _stable_id(preset.base_item_id, "baseItemId")
        if not isinstance(preset.is_default, bool):
            raise validation_error(
                "catalog_preset_default_invalid",
                "Catalog preset isDefault 必须是布尔值。",
                presetId=preset_id,
            )
        contents_by_item: dict[str, StagedCatalogPresetContent] = {}
        for content in preset.contents:
            item_id = _stable_id(content.item_id, "itemId")
            if item_id in contents_by_item:
                raise validation_error(
                    "catalog_preset_content_duplicate",
                    "同一 preset 内 item ID 不能重复，数量必须使用 quantity 表达。",
                    presetId=preset_id,
                    itemId=item_id,
                )
            quantity = _positive_integer(content.quantity, "quantity")
            contents_by_item[item_id] = StagedCatalogPresetContent(item_id, quantity)
        if not contents_by_item:
            raise validation_error(
                "catalog_preset_contents_empty",
                "Catalog preset 必须包含至少一个物品。",
                presetId=preset_id,
            )
        contents = tuple(contents_by_item[item_id] for item_id in sorted(contents_by_item))
        value = {
            "presetId": preset_id,
            "baseItemId": base_item_id,
            "isDefault": preset.is_default,
            "contents": [{"itemId": content.item_id, "quantity": content.quantity} for content in contents],
        }
        canonical = _canonical_json(value)
        normalized[preset_id] = StagedCatalogPreset(
            preset_id,
            base_item_id,
            preset.is_default,
            contents,
            _sha256(canonical),
            canonical,
        )
    return tuple(normalized[preset_id] for preset_id in sorted(normalized))


def _normalize_categories(categories: Sequence[CatalogCategoryDTO]) -> tuple[StagedCatalogCategory, ...]:
    normalized: dict[str, StagedCatalogCategory] = {}
    for category in categories:
        category_id = _stable_id(category.category_id, "categoryId")
        parent_id = (
            _stable_id(category.parent_category_id, "parentCategoryId")
            if category.parent_category_id is not None
            else None
        )
        canonical = _canonical_json({"categoryId": category_id, "parentCategoryId": parent_id})
        candidate = StagedCatalogCategory(category_id, parent_id, canonical)
        existing = normalized.get(category_id)
        if existing is not None and existing != candidate:
            raise validation_error(
                "catalog_category_conflict",
                "同一 category ID 出现不同内容。",
                categoryId=category_id,
            )
        normalized[category_id] = candidate
    return tuple(normalized[key] for key in sorted(normalized))


def _normalize_items(items: Sequence[CatalogItemDTO]) -> tuple[StagedCatalogItem, ...]:
    normalized: dict[str, StagedCatalogItem] = {}
    for item in items:
        candidate = _normalize_item(item)
        existing = normalized.get(candidate.item_id)
        if existing is not None and existing != candidate:
            raise validation_error(
                "catalog_item_conflict",
                "同一 item ID 出现不同内容。",
                itemId=candidate.item_id,
            )
        normalized[candidate.item_id] = candidate
    if not normalized:
        raise validation_error("catalog_items_invalid", "Catalog 至少需要一个 item。")
    return tuple(normalized[key] for key in sorted(normalized))


def _normalize_item(item: CatalogItemDTO) -> StagedCatalogItem:
    item_id = _stable_id(item.item_id, "itemId")
    texts = _normalize_texts(item.texts, item_id)
    aliases = _normalize_aliases(item.aliases, item_id)
    slots = _normalize_slots(item.slots, item_id)
    category_ids = _stable_ids(item.category_ids, "categoryIds")
    contains_ids = _stable_ids(item.contains_item_ids, "containsItemIds")
    conflict_ids = _stable_ids(item.conflicting_item_ids, "conflictingItemIds")
    ammo_ids = _stable_ids(item.allowed_ammo_item_ids, "allowedAmmoItemIds")
    category_conflict_ids = _stable_ids(item.conflicting_category_ids, "conflictingCategoryIds")
    slot_conflict_ids = _stable_ids(item.conflicting_slot_ids, "conflictingSlotIds")
    scaled_attributes = _normalize_scaled_attributes(item.scaled_attributes)
    item_types = _unique_stable_ids(item.item_types, "types", duplicate_code="catalog_item_type_duplicate")
    value: dict[str, object] = {
        "itemId": item_id,
        "width": _positive_integer(item.width, "width"),
        "height": _positive_integer(item.height, "height"),
        "stackMaxSize": _positive_integer(item.stack_max_size, "stackMaxSize"),
        "texts": {text.locale: {"name": text.name, "shortName": text.short_name} for text in texts},
        "aliases": [alias.alias for alias in aliases],
        "categoryIds": list(category_ids),
        "slots": [_slot_value(slot) for slot in slots],
        "containsItemIds": list(contains_ids),
        "conflictingItemIds": list(conflict_ids),
        "allowedAmmoItemIds": list(ammo_ids),
        "conflictingCategoryIds": list(category_conflict_ids),
        "conflictingSlotIds": list(slot_conflict_ids),
        "scaledAttributes": dict(scaled_attributes),
        "types": list(item_types),
    }
    base_price = None if item.base_price_rub is None else _positive_integer(item.base_price_rub, "basePrice")
    if base_price is not None:
        value["basePrice"] = base_price
    canonical = _canonical_json(value)
    return StagedCatalogItem(
        item_id,
        item.width,
        item.height,
        item.stack_max_size,
        texts,
        aliases,
        category_ids,
        slots,
        contains_ids,
        conflict_ids,
        ammo_ids,
        category_conflict_ids,
        slot_conflict_ids,
        scaled_attributes,
        item_types,
        _sha256(canonical),
        canonical,
        base_price,
    )


def _normalize_texts(texts: Sequence[CatalogTextDTO], item_id: str) -> tuple[StagedCatalogText, ...]:
    normalized: dict[str, StagedCatalogText] = {}
    for text in texts:
        locale = _stable_id(text.locale, "locale")
        if not text.name.strip():
            raise validation_error(
                "catalog_name_missing",
                "Catalog text name 不能为空。",
                itemId=item_id,
                locale=locale,
            )
        short_name = text.short_name.strip() if text.short_name is not None else None
        if short_name == "":
            short_name = None
        candidate = StagedCatalogText(locale, text.name.strip(), short_name)
        existing = normalized.get(locale)
        if existing is not None and existing != candidate:
            raise validation_error(
                "catalog_text_conflict",
                "同一 item/locale 出现不同文本。",
                itemId=item_id,
                locale=locale,
            )
        normalized[locale] = candidate
    if not normalized:
        raise validation_error("catalog_name_missing", "Catalog item 至少需要一个非空名称。", itemId=item_id)
    return tuple(normalized[key] for key in sorted(normalized))


def _normalize_aliases(aliases: Sequence[str], item_id: str) -> tuple[StagedCatalogAlias, ...]:
    normalized: dict[str, StagedCatalogAlias] = {}
    for alias in aliases:
        normalized_alias = _normalize_search(alias)
        if not normalized_alias:
            raise validation_error("catalog_alias_invalid", "Catalog alias 规范化后不能为空。", itemId=item_id)
        candidate = StagedCatalogAlias(_display_alias(alias), normalized_alias)
        existing = normalized.get(normalized_alias)
        if existing is None or candidate.alias < existing.alias:
            normalized[normalized_alias] = candidate
    return tuple(normalized[key] for key in sorted(normalized))


def _normalize_slots(slots: Sequence[CatalogSlotDTO], item_id: str) -> tuple[StagedCatalogSlot, ...]:
    normalized: dict[str, StagedCatalogSlot] = {}
    for slot in slots:
        slot_id = _stable_id(slot.slot_id, "slotId")
        if slot_id in normalized:
            raise validation_error(
                "catalog_slot_duplicate",
                "同一 item 内 slot ID 必须唯一。",
                itemId=item_id,
                slotId=slot_id,
            )
        allowed = _stable_ids(slot.allowed_item_ids, "allowedItemIds")
        excluded = _stable_ids(slot.excluded_item_ids, "excludedItemIds")
        overlap = sorted(set(allowed) & set(excluded))
        if overlap:
            raise validation_error(
                "catalog_slot_filter_overlap",
                "Slot allowed/excluded item 集合不能重叠。",
                itemId=item_id,
                slotId=slot_id,
                itemIds=overlap,
            )
        normalized[slot_id] = StagedCatalogSlot(slot_id, slot.required, allowed, excluded)
    return tuple(normalized[key] for key in sorted(normalized))


def _relationships(items: Sequence[StagedCatalogItem]) -> list[CatalogRelationship]:
    result: list[CatalogRelationship] = []
    for item in items:
        result.extend(CatalogRelationship(item.item_id, "category", "category", target) for target in item.category_ids)
        result.extend(
            CatalogRelationship(item.item_id, "contains", "item", target) for target in item.contains_item_ids
        )
        result.extend(
            CatalogRelationship(item.item_id, "conflict", "item", target) for target in item.conflicting_item_ids
        )
        result.extend(
            CatalogRelationship(item.item_id, "conflict", "category", target)
            for target in item.conflicting_category_ids
        )
        result.extend(
            CatalogRelationship(item.item_id, "conflict", "slot", target) for target in item.conflicting_slot_ids
        )
        result.extend(
            CatalogRelationship(item.item_id, "ammo", "item", target) for target in item.allowed_ammo_item_ids
        )
        for slot in item.slots:
            result.extend(
                CatalogRelationship(item.item_id, "slot_allowed", "item", target, slot.slot_id)
                for target in slot.allowed_item_ids
            )
            result.extend(
                CatalogRelationship(item.item_id, "slot_excluded", "item", target, slot.slot_id)
                for target in slot.excluded_item_ids
            )
    return result


def _item_from_mapping(value: Mapping[str, object]) -> CatalogItemDTO:
    raw_texts = value.get("texts")
    if not isinstance(raw_texts, Mapping):
        raise validation_error("catalog_name_missing", "Catalog item texts 必须是 locale 到文本的映射。")
    texts = tuple(
        _text_from_mapping(locale, _mapping(text, "catalog_text_invalid")) for locale, text in raw_texts.items()
    )
    raw_slots = _optional_sequence(value, "slots")
    return CatalogItemDTO(
        _required_string(value, "itemId", "catalog_item_id_invalid"),
        _required_integer(value, "width"),
        _required_integer(value, "height"),
        _required_integer(value, "stackMaxSize"),
        texts,
        _string_sequence(value, "aliases"),
        _string_sequence(value, "categoryIds"),
        tuple(_slot_from_mapping(_mapping(slot, "catalog_slot_invalid")) for slot in raw_slots),
        _string_sequence(value, "containsItemIds"),
        _string_sequence(value, "conflictingItemIds"),
        _string_sequence(value, "allowedAmmoItemIds"),
        _string_sequence(value, "conflictingCategoryIds"),
        _string_sequence(value, "conflictingSlotIds"),
        _scaled_attributes_from_mapping(value),
        _string_sequence(value, "types"),
        None if value.get("basePrice") is None else _required_integer(value, "basePrice"),
    )


def _head_taxonomy_from_mapping(value: object) -> CatalogHeadTaxonomyDTO:
    if value is None:
        return CatalogHeadTaxonomyDTO()
    taxonomy = _mapping(value, "head_taxonomy_invalid")
    raw_version = taxonomy.get("taxonomyVersion")
    if raw_version is not None and not isinstance(raw_version, str):
        raise validation_error(
            "head_taxonomy_version_invalid",
            "Catalog headTaxonomy.taxonomyVersion 必须是字符串或 null。",
        )
    raw_roles = _optional_sequence(taxonomy, "roles")
    roles = tuple(_head_taxonomy_role_from_mapping(_mapping(row, "head_taxonomy_role_invalid")) for row in raw_roles)
    return CatalogHeadTaxonomyDTO(
        raw_version,
        _optional_boolean(taxonomy, "complete"),
        roles,
    )


def _head_taxonomy_role_from_mapping(value: Mapping[str, object]) -> CatalogHeadTaxonomyRoleDTO:
    return CatalogHeadTaxonomyRoleDTO(
        _required_string(value, "role", "head_taxonomy_role_invalid"),
        _required_string(value, "categoryId", "head_taxonomy_category_invalid"),
    )


def _preset_from_mapping(value: Mapping[str, object]) -> CatalogPresetDTO:
    raw_default = value.get("isDefault")
    if not isinstance(raw_default, bool):
        raise validation_error("catalog_preset_default_invalid", "Catalog preset isDefault 必须是布尔值。")
    contents = tuple(
        _preset_content_from_mapping(_mapping(content, "catalog_preset_content_invalid"))
        for content in _required_sequence(value, "contents", "catalog_preset_contents_invalid")
    )
    return CatalogPresetDTO(
        _required_string(value, "presetId", "catalog_preset_id_invalid"),
        _required_string(value, "baseItemId", "catalog_preset_base_invalid"),
        raw_default,
        contents,
    )


def _preset_content_from_mapping(value: Mapping[str, object]) -> CatalogPresetContentDTO:
    return CatalogPresetContentDTO(
        _required_string(value, "itemId", "catalog_preset_item_invalid"),
        _required_integer(value, "quantity"),
    )


def _text_from_mapping(locale: object, value: Mapping[str, object]) -> CatalogTextDTO:
    if not isinstance(locale, str):
        raise validation_error("catalog_locale_invalid", "Catalog text locale 必须是字符串。")
    name = value.get("name")
    if not isinstance(name, str) or not name.strip():
        raise validation_error("catalog_name_missing", "Catalog text name 不能为空。", locale=locale)
    short_name = value.get("shortName")
    if short_name is not None and not isinstance(short_name, str):
        raise validation_error("catalog_short_name_invalid", "Catalog shortName 必须是字符串或 null。", locale=locale)
    return CatalogTextDTO(locale, name, short_name)


def _slot_from_mapping(value: Mapping[str, object]) -> CatalogSlotDTO:
    required = value.get("required")
    if not isinstance(required, bool):
        raise validation_error("catalog_slot_required_invalid", "Catalog slot required 必须是布尔值。")
    return CatalogSlotDTO(
        _required_string(value, "slotId", "catalog_slot_id_invalid"),
        required,
        _string_sequence(value, "allowedItemIds"),
        _string_sequence(value, "excludedItemIds"),
    )


def _category_from_mapping(value: Mapping[str, object]) -> CatalogCategoryDTO:
    category_id = value.get("categoryId", value.get("id"))
    if not isinstance(category_id, str):
        raise validation_error("catalog_category_id_invalid", "Catalog categoryId 必须是字符串。")
    parent = value.get("parentCategoryId")
    if parent is not None and not isinstance(parent, str):
        raise validation_error("catalog_category_parent_invalid", "Catalog parentCategoryId 必须是字符串或 null。")
    return CatalogCategoryDTO(category_id, parent)


def _activate(connection: sqlite3.Connection, revision_id: str) -> None:
    connection.execute("UPDATE catalog_revisions SET active = 0 WHERE active = 1")
    changed = connection.execute(
        "UPDATE catalog_revisions SET active = 1 WHERE revision_id = ?",
        (revision_id,),
    ).rowcount
    if changed != 1:
        raise RuntimeError("Catalog revision disappeared before activation")


def _migration_legacy_hash(revision_id: str) -> str:
    """Populate the v1 compatibility key without assigning it source semantics."""
    identity = f"catalog-revision-v3\0{revision_id}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _diagnostic(
    relation_type: str,
    source_id: str,
    target_kind: str,
    target_id: str,
    slot_id: str = "",
) -> dict[str, str]:
    value = {
        "relationType": relation_type,
        "sourceId": source_id,
        "targetKind": target_kind,
        "targetId": target_id,
    }
    if slot_id:
        value["slotId"] = slot_id
    return value


def _relationship_key(value: CatalogRelationship) -> tuple[str, str, str, str, str]:
    return (value.source_item_id, value.relation_type, value.target_kind, value.target_id, value.slot_id)


def _slot_value(slot: StagedCatalogSlot) -> dict[str, object]:
    return {
        "slotId": slot.slot_id,
        "required": slot.required,
        "allowedItemIds": list(slot.allowed_item_ids),
        "excludedItemIds": list(slot.excluded_item_ids),
    }


def _numeric_item_value(item: StagedCatalogItem) -> dict[str, object]:
    value: dict[str, object] = {
        "itemId": item.item_id,
        "width": item.width,
        "height": item.height,
        "stackMaxSize": item.stack_max_size,
        "categoryIds": list(item.category_ids),
        "slots": [_slot_value(slot) for slot in item.slots],
        "containsItemIds": list(item.contains_item_ids),
        "conflictingItemIds": list(item.conflicting_item_ids),
        "allowedAmmoItemIds": list(item.allowed_ammo_item_ids),
        "conflictingCategoryIds": list(item.conflicting_category_ids),
        "conflictingSlotIds": list(item.conflicting_slot_ids),
        "scaledAttributes": dict(item.scaled_attributes),
        "types": list(item.item_types),
    }
    if item.base_price_rub is not None:
        value["basePrice"] = item.base_price_rub
    return value


def _scaled_attributes_from_mapping(value: Mapping[str, object]) -> tuple[tuple[str, int], ...]:
    raw = value.get("scaledAttributes", {})
    if not isinstance(raw, Mapping):
        raise validation_error(
            "scaled_attributes_invalid",
            "Catalog scaledAttributes 必须是 attribute name 到缩放整数的 object。",
        )
    result: list[tuple[str, int]] = []
    for name, scaled_value in raw.items():
        if not isinstance(name, str) or not name or name != name.strip():
            raise validation_error("attribute_name_invalid", "Catalog attribute name 必须是稳定的非空字符串。")
        result.append((name, _scaled_integer(scaled_value, name)))
    return tuple(result)


def _normalize_scaled_attributes(values: Sequence[tuple[str, int]]) -> tuple[tuple[str, int], ...]:
    normalized: dict[str, int] = {}
    for entry in values:
        if not isinstance(entry, tuple) or len(entry) != 2:
            raise validation_error("scaled_attributes_invalid", "Catalog scaled attributes 必须是名称和值二元组。")
        name, value = entry
        if not isinstance(name, str) or not name or name != name.strip():
            raise validation_error("attribute_name_invalid", "Catalog attribute name 必须是稳定的非空字符串。")
        if name in normalized:
            raise validation_error(
                "attribute_name_duplicate",
                "同一 item 内 attribute name 必须唯一。",
                attributeName=name,
            )
        normalized[name] = _scaled_integer(value, name)
    return tuple(sorted(normalized.items()))


def _scaled_integer(value: object, attribute_name: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < -MAX_SCALED_INTEGER
        or value > MAX_SCALED_INTEGER
    ):
        raise validation_error(
            "scaled_attribute_invalid",
            "Catalog scaled attribute 必须是有界整数。",
            attributeName=attribute_name,
        )
    return value


def _positive_scale(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_SCALED_INTEGER:
        raise validation_error("attribute_scale_invalid", "Catalog attributeScale 必须是正整数。")
    return value


def _optional_positive_integer(value: Mapping[str, object], field: str, default: int) -> int:
    return _positive_scale(value.get(field, default))


def _optional_boolean(value: Mapping[str, object], field: str) -> bool:
    raw = value.get(field, False)
    if not isinstance(raw, bool):
        raise validation_error("catalog_boolean_invalid", f"Catalog {field} 必须是布尔值。", field=field)
    return raw


def _stable_ids(values: Sequence[str], field: str) -> tuple[str, ...]:
    return tuple(sorted({_stable_id(value, field) for value in values}))


def _unique_stable_ids(values: Sequence[str], field: str, *, duplicate_code: str) -> tuple[str, ...]:
    normalized = tuple(_stable_id(value, field) for value in values)
    if len(normalized) != len(set(normalized)):
        raise validation_error(duplicate_code, f"Catalog {field} 不能包含重复值。", field=field)
    return tuple(sorted(normalized))


def _stable_id(value: str, field: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise validation_error("catalog_id_invalid", f"Catalog {field} 必须是非空字符串。", field=field)
    return normalized


def _strict_stable_text(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or value != unicodedata.normalize("NFKC", value)
    ):
        raise validation_error(
            "head_taxonomy_text_unstable",
            f"Catalog {field} 必须是非空、已裁剪且 NFKC 稳定的字符串。",
            field=field,
        )
    return value


def _positive_integer(value: int, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise validation_error("integer_required", f"Catalog {field} 必须是整数。", field=field)
    if not 1 <= value <= MAX_SIGNED_32:
        raise validation_error(
            "integer_out_of_range",
            f"Catalog {field} 必须在 1..{MAX_SIGNED_32}。",
            field=field,
            minimum=1,
            maximum=MAX_SIGNED_32,
        )
    return value


def _required_integer(value: Mapping[str, object], field: str) -> int:
    item = value.get(field)
    if isinstance(item, bool) or not isinstance(item, int):
        raise validation_error("integer_required", f"Catalog {field} 必须是整数。", field=field)
    return _positive_integer(item, field)


def _required_string(value: Mapping[str, object], field: str, code: str) -> str:
    item = value.get(field)
    if not isinstance(item, str) or not item.strip():
        raise validation_error(code, f"Catalog {field} 必须是非空字符串。", field=field)
    return item


def _mapping(value: object, code: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise validation_error(code, "Catalog 对象字段必须是 JSON object。")
    return value


def _required_sequence(value: Mapping[str, object], field: str, code: str) -> Sequence[object]:
    item = value.get(field)
    if not _is_sequence(item):
        raise validation_error(code, f"Catalog {field} 必须是数组。", field=field)
    return cast(Sequence[object], item)


def _optional_sequence(value: Mapping[str, object], field: str) -> Sequence[object]:
    item = value.get(field, ())
    if not _is_sequence(item):
        raise validation_error("catalog_sequence_invalid", f"Catalog {field} 必须是数组。", field=field)
    return cast(Sequence[object], item)


def _string_sequence(value: Mapping[str, object], field: str) -> tuple[str, ...]:
    result: list[str] = []
    for item in _optional_sequence(value, field):
        if not isinstance(item, str):
            raise validation_error("catalog_id_invalid", f"Catalog {field} 只能包含字符串。", field=field)
        result.append(item)
    return tuple(result)


def _is_sequence(value: object) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def _display_alias(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def _normalize_search(value: str) -> str:
    return _display_alias(value).casefold()


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
