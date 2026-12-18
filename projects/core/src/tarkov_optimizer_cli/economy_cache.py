"""Versioned, bounded SQLite cache for frozen Economy route results."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final, cast

from tarkov_optimizer_cli.database import DatabaseManager, utc_now
from tarkov_optimizer_cli.economy import HARD_MAX_DEPTH
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import data_error, validation_error

_SOURCE_POLICIES: Final = frozenset(("mixed", "flea", "trader"))
_AVAILABILITY_MODES: Final = frozenset(("player", "ignore_unlocks"))
_MAX_QUANTITY: Final = 10_000


@dataclass(frozen=True, slots=True)
class RouteCacheKey:
    """Complete numeric identity; presentation locale and format are absent by design."""

    context: ComputationContext
    item_id: str
    quantity: int
    source_policy: str
    availability_mode: str
    max_depth: int

    def __post_init__(self) -> None:
        _stable_text(self.item_id, "item_id")
        _bounded_integer(self.quantity, "quantity", minimum=1, maximum=_MAX_QUANTITY)
        if self.source_policy not in _SOURCE_POLICIES:
            raise validation_error(
                "source_policy_invalid",
                "source_policy 只允许 mixed、flea 或 trader。",
                sourcePolicy=self.source_policy,
            )
        if self.availability_mode not in _AVAILABILITY_MODES:
            raise validation_error(
                "availability_mode_invalid",
                "availability_mode 只允许 player 或 ignore_unlocks。",
                availabilityMode=self.availability_mode,
            )
        _bounded_integer(self.max_depth, "max_depth", minimum=0, maximum=HARD_MAX_DEPTH)

    @property
    def parameters_json(self) -> str:
        return _canonical_json(dict(self.context.parameters))

    @property
    def parameters_identity(self) -> str:
        return _sha256_text(self.parameters_json)

    def as_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": self.context.schema_version,
            "mode": self.context.mode,
            "catalogRevision": self.context.catalog_revision,
            "economyGeneration": self.context.economy_generation,
            "profileRevision": self.context.profile_revision,
            "rulesVersion": self.context.rules_version,
            "computationContextIdentity": self.context.identity,
            "parametersIdentity": self.parameters_identity,
            "itemId": self.item_id,
            "quantity": self.quantity,
            "sourcePolicy": self.source_policy,
            "availabilityMode": self.availability_mode,
            "maxDepth": self.max_depth,
        }

    @property
    def identity(self) -> str:
        return _sha256_text(_canonical_json(self.as_dict()))


@dataclass(frozen=True, slots=True)
class CachedRoute:
    cache_key: str
    result_json: str
    result_sha256: str
    created_at: str
    accessed_at: str

    @property
    def result(self) -> dict[str, object]:
        value = json.loads(self.result_json)
        if not isinstance(value, dict):  # pragma: no cover - repository validates this before construction
            raise RuntimeError("cached route result is not an object")
        return cast(dict[str, object], value)


class EconomyRouteCacheRepository:
    """The only writer for the rebuildable ``economy_routes`` table."""

    def __init__(
        self,
        database: DatabaseManager,
        *,
        max_entries: int = 512,
        clock: Callable[[], str] = utc_now,
    ) -> None:
        self.database = database
        self.max_entries = _bounded_integer(max_entries, "max_entries", minimum=1, maximum=1_000_000)
        self._clock = clock

    def get(self, key: RouteCacheKey) -> CachedRoute | None:
        """Read an exact frozen context, including an explicitly selected old generation."""

        return self._get(key, active_only=False)

    def get_active(self, key: RouteCacheKey) -> CachedRoute | None:
        """Read only if the key's Economy generation is still active for its mode."""

        return self._get(key, active_only=True)

    def put(self, key: RouteCacheKey, result: Mapping[str, object]) -> CachedRoute:
        result_json = _canonical_json(dict(result))
        result_sha256 = _sha256_text(result_json)
        now = _stable_text(self._clock(), "clock")
        with self.database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT * FROM economy_routes WHERE cache_key = ?",
                    (key.identity,),
                ).fetchone()
                if existing is not None:
                    cached = _decode_row(existing, key)
                    if cached is not None:
                        if cached.result_sha256 != result_sha256:
                            raise data_error(
                                "route_cache_conflict",
                                "同一计算身份已保存不同结果；拒绝改写冻结缓存。",
                                cacheKey=key.identity,
                            )
                        connection.execute(
                            "UPDATE economy_routes SET accessed_at = ? WHERE cache_key = ?",
                            (now, key.identity),
                        )
                        connection.commit()
                        return CachedRoute(
                            cached.cache_key,
                            cached.result_json,
                            cached.result_sha256,
                            cached.created_at,
                            now,
                        )
                    connection.execute("DELETE FROM economy_routes WHERE cache_key = ?", (key.identity,))
                connection.execute(
                    "INSERT INTO economy_routes("
                    "cache_key, schema_version, mode, catalog_revision_id, economy_generation_id, "
                    "profile_revision_id, rules_version, computation_context_identity, parameters_json, "
                    "parameters_identity, item_id, quantity, source_policy, availability_mode, max_depth, "
                    "result_json, result_sha256, created_at, accessed_at"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        key.identity,
                        key.context.schema_version,
                        key.context.mode,
                        key.context.catalog_revision,
                        key.context.economy_generation,
                        key.context.profile_revision,
                        key.context.rules_version,
                        key.context.identity,
                        key.parameters_json,
                        key.parameters_identity,
                        key.item_id,
                        key.quantity,
                        key.source_policy,
                        key.availability_mode,
                        key.max_depth,
                        result_json,
                        result_sha256,
                        now,
                        now,
                    ),
                )
                self._evict(connection)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return CachedRoute(key.identity, result_json, result_sha256, now, now)

    def _get(self, key: RouteCacheKey, *, active_only: bool) -> CachedRoute | None:
        now = _stable_text(self._clock(), "clock")
        with self.database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM economy_routes WHERE cache_key = ?",
                    (key.identity,),
                ).fetchone()
                if row is None or (active_only and not _generation_is_active(connection, key)):
                    connection.commit()
                    return None
                cached = _decode_row(row, key)
                if cached is None:
                    connection.execute("DELETE FROM economy_routes WHERE cache_key = ?", (key.identity,))
                    connection.commit()
                    return None
                connection.execute(
                    "UPDATE economy_routes SET accessed_at = ? WHERE cache_key = ?",
                    (now, key.identity),
                )
                connection.commit()
                return CachedRoute(
                    cached.cache_key,
                    cached.result_json,
                    cached.result_sha256,
                    cached.created_at,
                    now,
                )
            except BaseException:
                connection.rollback()
                raise

    def _evict(self, connection: sqlite3.Connection) -> None:
        excess = int(connection.execute("SELECT COUNT(*) FROM economy_routes").fetchone()[0]) - self.max_entries
        if excess <= 0:
            return
        connection.execute(
            "DELETE FROM economy_routes WHERE cache_key IN ("
            "SELECT cache_key FROM economy_routes "
            "ORDER BY accessed_at, created_at, cache_key LIMIT ?)",
            (excess,),
        )


