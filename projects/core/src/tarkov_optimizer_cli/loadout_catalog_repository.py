"""Read-only relational projection from one Catalog revision into Loadout facts."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import data_error
from tarkov_optimizer_cli.loadout_validation import (
    CatalogConflictExtension,
    CatalogConflictRule,
    LoadoutCatalogProjection,
)


@dataclass(frozen=True, slots=True)
class LoadedLoadoutCatalog:
    projection: LoadoutCatalogProjection
    disabled_items_revision: int


class LoadoutCatalogRepository:
    """Load complete typed facts without interpreting stored source JSON."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def load(self, context: ComputationContext, *, require_active: bool = True) -> LoadedLoadoutCatalog:
        expected_disabled_revision = _context_disabled_revision(context)
        with self.database.read_session() as connection:
            revision = connection.execute(
                "SELECT active,category_conflicts_complete,slot_conflicts_complete,"
                "loadout_attributes_complete,attribute_scale "
                "FROM catalog_revisions WHERE revision_id = ?",
                (context.catalog_revision,),
            ).fetchone()
            if revision is None:
                raise data_error("loadout_catalog_missing", "计算上下文引用的 Catalog revision 不存在。")
            if require_active and not bool(revision["active"]):
                raise data_error("loadout_catalog_stale", "计算上下文引用的 Catalog revision 已不再 active。")
            disabled, disabled_revision = _disabled_items(connection)
            if disabled_revision != expected_disabled_revision:
                raise data_error(
                    "disabled_items_revision_mismatch",
                    "全局禁用项 revision 与计算上下文不一致。",
                    expectedRevision=expected_disabled_revision,
                    actualRevision=disabled_revision,
                )
            items, conflict_rules = load_catalog_items(connection, context.catalog_revision)

        projection = LoadoutCatalogProjection.from_catalog_items(
            context.catalog_revision,
            items,
            disabled_item_ids=disabled,
            conflict_extension=CatalogConflictExtension(
                f"catalog:{context.catalog_revision}",
                conflict_rules,
                category_conflicts_complete=bool(revision["category_conflicts_complete"]),
                slot_conflicts_complete=bool(revision["slot_conflicts_complete"]),
            ),
            attribute_scale=int(revision["attribute_scale"]),
            loadout_attributes_complete=bool(revision["loadout_attributes_complete"]),
            attribute_source_id=f"catalog:{context.catalog_revision}:catalog_item_attributes",
        )
        return LoadedLoadoutCatalog(projection, disabled_revision)


def _context_disabled_revision(context: ComputationContext) -> int:
    parameters = dict(context.parameters)
    value = parameters.get("disabledItemsRevision")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise data_error(
            "disabled_items_revision_missing",
            "Loadout 计算上下文必须固定 disabledItemsRevision。",
        )
    return value


def _disabled_items(connection: sqlite3.Connection) -> tuple[tuple[str, ...], int]:
    row = connection.execute(
        "SELECT value_json,revision FROM platform_settings WHERE key = 'disabled_item_ids'"
    ).fetchone()
    if row is None:
        return (), 0
    try:
        payload = json.loads(str(row["value_json"]))
    except json.JSONDecodeError as error:
        raise data_error("disabled_items_setting_invalid", "全局禁用项设置无法解析。") from error
    if (
        not isinstance(payload, list)
        or any(not isinstance(value, str) or not value or value != value.strip() for value in payload)
        or len(payload) != len(set(payload))
    ):
        raise data_error("disabled_items_setting_invalid", "全局禁用项设置格式无效。")
    revision = row["revision"]
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise data_error("disabled_items_setting_invalid", "全局禁用项 revision 无效。")
    return tuple(sorted(payload)), revision


