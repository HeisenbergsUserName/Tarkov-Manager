"""Mode-isolated, immutable player profile revisions."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from tarkov_optimizer_cli.database import DatabaseManager, utc_now
from tarkov_optimizer_cli.errors import data_error, validation_error

MODES = frozenset({"pve", "pvp", "pvps"})
MAX_LEVEL = 2_147_483_647


class ProfileService:
    """The sole writer and query facade for player progression profiles."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def set_profile(
        self,
        profile_id: str,
        *,
        display_name: str,
        mode: str,
        player_level: int,
        flea_access: bool,
        edition: str | None = None,
        trader_levels: Mapping[str, int] | None = None,
        incomplete_task_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        profile_id = _stable_text(profile_id, "profileId")
        display_name = _stable_text(display_name, "displayName")
        mode = _mode(mode)
        player_level = _positive_integer(player_level, "playerLevel")
        if not isinstance(flea_access, bool):
            raise validation_error("boolean_required", "fleaAccess 必须是布尔值。", field="fleaAccess")
        edition = None if edition is None else _stable_text(edition, "edition")
        traders = _traders({} if trader_levels is None else trader_levels)
        tasks = _tasks(() if incomplete_task_ids is None else incomplete_task_ids)
        content_hash = _content_hash(mode, player_level, flea_access, edition, traders, tasks)
        revision_id = f"profile-{uuid.uuid4().hex}"
        timestamp = utc_now()
        with self.database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT INTO profile_profiles(profile_id, display_name, created_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(profile_id) DO UPDATE SET display_name=excluded.display_name",
                    (profile_id, display_name, timestamp),
                )
                connection.execute(
                    "INSERT INTO profile_revisions("
                    "revision_id, profile_id, mode, content_sha256, player_level, flea_access, edition, "
                    "created_at, active) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                    (revision_id, profile_id, mode, content_hash, player_level, int(flea_access), edition, timestamp),
                )
                connection.executemany(
                    "INSERT INTO profile_trader_levels("
                    "revision_id, profile_id, mode, trader_id, trader_level"
                    ") VALUES (?, ?, ?, ?, ?)",
                    ((revision_id, profile_id, mode, trader_id, level) for trader_id, level in traders),
                )
                connection.executemany(
                    "INSERT INTO profile_task_states(revision_id, profile_id, mode, task_id, state) "
                    "VALUES (?, ?, ?, ?, 'incomplete')",
                    ((revision_id, profile_id, mode, task_id) for task_id in tasks),
                )
                connection.execute(
                    "UPDATE profile_revisions SET active = 0 WHERE profile_id = ? AND mode = ?",
                    (profile_id, mode),
                )
                connection.execute(
                    "UPDATE profile_revisions SET active = 1 WHERE revision_id = ?",
                    (revision_id,),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {
            "profileId": profile_id,
            "displayName": display_name,
            "mode": mode,
            "revisionId": revision_id,
            "contentHash": content_hash,
            "playerLevel": player_level,
            "fleaAccess": flea_access,
            "edition": edition,
            "traderLevels": dict(traders),
            "incompleteTaskIds": list(tasks),
        }

    def show(self, profile_id: str, *, mode: str) -> dict[str, Any]:
        profile_id = _stable_text(profile_id, "profileId")
        mode = _mode(mode)
        with self.database.read_session() as connection:
            row = connection.execute(
                "SELECT p.display_name, r.revision_id, r.content_sha256, r.player_level, r.flea_access, r.edition "
                "FROM profile_profiles AS p JOIN profile_revisions AS r ON r.profile_id = p.profile_id "
                "WHERE p.profile_id = ? AND r.mode = ? AND r.active = 1",
                (profile_id, mode),
            ).fetchone()
            if row is None:
                raise data_error(
                    "profile_unavailable",
                    "该 profile 在指定 mode 下没有已发布 revision。",
                    profileId=profile_id,
                    mode=mode,
                )
            traders = _query_pairs(
                connection,
                "SELECT trader_id, trader_level FROM profile_trader_levels WHERE revision_id = ? ORDER BY trader_id",
                str(row["revision_id"]),
            )
            tasks = [
                str(item[0])
                for item in connection.execute(
                    "SELECT task_id FROM profile_task_states WHERE revision_id = ? AND state = 'incomplete' "
                    "ORDER BY task_id",
                    (str(row["revision_id"]),),
                )
            ]
        return {
            "profileId": profile_id,
            "displayName": str(row["display_name"]),
            "mode": mode,
            "revisionId": str(row["revision_id"]),
            "contentHash": str(row["content_sha256"]),
            "playerLevel": int(row["player_level"]),
            "fleaAccess": bool(row["flea_access"]),
            "edition": str(row["edition"]) if row["edition"] is not None else None,
            "traderLevels": traders,
            "incompleteTaskIds": tasks,
        }

    def list_profiles(self) -> dict[str, Any]:
        with self.database.read_session() as connection:
            rows = connection.execute(
                "SELECT p.profile_id, p.display_name, r.mode, r.revision_id "
                "FROM profile_profiles AS p LEFT JOIN profile_revisions AS r "
                "ON r.profile_id = p.profile_id AND r.active = 1 "
                "ORDER BY p.profile_id, r.mode"
            ).fetchall()
        return {
            "profiles": [
                {
                    "profileId": str(row["profile_id"]),
                    "displayName": str(row["display_name"]),
                    "mode": str(row["mode"]) if row["mode"] is not None else None,
                    "revisionId": str(row["revision_id"]) if row["revision_id"] is not None else None,
                }
                for row in rows
            ]
        }


def _stable_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise validation_error("stable_id_invalid", f"{field} 必须是非空字符串。", field=field)
    return value.strip()


def _mode(value: object) -> str:
    result = _stable_text(value, "mode")
    if result not in MODES:
        raise validation_error("mode_invalid", "mode 只允许 pve、pvp 或 pvps。", mode=result)
    return result


def _positive_integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise validation_error("integer_required", f"{field} 必须是整数。", field=field)
    if not 1 <= value <= MAX_LEVEL:
        raise validation_error("integer_out_of_range", f"{field} 超出允许范围。", field=field)
    return value


def _traders(values: Mapping[str, int]) -> tuple[tuple[str, int], ...]:
    if not isinstance(values, Mapping):
        raise validation_error("trader_levels_invalid", "traderLevels 必须是 object。")
    normalized: dict[str, int] = {}
    for raw_id, raw_level in values.items():
        trader_id = _stable_text(raw_id, "traderId")
        if trader_id in normalized:
            raise validation_error("trader_duplicate", "traderLevels 包含重复 trader id。", traderId=trader_id)
        normalized[trader_id] = _positive_integer(raw_level, "traderLevel")
    return tuple(sorted(normalized.items()))


def _tasks(values: Sequence[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise validation_error("task_ids_invalid", "incompleteTaskIds 必须是 array。")
    normalized = [_stable_text(value, "taskId") for value in values]
    if len(normalized) != len(set(normalized)):
        raise validation_error("task_duplicate", "incompleteTaskIds 包含重复 task id。")
    return tuple(sorted(normalized))


def _content_hash(
    mode: str,
    player_level: int,
    flea_access: bool,
    edition: str | None,
    traders: tuple[tuple[str, int], ...],
    tasks: tuple[str, ...],
) -> str:
    payload = {
        "mode": mode,
        "playerLevel": player_level,
        "fleaAccess": flea_access,
        "edition": edition,
        "traderLevels": dict(traders),
        "incompleteTaskIds": list(tasks),
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _query_pairs(connection: sqlite3.Connection, sql: str, revision_id: str) -> dict[str, int]:
    return {str(row[0]): int(row[1]) for row in connection.execute(sql, (revision_id,))}