def _generation_is_active(connection: sqlite3.Connection, key: RouteCacheKey) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM economy_generations "
            "WHERE generation_id = ? AND mode = ? AND catalog_revision_id = ? AND active = 1",
            (key.context.economy_generation, key.context.mode, key.context.catalog_revision),
        ).fetchone()
        is not None
    )


def _decode_row(row: sqlite3.Row, key: RouteCacheKey) -> CachedRoute | None:
    expected = {
        "cache_key": key.identity,
        "schema_version": key.context.schema_version,
        "mode": key.context.mode,
        "catalog_revision_id": key.context.catalog_revision,
        "economy_generation_id": key.context.economy_generation,
        "profile_revision_id": key.context.profile_revision,
        "rules_version": key.context.rules_version,
        "computation_context_identity": key.context.identity,
        "parameters_json": key.parameters_json,
        "parameters_identity": key.parameters_identity,
        "item_id": key.item_id,
        "quantity": key.quantity,
        "source_policy": key.source_policy,
        "availability_mode": key.availability_mode,
        "max_depth": key.max_depth,
    }
    if any(row[column] != value for column, value in expected.items()):
        return None
    result_json = row["result_json"]
    result_sha256 = row["result_sha256"]
    if not isinstance(result_json, str) or not isinstance(result_sha256, str):
        return None
    try:
        decoded = json.loads(result_json)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(decoded, dict) or _canonical_json(decoded) != result_json:
        return None
    if _sha256_text(result_json) != result_sha256:
        return None
    created_at = row["created_at"]
    accessed_at = row["accessed_at"]
    if not isinstance(created_at, str) or not created_at.strip():
        return None
    if not isinstance(accessed_at, str) or not accessed_at.strip():
        return None
    return CachedRoute(key.identity, result_json, result_sha256, created_at, accessed_at)


def _canonical_json(value: object) -> str:
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise validation_error("route_cache_json_invalid", "路线缓存只接受可确定编码的 JSON。") from error
    return encoded


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _stable_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise validation_error("route_cache_identity_invalid", f"{field} 必须是非空且已去空白的字符串。", field=field)
    return value


def _bounded_integer(value: object, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise validation_error(
            "route_cache_integer_invalid",
            f"{field} 必须是 {minimum} 到 {maximum} 的整数。",
            field=field,
        )
    return value
