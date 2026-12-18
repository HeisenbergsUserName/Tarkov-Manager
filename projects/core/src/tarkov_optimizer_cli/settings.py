"""Application use cases for authoritative global settings."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from tarkov_optimizer_cli.database import DatabaseManager, utc_now
from tarkov_optimizer_cli.errors import data_error, validation_error

DISABLED_ITEM_IDS_KEY = "disabled_item_ids"
LOADOUT_DISABLED_KEY = "loadout_disabled_item_ids"
BUILD_POLICIES_KEY = "webui_build_policies"
BUILD_POLICY_FIELDS = ("sights", "silencer", "magazine")


def _valid_build_policies(values: object) -> bool:
    return (
        isinstance(values, dict)
        and values.keys() == set(BUILD_POLICY_FIELDS)
        and all(v in ("auto", "require", "exclude") for v in values.values())
    )


class SettingsWriteRepository:
    """Settings table ownership boundary, usable inside a caller-owned transaction."""

    @staticmethod
    def replace_disabled_item_ids(
        connection: sqlite3.Connection,
        item_ids: tuple[str, ...],
        *,
        updated_at: str,
        key: str = DISABLED_ITEM_IDS_KEY,
    ) -> int:
        ordered = tuple(sorted(item_ids))
        if any(not isinstance(item_id, str) or not item_id for item_id in ordered) or len(ordered) != len(set(ordered)):
            raise validation_error("disabled_items_invalid", "disabled_item_ids 必须是无重复的非空字符串。")
        row = connection.execute(
            "SELECT revision FROM platform_settings WHERE key = ?",
            (key,),
        ).fetchone()
        revision = 1 if row is None else int(row[0]) + 1
        connection.execute(
            "INSERT INTO platform_settings(key, value_json, revision, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
            "revision=excluded.revision, updated_at=excluded.updated_at",
            (
                key,
                json.dumps(list(ordered), ensure_ascii=False, separators=(",", ":")),
                revision,
                updated_at,
            ),
        )
        return revision


class SettingsService:
    """The sole application writer for user-managed global settings."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def get_build_policies(self) -> dict[str, Any]:
        with self.database.read_session() as connection:
            row = connection.execute(
                "SELECT value_json, revision FROM platform_settings WHERE key = ?", (BUILD_POLICIES_KEY,)
            ).fetchone()
        if row is not None:
            try:
                values = json.loads(row[0])
            except (TypeError, ValueError):
                values = None
            if _valid_build_policies(values):
                return {"values": values, "revision": row[1]}
        return {"values": dict.fromkeys(BUILD_POLICY_FIELDS, "auto"), "revision": 0}

    def save_build_policies(self, values: dict[str, str]) -> dict[str, Any]:
        if not _valid_build_policies(values):
            raise validation_error("build_policies_invalid", "配装默认选项无效。")
        with self.database.write_session() as connection, connection:
            row = connection.execute(
                "INSERT INTO platform_settings(key, value_json, revision, updated_at) VALUES (?, ?, 1, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
                "revision=platform_settings.revision+1, updated_at=excluded.updated_at RETURNING revision",
                (BUILD_POLICIES_KEY, json.dumps(values, sort_keys=True), utc_now()),
            ).fetchone()
        return {"values": values, "revision": row[0]}

    def get_disabled_item_ids(self, *, loadout_only: bool = False) -> dict[str, Any]:
        with self.database.read_session() as connection:
            disabled, revision = self._load_disabled(
                connection, LOADOUT_DISABLED_KEY if loadout_only else DISABLED_ITEM_IDS_KEY
            )
        return {"disabledItemIds": list(disabled), "revision": revision}

    def disable_item(self, item_id: str) -> dict[str, Any]:
        return self._set_item_state((item_id,), DISABLED_ITEM_IDS_KEY, disabled=True)

    def enable_item(self, item_id: str) -> dict[str, Any]:
        return self._set_item_state((item_id,), DISABLED_ITEM_IDS_KEY, disabled=False)

    def set_loadout_items(self, item_ids: tuple[str, ...], *, disabled: bool) -> dict[str, Any]:
        return self._set_item_state(item_ids, LOADOUT_DISABLED_KEY, disabled=disabled)

    def _set_item_state(self, item_ids: tuple[str, ...], key: str, *, disabled: bool) -> dict[str, Any]:
        if not item_ids or any(not isinstance(item_id, str) or not item_id for item_id in item_ids):
            raise validation_error("item_id_invalid", "item id 必须是非空字符串。")

        with self.database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                current, revision = self._load_disabled(connection, key)
                updated = set(current)
                for item_id in item_ids:
                    if not self._active_catalog_contains(connection, item_id):
                        raise validation_error(
                            "item_not_in_active_catalog",
                            "当前 Catalog 中不存在该物品。",
                            itemId=item_id,
                        )
                    if disabled:
                        updated.add(item_id)
                    else:
                        updated.discard(item_id)
                ordered = tuple(sorted(updated))
                changed = ordered != current
                if changed:
                    revision = SettingsWriteRepository.replace_disabled_item_ids(
                        connection,
                        ordered,
                        updated_at=utc_now(),
                        key=key,
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {"disabledItemIds": list(ordered), "revision": revision, "changed": changed}

    @staticmethod
    def _active_catalog_contains(connection: sqlite3.Connection, item_id: str) -> bool:
        row = connection.execute(
            "SELECT 1 FROM catalog_revisions AS revisions "
            "JOIN catalog_items AS items ON items.revision_id = revisions.revision_id "
            "WHERE revisions.active = 1 AND items.item_id = ?",
            (item_id,),
        ).fetchone()
        return row is not None

    @staticmethod
    def _load_disabled(connection: sqlite3.Connection, key: str = DISABLED_ITEM_IDS_KEY) -> tuple[tuple[str, ...], int]:
        row = connection.execute(
            "SELECT value_json, revision FROM platform_settings WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return (), 0
        try:
            payload = json.loads(str(row[0]))
        except json.JSONDecodeError as error:
            raise data_error("disabled_items_setting_invalid", "禁用项设置无法解析。") from error
        if (
            not isinstance(payload, list)
            or any(not isinstance(value, str) or not value for value in payload)
            or len(payload) != len(set(payload))
        ):
            raise data_error("disabled_items_setting_invalid", "禁用项设置格式无效。")
        return tuple(sorted(payload)), int(row[1])