def load_catalog_items(
    connection: sqlite3.Connection,
    revision_id: str,
) -> tuple[tuple[CatalogItemDTO, ...], tuple[CatalogConflictRule, ...]]:
    item_rows = connection.execute(
        "SELECT item_id,width,height,stack_max_size FROM catalog_items WHERE revision_id = ? ORDER BY item_id",
        (revision_id,),
    ).fetchall()
    if not item_rows:
        raise data_error("loadout_catalog_empty", "Catalog revision 不包含物品。")
    relationships = connection.execute(
        "SELECT source_item_id,relation_type,target_kind,target_id,slot_id "
        "FROM catalog_relationships WHERE revision_id = ? "
        "ORDER BY source_item_id,relation_type,target_kind,target_id,slot_id",
        (revision_id,),
    ).fetchall()
    by_source: dict[str, list[sqlite3.Row]] = {}
    for row in relationships:
        by_source.setdefault(str(row["source_item_id"]), []).append(row)
    attribute_rows = connection.execute(
        "SELECT item_id,attribute_name,value_scaled FROM catalog_item_attributes "
        "WHERE revision_id = ? ORDER BY item_id,attribute_name",
        (revision_id,),
    ).fetchall()
    attributes_by_item: dict[str, list[tuple[str, int]]] = {}
    for row in attribute_rows:
        attributes_by_item.setdefault(str(row["item_id"]), []).append(
            (str(row["attribute_name"]), int(row["value_scaled"]))
        )
    types_by_item: dict[str, list[str]] = {}
    for row in connection.execute(
        "SELECT item_id,item_type FROM catalog_item_types WHERE revision_id = ? ORDER BY item_id,item_type",
        (revision_id,),
    ):
        types_by_item.setdefault(str(row["item_id"]), []).append(str(row["item_type"]))
    slot_rows = connection.execute(
        "SELECT item_id,slot_id,required FROM catalog_slots WHERE revision_id = ? ORDER BY item_id,slot_id",
        (revision_id,),
    ).fetchall()
    slots_by_item: dict[str, list[CatalogSlotDTO]] = {}
    for row in slot_rows:
        item_id = str(row["item_id"])
        slot_id = str(row["slot_id"])
        facts = by_source.get(item_id, ())
        allowed = tuple(
            str(value["target_id"])
            for value in facts
            if value["relation_type"] == "slot_allowed" and value["slot_id"] == slot_id
        )
        excluded = tuple(
            str(value["target_id"])
            for value in facts
            if value["relation_type"] == "slot_excluded" and value["slot_id"] == slot_id
        )
        slots_by_item.setdefault(item_id, []).append(CatalogSlotDTO(slot_id, bool(row["required"]), allowed, excluded))

    items: list[CatalogItemDTO] = []
    conflicts: list[CatalogConflictRule] = []
    for row in item_rows:
        item_id = str(row["item_id"])
        facts = by_source.get(item_id, ())
        categories = _targets(facts, "category", "category")
        item_conflicts = _targets(facts, "conflict", "item")
        category_conflicts = _targets(facts, "conflict", "category")
        slot_conflicts = _targets(facts, "conflict", "slot")
        items.append(
            CatalogItemDTO(
                item_id,
                int(row["width"]),
                int(row["height"]),
                int(row["stack_max_size"]),
                (),
                category_ids=categories,
                slots=tuple(slots_by_item.get(item_id, ())),
                conflicting_item_ids=item_conflicts,
                conflicting_category_ids=category_conflicts,
                conflicting_slot_ids=slot_conflicts,
                scaled_attributes=tuple(attributes_by_item.get(item_id, ())),
                item_types=tuple(types_by_item.get(item_id, ())),
            )
        )
        conflicts.append(CatalogConflictRule(item_id, category_conflicts, slot_conflicts))
    return tuple(items), tuple(conflicts)


def _targets(rows: list[sqlite3.Row] | tuple[()], relation_type: str, target_kind: str) -> tuple[str, ...]:
    return tuple(
        str(row["target_id"])
        for row in rows
        if row["relation_type"] == relation_type and row["target_kind"] == target_kind
    )


__all__ = ["LoadedLoadoutCatalog", "LoadoutCatalogRepository", "load_catalog_items"]
