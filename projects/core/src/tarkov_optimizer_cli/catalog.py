"""Read-only Catalog queries over the currently published revision."""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Iterable
from typing import Any

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import data_error, validation_error

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


class CatalogQuery:
    """Application use case for deterministic item lookup without database writes."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def capabilities(self) -> dict[str, Any]:
        with self.database.read_session() as connection:
            return _capabilities(connection)

    def search(self, query: str, *, locale: str = "en", limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
        normalized_query = _validate_search(query, locale, limit)
        with self.database.read_session() as connection:
            revision_id = _active_revision(connection)
            capabilities = _capabilities(connection)
            texts = _texts(connection, revision_id)
            searchable = _searchable_values(connection, revision_id, texts)
            ranked = sorted(
                ((_match_rank(item_id, values, normalized_query), item_id) for item_id, values in searchable.items()),
                key=lambda value: (value[0] if value[0] is not None else 99, value[1]),
            )
            item_ids = [item_id for rank, item_id in ranked if rank is not None][:limit]
            results = [_present(item_id, texts.get(item_id, ()), locale) for item_id in item_ids]
        return {
            "catalogRevision": revision_id,
            "query": query,
            "locale": locale,
            **capabilities,
            "results": results,
        }


def _validate_search(query: str, locale: str, limit: int) -> str:
    if not isinstance(query, str) or not query.strip():
        raise validation_error("catalog_query_invalid", "Catalog 查询必须是非空字符串。")
    if not isinstance(locale, str) or not locale.strip():
        raise validation_error("catalog_locale_invalid", "Catalog locale 必须是非空字符串。")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise validation_error(
            "catalog_limit_invalid",
            f"Catalog limit 必须是 1 到 {MAX_LIMIT} 的整数。",
            minimum=1,
            maximum=MAX_LIMIT,
        )
    return _normalize(query)


def _active_revision(connection: sqlite3.Connection) -> str:
    row = connection.execute("SELECT revision_id FROM catalog_revisions WHERE active = 1").fetchone()
    if row is None:
        raise data_error("catalog_unavailable", "当前没有已发布的 Catalog revision。")
    return str(row[0])


def _capabilities(connection: sqlite3.Connection) -> dict[str, Any]:
    fts5_row = connection.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()
    fts5_available = bool(fts5_row and fts5_row[0])
    index_row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'catalog_search_fts'"
    ).fetchone()
    fts_index_available = index_row is not None
    # Migration 001 has no FTS projection. The normalized scan is explicit and
    # deterministic until a future migration owns and publishes that index.
    return {
        "searchBackend": "normalized_scan",
        "searchFallback": True,
        "fts5Available": fts5_available,
        "ftsIndexAvailable": fts_index_available,
        "fallbackReason": "fts_index_unavailable" if not fts_index_available else "fts_backend_not_published",
    }


def _texts(connection: sqlite3.Connection, revision_id: str) -> dict[str, tuple[sqlite3.Row, ...]]:
    grouped: dict[str, list[sqlite3.Row]] = {}
    rows = connection.execute(
        "SELECT item_id, locale, name, short_name, description "
        "FROM catalog_texts WHERE revision_id = ? ORDER BY item_id, locale",
        (revision_id,),
    )
    for row in rows:
        grouped.setdefault(str(row["item_id"]), []).append(row)
    return {item_id: tuple(values) for item_id, values in grouped.items()}


def _searchable_values(
    connection: sqlite3.Connection,
    revision_id: str,
    texts: dict[str, tuple[sqlite3.Row, ...]],
) -> dict[str, set[str]]:
    values: dict[str, set[str]] = {
        str(row[0]): set()
        for row in connection.execute("SELECT item_id FROM catalog_items WHERE revision_id = ?", (revision_id,))
    }
    for item_id, rows in texts.items():
        for row in rows:
            values[item_id].add(_normalize(str(row["name"])))
            if row["short_name"]:
                values[item_id].add(_normalize(str(row["short_name"])))
    aliases = connection.execute(
        "SELECT item_id, alias FROM catalog_aliases WHERE revision_id = ? ORDER BY item_id, locale, normalized_alias",
        (revision_id,),
    )
    for row in aliases:
        values[str(row["item_id"])].add(_normalize(str(row["alias"])))
    return values


def _match_rank(item_id: str, values: Iterable[str], query: str) -> int | None:
    normalized_id = _normalize(item_id)
    value_set = set(values)
    if normalized_id == query:
        return 0
    if query in value_set:
        return 1
    if normalized_id.startswith(query):
        return 2
    if any(value.startswith(query) for value in value_set):
        return 3
    if query in normalized_id:
        return 4
    if any(query in value for value in value_set):
        return 5
    return None


def _present(item_id: str, rows: tuple[sqlite3.Row, ...], locale: str) -> dict[str, Any]:
    selected = next((row for row in rows if row["locale"] == locale), None)
    selected = selected or next((row for row in rows if row["locale"] == "und"), None)
    selected = selected or (rows[0] if rows else None)
    return {
        "itemId": item_id,
        "locale": str(selected["locale"]) if selected is not None else None,
        "name": str(selected["name"]) if selected is not None else None,
        "shortName": str(selected["short_name"])
        if selected is not None and selected["short_name"] is not None
        else None,
        "description": str(selected["description"])
        if selected is not None and selected["description"] is not None
        else None,
    }


def _normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())
