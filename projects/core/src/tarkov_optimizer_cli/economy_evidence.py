"""Read-only projections for published fee and price-history evidence."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final, Literal, cast

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import data_error, validation_error

type GameMode = Literal["pve", "pvp", "pvps"]
type EvidenceSource = Literal["flea", "trader_cash", "barter"]

_MODES: Final = frozenset(("pve", "pvp", "pvps"))
_SOURCES: Final = frozenset(("flea", "trader_cash", "barter"))
_REQUIRED_TABLES: Final = frozenset(
    {
        "catalog_revisions",
        "catalog_items",
        "economy_generations",
        "economy_fees",
        "economy_price_history",
        "economy_trader_sell_offers",
    }
)


@dataclass(frozen=True, slots=True)
class PublishedFeeEvidence:
    fee_id: str
    item_id: str
    count: int
    require_all: bool
    base_price_rub: int | None
    sell_price_rub: int | None
    fee_rub: int | None
    missing_reason: str | None
    formula_version: int


@dataclass(frozen=True, slots=True)
class PublishedPriceHistoryPoint:
    item_id: str
    source: EvidenceSource
    observed_at: str
    unit_price_rub: int | None
    missing_reason: str | None
    offer_count: int | None


@dataclass(frozen=True, slots=True)
class PublishedTraderSellOffer:
    offer_id: str
    item_id: str
    trader_id: str
    price_rub: int | None
    original_price: int | None
    currency: str
    legal: bool
    missing_reason: str | None
    unavailable_reason: str | None


type HistoryReader = Callable[[str, str, str | None], tuple[PublishedPriceHistoryPoint, ...]]


@dataclass(frozen=True, slots=True)
class PublishedEconomyEvidence:
    generation_id: str
    catalog_revision_id: str
    mode: GameMode
    source_fetched_at: str
    fees: tuple[PublishedFeeEvidence, ...]
    price_history: tuple[PublishedPriceHistoryPoint, ...]
    trader_sell_offers: tuple[PublishedTraderSellOffer, ...]
    history_reader: HistoryReader | None = field(default=None, compare=False, repr=False)

    def item_history(self, key: str, since: str | None = None) -> tuple[PublishedPriceHistoryPoint, ...]:
        if self.history_reader is not None:
            return self.history_reader(self.mode, key, since)
        return tuple(row for row in self.price_history if row.item_id == key)


def catalog_base_prices(connection: sqlite3.Connection, revision_id: str, item_id: str | None = None) -> dict[str, int]:
    """Read only positive integral base prices from the frozen catalog revision."""
    sql = (
        "SELECT item_id, json_extract(raw_json, '$.basePrice') AS price FROM catalog_items "
        "WHERE revision_id=? AND json_type(raw_json, '$.basePrice')='integer'"
    )
    params = (revision_id,) if item_id is None else (revision_id, item_id)
    if item_id is not None:
        sql += " AND item_id=?"
    return {str(key): price for key, price in connection.execute(sql, params) if price > 0}


class EconomyEvidenceRepository:
    """Load fee/history rows from one already-published active generation."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def load_active(self, mode: str, *, item_id: str | None = None) -> PublishedEconomyEvidence:
        checked_mode = _mode(mode)
        checked_item = _optional_id(item_id, "item_id")
        with self.database.read_session() as connection:
            _require_tables(connection)
            generation = _active_generation(connection, checked_mode)
            generation_id = _text(generation["generation_id"], "generation_id")
            catalog_revision = _text(generation["catalog_revision_id"], "catalog_revision_id")
            _require_catalog(connection, catalog_revision)
            if checked_item is not None:
                _require_item(connection, catalog_revision, checked_item)
            fees = _load_fees(connection, generation_id, checked_mode, catalog_revision, checked_item)
            history = _load_history(connection, generation_id, checked_mode, catalog_revision, checked_item)
            trader_sells = _load_trader_sells(
                connection,
                generation_id,
                checked_mode,
                catalog_revision,
                checked_item,
            )
        return PublishedEconomyEvidence(
            generation_id,
            catalog_revision,
            checked_mode,
            _utc_text(generation["source_fetched_at"], "source_fetched_at"),
            fees,
            history,
            trader_sells,
            self.database.history_reader,
        )


