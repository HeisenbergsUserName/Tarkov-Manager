"""Read-only default-preset facts pinned to one Catalog computation context."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_evidence import catalog_base_prices
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import data_error
from tarkov_optimizer_cli.loadout_preset import (
    ItemDefinition,
    PresetContent,
    PresetDefinition,
    SlotDefinition,
)


@dataclass(frozen=True, slots=True)
class LoadedDefaultPreset:
    """Frozen relational snapshot accepted directly by ``hydrate_default_preset``."""

    catalog_revision_id: str
    computation_context_identity: str
    root_item_id: str
    preset: PresetDefinition
    items: Mapping[str, ItemDefinition]
    content_sha256: str


class LoadoutPresetRepository:
    """Load signed preset/type/compatibility facts without interpreting source JSON."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def fee_bases(self, context: ComputationContext) -> dict[str, int]:
        """Resolve the same catalog base prices as market sales, only for enabled resale."""
        with self.database.read_session() as connection:
            return catalog_base_prices(connection, context.catalog_revision)

    def load_default(
        self,
        context: ComputationContext,
        root_item_id: str,
        *,
        require_active: bool = True,
    ) -> LoadedDefaultPreset:
        if not root_item_id or root_item_id != root_item_id.strip():
            raise data_error("default_preset_root_invalid", "默认预设 root item ID 必须是稳定的非空字符串。")
        with self.database.read_session() as connection:
            revision = connection.execute(
                "SELECT active,presets_complete,category_conflicts_complete,slot_conflicts_complete "
                "FROM catalog_revisions WHERE revision_id=?",
                (context.catalog_revision,),
            ).fetchone()
            if revision is None:
                raise data_error("loadout_catalog_missing", "计算上下文引用的 Catalog revision 不存在。")
            if require_active and not bool(revision["active"]):
                raise data_error("loadout_catalog_stale", "计算上下文引用的 Catalog revision 已不再 active。")
            incomplete = tuple(
                name
                for name, complete in (
                    ("default_presets", revision["presets_complete"]),
                    ("category_conflicts", revision["category_conflicts_complete"]),
                    ("slot_conflicts", revision["slot_conflicts_complete"]),
                )
                if not bool(complete)
            )
            if incomplete:
                raise data_error(
                    "default_preset_capability_incomplete",
                    "Catalog revision 没有签署完整的默认预设水合事实。",
                    capabilities=incomplete,
                )
            preset_row = connection.execute(
                "SELECT preset_id,base_item_id,content_sha256 FROM catalog_presets "
                "WHERE revision_id=? AND base_item_id=? AND is_default=1",
                (context.catalog_revision, root_item_id),
            ).fetchone()
            if preset_row is None:
                raise data_error(
                    "default_preset_missing",
                    "当前 Catalog revision 没有为该 root item 声明默认预设。",
                    rootItemId=root_item_id,
                )
            preset = _load_preset(connection, context.catalog_revision, preset_row)
            items = _load_items(connection, context.catalog_revision)

        expected_hash = _preset_identity(preset)
        stored_hash = str(preset_row["content_sha256"])
        if stored_hash != expected_hash:
            raise data_error(
                "default_preset_identity_mismatch",
                "默认预设关系事实与签署内容身份不一致。",
                presetId=preset.preset_id,
            )
        return LoadedDefaultPreset(
            context.catalog_revision,
            context.identity,
            root_item_id,
            preset,
            MappingProxyType(items),
            stored_hash,
        )


def _load_preset(
    connection: sqlite3.Connection,
    revision_id: str,
    preset_row: sqlite3.Row,
) -> PresetDefinition:
    rows = connection.execute(
        "SELECT item_id,quantity FROM catalog_preset_contents WHERE revision_id=? AND preset_id=? ORDER BY item_id",
        (revision_id, preset_row["preset_id"]),
    ).fetchall()
    if not rows:
        raise data_error("default_preset_contents_missing", "默认预设不包含关系型 contents。")
    return PresetDefinition(
        str(preset_row["preset_id"]),
        ("preset",),
        str(preset_row["base_item_id"]),
        tuple(PresetContent(str(row["item_id"]), int(row["quantity"])) for row in rows),
    )


def _load_items(connection: sqlite3.Connection, revision_id: str) -> dict[str, ItemDefinition]:
    item_rows = connection.execute(
        "SELECT item_id FROM catalog_items WHERE revision_id=? ORDER BY item_id",
        (revision_id,),
    ).fetchall()
    type_rows = connection.execute(
        "SELECT item_id,item_type FROM catalog_item_types WHERE revision_id=? ORDER BY item_id,item_type",
        (revision_id,),
    ).fetchall()
    relationship_rows = connection.execute(
        "SELECT source_item_id,relation_type,target_kind,target_id,slot_id "
        "FROM catalog_relationships WHERE revision_id=? "
        "ORDER BY source_item_id,relation_type,target_kind,target_id,slot_id",
        (revision_id,),
    ).fetchall()
    slot_rows = connection.execute(
        "SELECT item_id,slot_id,required FROM catalog_slots WHERE revision_id=? ORDER BY item_id,slot_id",
        (revision_id,),
    ).fetchall()

    types: dict[str, list[str]] = {}
    for row in type_rows:
        types.setdefault(str(row["item_id"]), []).append(str(row["item_type"]))
    relations: dict[str, list[sqlite3.Row]] = {}
    for row in relationship_rows:
        relations.setdefault(str(row["source_item_id"]), []).append(row)
    slots: dict[str, list[SlotDefinition]] = {}
    for row in slot_rows:
        item_id = str(row["item_id"])
        slot_id = str(row["slot_id"])
        facts = relations.get(item_id, ())
        slots.setdefault(item_id, []).append(
            SlotDefinition(
                slot_id,
                bool(row["required"]),
                _targets(facts, "slot_allowed", "item", slot_id),
                _targets(facts, "slot_excluded", "item", slot_id),
            )
        )

    result: dict[str, ItemDefinition] = {}
    for row in item_rows:
        item_id = str(row["item_id"])
        facts = relations.get(item_id, ())
        result[item_id] = ItemDefinition(
            item_id,
            tuple(types.get(item_id, ())),
            _targets(facts, "category", "category"),
            tuple(slots.get(item_id, ())),
            _targets(facts, "conflict", "item"),
            _targets(facts, "conflict", "category"),
            _targets(facts, "conflict", "slot"),
        )
    return result


def _targets(
    rows: list[sqlite3.Row] | tuple[()],
    relation_type: str,
    target_kind: str,
    slot_id: str | None = None,
) -> tuple[str, ...]:
    return tuple(
        str(row["target_id"])
        for row in rows
        if row["relation_type"] == relation_type
        and row["target_kind"] == target_kind
        and (slot_id is None or row["slot_id"] == slot_id)
    )


def _preset_identity(preset: PresetDefinition) -> str:
    canonical = json.dumps(
        {
            "baseItemId": preset.base_item_id,
            "contents": [{"itemId": content.item_id, "quantity": content.count} for content in preset.contents],
            "isDefault": True,
            "presetId": preset.preset_id,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["LoadedDefaultPreset", "LoadoutPresetRepository"]
