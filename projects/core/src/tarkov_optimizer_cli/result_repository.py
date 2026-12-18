"""Platform-owned immutable result index facade.

Domain repositories keep ownership of their detailed tables, but must publish
their routing row through this facade while sharing the caller's transaction.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import data_error, validation_error


@dataclass(frozen=True, slots=True)
class PlatformResultDraft:
    result_id: str
    module: str
    schema_version: int
    parent_result_id: str | None
    payload: Mapping[str, object]
    created_at: str


@dataclass(frozen=True, slots=True)
class PlatformResultIndex:
    result_id: str
    module: str
    schema_version: int
    parent_result_id: str | None
    payload: Mapping[str, object]
    created_at: str


class ResultRepository:
    """Sole writer facade and generic reader for ``platform_results``."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    @staticmethod
    def publish(connection: sqlite3.Connection, draft: PlatformResultDraft) -> None:
        """Insert one routing index inside an application-owned transaction."""
        normalized = _normalize(draft)
        connection.execute(
            "INSERT INTO platform_results(result_id,module,schema_version,parent_result_id,payload_json,created_at) "
            "VALUES (?,?,?,?,?,?)",
            (
                normalized.result_id,
                normalized.module,
                normalized.schema_version,
                normalized.parent_result_id,
                _canonical_json(dict(normalized.payload)),
                normalized.created_at,
            ),
        )

    def get(self, result_id: str) -> PlatformResultIndex | None:
        checked_id = _hash_id(result_id, "result_id")
        with self.database.read_session() as connection:
            row = connection.execute(
                "SELECT result_id,module,schema_version,parent_result_id,payload_json,created_at "
                "FROM platform_results WHERE result_id=?",
                (checked_id,),
            ).fetchone()
        return None if row is None else _decode(row)

    def list(self, *, module: str | None = None, limit: int = 100) -> tuple[PlatformResultIndex, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise validation_error("result_limit_invalid", "result list 的 limit 必须在 1 到 1000 之间。")
        parameters: tuple[object, ...]
        if module is None:
            query = (
                "SELECT result_id,module,schema_version,parent_result_id,payload_json,created_at "
                "FROM platform_results "
                "ORDER BY created_at DESC,result_id LIMIT ?"
            )
            parameters = (limit,)
        else:
            checked_module = _stable(module, "module")
            query = (
                "SELECT result_id,module,schema_version,parent_result_id,payload_json,created_at "
                "FROM platform_results WHERE module=? ORDER BY created_at DESC,result_id LIMIT ?"
            )
            parameters = (checked_module, limit)
        with self.database.read_session() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return tuple(_decode(row) for row in rows)


def _normalize(draft: PlatformResultDraft) -> PlatformResultDraft:
    if not isinstance(draft, PlatformResultDraft):
        raise validation_error("platform_result_invalid", "通用结果索引输入类型无效。")
    result_id = _hash_id(draft.result_id, "result_id")
    parent_result_id = (
        _hash_id(draft.parent_result_id, "parent_result_id") if draft.parent_result_id is not None else None
    )
    if parent_result_id == result_id:
        raise validation_error("platform_result_parent_invalid", "结果不能把自身作为父结果。")
    module = _stable(draft.module, "module")
    if isinstance(draft.schema_version, bool) or not isinstance(draft.schema_version, int) or draft.schema_version < 1:
        raise validation_error("platform_result_schema_invalid", "结果 schema version 必须是正整数。")
    if not isinstance(draft.payload, Mapping):
        raise validation_error("platform_result_payload_invalid", "通用结果 payload 必须是 object。")
    payload = _json_object(draft.payload)
    created_at = _stable(draft.created_at, "created_at")
    return PlatformResultDraft(result_id, module, draft.schema_version, parent_result_id, payload, created_at)


def _decode(row: sqlite3.Row) -> PlatformResultIndex:
    raw_payload = row["payload_json"]
    if not isinstance(raw_payload, str):
        raise data_error("platform_result_corrupt", "通用结果索引 payload 已损坏。")
    try:
        payload = json.loads(raw_payload)
    except (TypeError, json.JSONDecodeError) as error:
        raise data_error("platform_result_corrupt", "通用结果索引 payload 已损坏。") from error
    if not isinstance(payload, dict) or _canonical_json(payload) != raw_payload:
        raise data_error("platform_result_corrupt", "通用结果索引 payload 不是 object。")
    result_id = _hash_id(str(row["result_id"]), "result_id")
    parent_result_id = (
        _hash_id(str(row["parent_result_id"]), "parent_result_id") if row["parent_result_id"] is not None else None
    )
    if parent_result_id == result_id:
        raise data_error("platform_result_corrupt", "通用结果索引不能引用自身为父结果。")
    schema_version = int(row["schema_version"])
    if schema_version < 1:
        raise data_error("platform_result_corrupt", "通用结果索引 schema version 无效。")
    return PlatformResultIndex(
        result_id,
        _stable(str(row["module"]), "module"),
        schema_version,
        parent_result_id,
        cast(Mapping[str, object], _freeze_json(payload)),
        _stable(str(row["created_at"]), "created_at"),
    )


def _json_object(value: Mapping[str, object]) -> Mapping[str, object]:
    try:
        encoded = _canonical_json(value)
        decoded = json.loads(encoded)
    except (TypeError, ValueError) as error:
        raise validation_error("platform_result_payload_invalid", "通用结果 payload 必须可编码为 JSON。") from error
    if not isinstance(decoded, dict):  # pragma: no cover - Mapping always encodes as an object
        raise validation_error("platform_result_payload_invalid", "通用结果 payload 必须是 object。")
    return MappingProxyType(decoded)


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _freeze_json(value: object) -> object:
    if isinstance(value, dict):
        return MappingProxyType({str(key): _freeze_json(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_json(child) for child in value)
    return value


def _hash_id(value: object, field: str) -> str:
    checked = _stable(value, field)
    if len(checked) != 64 or any(character not in "0123456789abcdef" for character in checked):
        raise validation_error("platform_result_hash_invalid", f"{field} 必须是小写 SHA-256。")
    return checked


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise validation_error("platform_result_text_invalid", f"{field} 必须是非空且无首尾空格的文本。")
    return value


__all__ = ["PlatformResultDraft", "PlatformResultIndex", "ResultRepository"]