def _load_fees(
    connection: sqlite3.Connection,
    generation_id: str,
    mode: GameMode,
    catalog_revision: str,
    item_id: str | None,
) -> tuple[PublishedFeeEvidence, ...]:
    where_item = " AND item_id = ?" if item_id is not None else ""
    parameters: tuple[object, ...] = (generation_id,) if item_id is None else (generation_id, item_id)
    rows = connection.execute(
        "SELECT mode, catalog_revision_id, fee_id, item_id, count, require_all, base_price_rub, "
        "sell_price_rub, fee_rub, missing_reason, formula_version FROM economy_fees "
        f"WHERE generation_id = ?{where_item} ORDER BY item_id, fee_id",
        parameters,
    ).fetchall()
    results: list[PublishedFeeEvidence] = []
    for row in rows:
        _scope(row, mode, catalog_revision)
        fee, reason = _value_or_missing(row["fee_rub"], row["missing_reason"], "fee_rub")
        results.append(
            PublishedFeeEvidence(
                _text(row["fee_id"], "fee_id"),
                _text(row["item_id"], "item_id"),
                _positive_int(row["count"], "count"),
                _bool_int(row["require_all"], "require_all"),
                _optional_nonnegative_int(row["base_price_rub"], "base_price_rub"),
                _optional_nonnegative_int(row["sell_price_rub"], "sell_price_rub"),
                fee,
                reason,
                _positive_int(row["formula_version"], "formula_version"),
            )
        )
    return tuple(results)


def _load_history(
    connection: sqlite3.Connection,
    generation_id: str,
    mode: GameMode,
    catalog_revision: str,
    item_id: str | None,
) -> tuple[PublishedPriceHistoryPoint, ...]:
    where_item = " AND item_id = ?" if item_id is not None else ""
    parameters: tuple[object, ...] = (generation_id,) if item_id is None else (generation_id, item_id)
    rows = connection.execute(
        "SELECT mode, catalog_revision_id, item_id, source, observed_at, unit_price_rub, "
        "missing_reason, offer_count FROM economy_price_history "
        f"WHERE generation_id = ?{where_item} ORDER BY item_id, source, observed_at",
        parameters,
    ).fetchall()
    results: list[PublishedPriceHistoryPoint] = []
    for row in rows:
        _scope(row, mode, catalog_revision)
        source = _text(row["source"], "source")
        if source not in _SOURCES:
            raise data_error("economy_source_invalid", "数据库中的 Economy source 不受支持。", source=source)
        price, reason = _value_or_missing(row["unit_price_rub"], row["missing_reason"], "unit_price_rub")
        results.append(
            PublishedPriceHistoryPoint(
                _text(row["item_id"], "item_id"),
                cast(EvidenceSource, source),
                _utc_text(row["observed_at"], "observed_at"),
                price,
                reason,
                _optional_nonnegative_int(row["offer_count"], "offer_count"),
            )
        )
    return tuple(results)


def _load_trader_sells(
    connection: sqlite3.Connection,
    generation_id: str,
    mode: GameMode,
    catalog_revision: str,
    item_id: str | None,
) -> tuple[PublishedTraderSellOffer, ...]:
    where_item = " AND item_id = ?" if item_id is not None else ""
    parameters: tuple[object, ...] = (generation_id,) if item_id is None else (generation_id, item_id)
    rows = connection.execute(
        "SELECT mode, catalog_revision_id, offer_id, item_id, trader_id, price_rub, "
        "original_price, currency, legal, missing_reason, unavailable_reason FROM economy_trader_sell_offers "
        f"WHERE generation_id = ?{where_item} ORDER BY item_id, offer_id",
        parameters,
    ).fetchall()
    results: list[PublishedTraderSellOffer] = []
    for row in rows:
        _scope(row, mode, catalog_revision)
        price, reason = _value_or_missing(row["price_rub"], row["missing_reason"], "price_rub")
        legal = _bool_int(row["legal"], "legal")
        if legal:
            if row["unavailable_reason"] is not None:
                raise data_error(
                    "economy_availability_conflict",
                    "legal trader sell offer 包含 unavailable reason。",
                )
            unavailable_reason = None
        else:
            unavailable_reason = _text(row["unavailable_reason"], "unavailable_reason")
        results.append(
            PublishedTraderSellOffer(
                _text(row["offer_id"], "offer_id"),
                _text(row["item_id"], "item_id"),
                _text(row["trader_id"], "trader_id"),
                price,
                _optional_nonnegative_int(row["original_price"], "original_price"),
                _text(row["currency"], "currency"),
                legal,
                reason,
                unavailable_reason,
            )
        )
    return tuple(results)


def _require_tables(connection: sqlite3.Connection) -> None:
    existing = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ("
            + ",".join("?" for _ in _REQUIRED_TABLES)
            + ")",
            tuple(sorted(_REQUIRED_TABLES)),
        )
    }
    missing = sorted(_REQUIRED_TABLES - existing)
    if missing:
        raise data_error("economy_evidence_schema_incomplete", "手续费/历史证据表不完整。", missingTables=missing)


def _active_generation(connection: sqlite3.Connection, mode: GameMode) -> sqlite3.Row:
    rows = connection.execute(
        "SELECT generation_id, catalog_revision_id, source_fetched_at FROM economy_generations "
        "WHERE mode = ? AND active = 1 ORDER BY generation_id",
        (mode,),
    ).fetchall()
    if len(rows) != 1:
        raise data_error("economy_generation_missing", "该模式没有唯一 active Economy generation。", mode=mode)
    return cast(sqlite3.Row, rows[0])


def _require_catalog(connection: sqlite3.Connection, revision_id: str) -> None:
    row = connection.execute(
        "SELECT m2_eligible FROM catalog_revisions WHERE revision_id = ?",
        (revision_id,),
    ).fetchone()
    if row is None or int(row[0]) != 1:
        raise data_error("economy_catalog_ineligible", "Economy generation 的 Catalog 不可用于 M2。")


def _require_item(connection: sqlite3.Connection, revision_id: str, item_id: str) -> None:
    row = connection.execute(
        "SELECT 1 FROM catalog_items WHERE revision_id = ? AND item_id = ?",
        (revision_id, item_id),
    ).fetchone()
    if row is None:
        raise data_error("economy_item_missing", "Catalog 中不存在请求的 item。", itemId=item_id)


def _scope(row: sqlite3.Row, mode: GameMode, catalog_revision: str) -> None:
    if str(row["mode"]) != mode or str(row["catalog_revision_id"]) != catalog_revision:
        raise data_error("economy_scope_mismatch", "Economy 证据跨越了 mode 或 Catalog revision。")


def _value_or_missing(value: object, reason: object, field: str) -> tuple[int | None, str | None]:
    if value is None:
        return None, _text(reason, "missing_reason")
    if reason is not None:
        raise data_error("economy_value_conflict", "数据库值与 missing reason 同时存在。", field=field)
    return _nonnegative_int(value, field), None


def _mode(value: str) -> GameMode:
    if value not in _MODES:
        raise validation_error("mode_invalid", "mode 只允许 pve、pvp 或 pvps。", mode=value)
    return cast(GameMode, value)


def _optional_id(value: str | None, field: str) -> str | None:
    return None if value is None else _stable_id(value, field)


def _stable_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise validation_error("stable_id_invalid", f"{field} 必须是非空且无首尾空白的字符串。", field=field)
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise data_error("economy_text_invalid", "数据库中的 Economy 文本无效。", field=field)
    return value


def _utc_text(value: object, field: str) -> str:
    text = _text(value, field)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise data_error("economy_time_invalid", "数据库中的 Economy 时间无效。", field=field) from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise data_error("economy_time_invalid", "数据库中的 Economy 时间必须为 UTC。", field=field)
    return parsed.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _positive_int(value: object, field: str) -> int:
    number = _nonnegative_int(value, field)
    if number == 0:
        raise data_error("economy_integer_invalid", "数据库中的 Economy 数值必须为正整数。", field=field)
    return number


def _optional_nonnegative_int(value: object, field: str) -> int | None:
    return None if value is None else _nonnegative_int(value, field)


def _nonnegative_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise data_error("economy_integer_invalid", "数据库中的 Economy 数值必须为非负整数。", field=field)
    return value


def _bool_int(value: object, field: str) -> bool:
    number = _nonnegative_int(value, field)
    if number not in (0, 1):
        raise data_error("economy_boolean_invalid", "数据库中的布尔整数必须为 0 或 1。", field=field)
    return bool(number)
