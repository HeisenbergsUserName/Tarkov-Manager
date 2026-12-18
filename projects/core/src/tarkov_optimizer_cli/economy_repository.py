"""Read-only bridge from a published Economy generation to the pure domain graph."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, cast

from tarkov_optimizer_cli.acquisition_pricing import PriceMode, select_flea_price
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy import (
    BarterOffer,
    BarterRequirement,
    EconomyGraph,
    FleaQuote,
    GameMode,
    PlayerProfile,
    TraderCashOffer,
)
from tarkov_optimizer_cli.errors import AppError, data_error, validation_error

_MODES: Final = frozenset(("pve", "pvp", "pvps"))
_REQUIRED_TABLES: Final = frozenset(
    {
        "catalog_revisions",
        "catalog_items",
        "economy_generations",
        "economy_quotes",
        "economy_barters",
        "economy_barter_inputs",
        "profile_revisions",
        "profile_trader_levels",
        "profile_task_states",
        "platform_settings",
    }
)
type ContextScalar = str | int | bool | None


@dataclass(frozen=True, slots=True)
class ComputationContext:
    """Numeric identity. Presentation choices such as locale never enter it."""

    schema_version: int
    mode: GameMode
    catalog_revision: str
    economy_generation: str
    profile_revision: str | None
    rules_version: str
    parameters: tuple[tuple[str, ContextScalar], ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": self.schema_version,
            "mode": self.mode,
            "catalogRevision": self.catalog_revision,
            "economyGeneration": self.economy_generation,
            "profileRevision": self.profile_revision,
            "rulesVersion": self.rules_version,
            "parameters": dict(self.parameters),
        }

    @property
    def identity(self) -> str:
        canonical = json.dumps(self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class LoadedEconomy:
    graph: EconomyGraph
    context: ComputationContext
    profile: PlayerProfile | None
    source_fetched_at: str


class EconomyRepository:
    """Load exactly one active, mode-scoped generation without writing SQLite."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def load_active(
        self,
        mode: str,
        *,
        profile_revision_id: str | None = None,
        profile_id: str | None = None,
        rules_version: str = "acquisition-v1",
        parameters: Mapping[str, ContextScalar] | None = None,
    ) -> LoadedEconomy:
        checked_mode = _mode(mode)
        if profile_revision_id is not None and profile_id is not None:
            raise validation_error(
                "profile_selector_conflict",
                "profile_revision_id 与 profile_id 只能指定一个。",
            )
        checked_rules = _stable_text(rules_version, "rules_version")
        checked_parameters = _parameters(parameters)
        raw_price_mode = dict(checked_parameters).get("priceMode", "smart")
        if raw_price_mode not in {"smart", "composite", "avg24h", "last_low"}:
            raise validation_error("price_mode_invalid", "priceMode 不受支持。", priceMode=raw_price_mode)
        price_mode = cast(PriceMode, raw_price_mode)
        if any(key == "disabledItemsRevision" for key, _ in checked_parameters):
            raise validation_error(
                "context_parameter_reserved",
                "disabledItemsRevision 由全局设置快照决定，不能由调用者提供。",
            )
        with self.database.read_session() as connection:
            _require_tables(connection)
            generation = _active_generation(connection, checked_mode)
            generation_id = str(generation["generation_id"])
            catalog_revision = str(generation["catalog_revision_id"])
            _require_catalog(connection, catalog_revision)
            item_ids = _catalog_item_ids(connection, catalog_revision)
            disabled_item_ids, disabled_revision = _disabled_items(connection, item_ids)
            graph = EconomyGraph(
                checked_mode,
                flea_quotes=_load_flea_quotes(
                    connection, generation_id, checked_mode, catalog_revision, item_ids, price_mode
                ),
                trader_cash_offers=_load_trader_offers(
                    connection, generation_id, checked_mode, catalog_revision, item_ids
                ),
                barters=()
                if dict(checked_parameters).get("maxDepth") == 0
                else _load_barters(connection, generation_id, checked_mode, catalog_revision, item_ids),
                disabled_item_ids=disabled_item_ids,
            )
            profile_revision, profile = _load_profile(
                connection,
                checked_mode,
                profile_revision_id=profile_revision_id,
                profile_id=profile_id,
            )
            schema_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        context = ComputationContext(
            schema_version=schema_version,
            mode=checked_mode,
            catalog_revision=catalog_revision,
            economy_generation=generation_id,
            profile_revision=profile_revision,
            rules_version=checked_rules,
            parameters=tuple(sorted((*checked_parameters, ("disabledItemsRevision", disabled_revision)))),
        )
        return LoadedEconomy(graph, context, profile, str(generation["source_fetched_at"]))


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
        raise data_error("economy_schema_incomplete", "Economy 读取所需数据库表不完整。", missingTables=missing)


def _active_generation(connection: sqlite3.Connection, mode: GameMode) -> sqlite3.Row:
    rows = connection.execute(
        "SELECT generation_id, catalog_revision_id, mode, source_fetched_at "
        "FROM economy_generations WHERE mode = ? AND active = 1 ORDER BY generation_id",
        (mode,),
    ).fetchall()
    if len(rows) != 1:
        code = "economy_generation_missing" if not rows else "economy_generation_ambiguous"
        raise data_error(code, "该模式没有唯一的 active Economy generation。", mode=mode, count=len(rows))
    return cast(sqlite3.Row, rows[0])


def _require_catalog(connection: sqlite3.Connection, revision_id: str) -> None:
    rows = connection.execute(
        "SELECT revision_id, m2_eligible FROM catalog_revisions WHERE revision_id = ?",
        (revision_id,),
    ).fetchall()
    if len(rows) != 1:
        raise data_error(
            "economy_catalog_missing",
            "active Economy generation 引用的 Catalog revision 不存在。",
            catalogRevision=revision_id,
        )
    if int(rows[0]["m2_eligible"]) != 1:
        raise data_error(
            "economy_catalog_ineligible",
            "active Economy generation 引用的 Catalog revision 不符合 M2 数值计算要求。",
            catalogRevision=revision_id,
        )


def _catalog_item_ids(connection: sqlite3.Connection, revision_id: str) -> frozenset[str]:
    return frozenset(
        str(row[0])
        for row in connection.execute(
            "SELECT item_id FROM catalog_items WHERE revision_id = ? ORDER BY item_id",
            (revision_id,),
        )
    )


def _disabled_items(
    connection: sqlite3.Connection,
    catalog_item_ids: frozenset[str],
) -> tuple[frozenset[str], int]:
    rows = connection.execute(
        "SELECT value_json, revision FROM platform_settings WHERE key = 'disabled_item_ids'",
    ).fetchall()
    if not rows:
        return frozenset(), 0
    if len(rows) != 1 or not isinstance(rows[0]["value_json"], str):
        raise data_error("disabled_items_setting_invalid", "全局禁用项设置格式无效。")
    try:
        decoded = json.loads(rows[0]["value_json"])
    except json.JSONDecodeError as error:
        raise data_error("disabled_items_setting_invalid", "全局禁用项设置无法解析。") from error
    if (
        not isinstance(decoded, list)
        or any(not isinstance(item_id, str) or not item_id.strip() for item_id in decoded)
        or len(decoded) != len(set(decoded))
    ):
        raise data_error("disabled_items_setting_invalid", "全局禁用项设置格式无效。")
    disabled = frozenset(decoded)
    unknown = sorted(disabled - catalog_item_ids)
    if unknown:
        raise data_error(
            "disabled_item_orphan",
            "全局禁用项不属于当前 Catalog revision。",
            itemIds=unknown[:20],
            total=len(unknown),
        )
    revision = _required_int(rows[0]["revision"], "disabled_items_revision")
    if revision < 0:
        raise data_error("disabled_items_setting_invalid", "全局禁用项 revision 无效。")
    return disabled, revision


def _quote_rows(
    connection: sqlite3.Connection,
    generation_id: str,
    source: Literal["flea", "trader_cash"],
) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT mode, catalog_revision_id, item_id, evidence_key, unit_price_rub, "
        "missing_reason, buy_limit, trader_id, required_trader_level, task_unlock_id, "
        "min_player_level, no_flea, allowed_editions_json, last_low_price_rub, avg_24h_price_rub, "
        "offer_count FROM economy_quotes "
        "WHERE generation_id = ? AND source = ? ORDER BY item_id, evidence_key",
        (generation_id, source),
    ).fetchall()


def _load_flea_quotes(
    connection: sqlite3.Connection,
    generation_id: str,
    mode: GameMode,
    catalog_revision: str,
    item_ids: frozenset[str],
    price_mode: PriceMode,
) -> tuple[FleaQuote, ...]:
    quotes: list[FleaQuote] = []
    for row in _quote_rows(connection, generation_id, "flea"):
        item_id = _row_scope(row, mode, catalog_revision, item_ids)
        last_low = _optional_int(row["last_low_price_rub"])
        average = _optional_int(row["avg_24h_price_rub"])
        offer_count = _optional_int(row["offer_count"])
        if last_low is None and average is None:
            selected_price = _optional_int(row["unit_price_rub"])
            missing_reason = _optional_text(row["missing_reason"])
        else:
            selected = select_flea_price(
                mode,
                price_mode,
                last_low_price_rub=last_low,
                avg_24h_price_rub=average,
                offer_count=offer_count,
            )
            selected_price = selected.price_rub
            missing_reason = None if selected_price is not None else "flea_prices_missing"
        quotes.append(
            FleaQuote(
                mode,
                item_id,
                _route_id("flea", item_id, str(row["evidence_key"])),
                selected_price,
                missing_reason,
                min_player_level=_optional_int(row["min_player_level"]),
                no_flea=bool(_required_bool_integer(row["no_flea"], "no_flea")),
                last_low_price_rub=last_low,
                avg_24h_price_rub=average,
                offer_count=offer_count,
            )
        )
    return tuple(quotes)


def _load_trader_offers(
    connection: sqlite3.Connection,
    generation_id: str,
    mode: GameMode,
    catalog_revision: str,
    item_ids: frozenset[str],
) -> tuple[TraderCashOffer, ...]:
    offers: list[TraderCashOffer] = []
    for row in _quote_rows(connection, generation_id, "trader_cash"):
        item_id = _row_scope(row, mode, catalog_revision, item_ids)
        if row["trader_id"] is None:
            raise data_error(
                "economy_route_metadata_missing",
                "trader_cash 报价缺少结构化 trader_id，无法安全构造获得路线。",
                itemId=item_id,
                requiredColumn="trader_id",
            )
        offers.append(
            TraderCashOffer(
                mode,
                item_id,
                _route_id("trader_cash", item_id, str(row["evidence_key"])),
                _stable_row_text(row["trader_id"], "trader_id"),
                _optional_int(row["unit_price_rub"]),
                _optional_text(row["missing_reason"]),
                required_trader_level=_optional_int(row["required_trader_level"]),
                task_unlock_id=_optional_text(row["task_unlock_id"]),
                allowed_editions=_json_text_tuple(row["allowed_editions_json"], "allowed_editions_json"),
                buy_limit=_optional_int(row["buy_limit"]),
            )
        )
    return tuple(offers)


def _load_barters(
    connection: sqlite3.Connection,
    generation_id: str,
    mode: GameMode,
    catalog_revision: str,
    item_ids: frozenset[str],
) -> tuple[BarterOffer, ...]:
    rows = connection.execute(
        "SELECT mode, catalog_revision_id, barter_id, output_item_id, output_count, trader_id, "
        "trader_level, task_id, buy_limit, allowed_editions_json FROM economy_barters "
        "WHERE generation_id = ? ORDER BY barter_id",
        (generation_id,),
    ).fetchall()
    offers: list[BarterOffer] = []
    for row in rows:
        output_item_id = _row_scope(row, mode, catalog_revision, item_ids, item_column="output_item_id")
        barter_id = _stable_row_text(row["barter_id"], "barter_id")
        trader_id = _stable_row_text(row["trader_id"], "trader_id")
        input_rows = connection.execute(
            "SELECT mode, catalog_revision_id, input_item_id, quantity FROM economy_barter_inputs "
            "WHERE generation_id = ? AND barter_id = ? ORDER BY input_item_id",
            (generation_id, barter_id),
        ).fetchall()
        if not input_rows:
            raise data_error("barter_inputs_missing", "易货路线没有输入物品。", barterId=barter_id)
        requirements = tuple(
            BarterRequirement(
                _row_scope(input_row, mode, catalog_revision, item_ids, item_column="input_item_id"),
                _required_int(input_row["quantity"], "quantity"),
            )
            for input_row in input_rows
        )
        offers.append(
            BarterOffer(
                mode,
                output_item_id,
                f"barter:{barter_id}",
                trader_id,
                _required_int(row["output_count"], "output_count"),
                requirements,
                required_trader_level=_optional_int(row["trader_level"]),
                task_unlock_id=_optional_text(row["task_id"]),
                allowed_editions=_json_text_tuple(row["allowed_editions_json"], "allowed_editions_json"),
                buy_limit=_optional_int(row["buy_limit"]),
            )
        )
    return tuple(offers)


def _load_profile(
    connection: sqlite3.Connection,
    mode: GameMode,
    *,
    profile_revision_id: str | None,
    profile_id: str | None,
) -> tuple[str | None, PlayerProfile | None]:
    if profile_revision_id is None and profile_id is None:
        return None, None
    if profile_revision_id is not None:
        revision = _stable_text(profile_revision_id, "profile_revision_id")
        rows = connection.execute(
            "SELECT revision_id, profile_id, mode, player_level, flea_access, edition "
            "FROM profile_revisions WHERE revision_id = ?",
            (revision,),
        ).fetchall()
    else:
        checked_profile = _stable_text(profile_id, "profile_id")
        rows = connection.execute(
            "SELECT revision_id, profile_id, mode, player_level, flea_access, edition "
            "FROM profile_revisions WHERE profile_id = ? AND mode = ? AND active = 1",
            (checked_profile, mode),
        ).fetchall()
    if len(rows) != 1:
        code = "profile_revision_missing" if not rows else "profile_revision_ambiguous"
        raise data_error(code, "找不到唯一的 Profile revision。", mode=mode, count=len(rows))
    row = rows[0]
    if str(row["mode"]) != mode:
        raise data_error("profile_mode_mismatch", "Profile revision 与 Economy mode 不一致。", mode=mode)
    revision_id = str(row["revision_id"])
    bound_profile_id = str(row["profile_id"])
    trader_rows = connection.execute(
        "SELECT profile_id, mode, trader_id, trader_level FROM profile_trader_levels "
        "WHERE revision_id = ? ORDER BY trader_id",
        (revision_id,),
    ).fetchall()
    task_rows = connection.execute(
        "SELECT profile_id, mode, task_id, state FROM profile_task_states WHERE revision_id = ? ORDER BY task_id",
        (revision_id,),
    ).fetchall()
    for child in (*trader_rows, *task_rows):
        if str(child["profile_id"]) != bound_profile_id or str(child["mode"]) != mode:
            raise data_error("profile_scope_mismatch", "Profile 子记录跨越了 revision 或 mode。")
    incomplete_tasks = frozenset(
        _stable_row_text(task["task_id"], "task_id") for task in task_rows if _task_incomplete(task["state"])
    )
    profile = PlayerProfile(
        mode,
        level=_required_int(row["player_level"], "player_level"),
        trader_levels=tuple(
            (
                _stable_row_text(trader["trader_id"], "trader_id"),
                _required_int(trader["trader_level"], "trader_level"),
            )
            for trader in trader_rows
        ),
        incomplete_task_ids=incomplete_tasks,
        allow_flea=bool(_required_bool_integer(row["flea_access"], "flea_access")),
        edition=_optional_text(row["edition"]),
    )
    return revision_id, profile


def _row_scope(
    row: sqlite3.Row,
    mode: GameMode,
    catalog_revision: str,
    item_ids: frozenset[str],
    *,
    item_column: str = "item_id",
) -> str:
    if str(row["mode"]) != mode or str(row["catalog_revision_id"]) != catalog_revision:
        raise data_error("economy_scope_mismatch", "Economy 子记录跨越了 mode 或 Catalog revision。")
    item_id = _stable_row_text(row[item_column], item_column)
    if item_id not in item_ids:
        raise data_error("economy_item_missing", "Economy 子记录引用了不存在的 Catalog item。", itemId=item_id)
    return item_id


def _mode(value: str) -> GameMode:
    if value not in _MODES:
        raise validation_error("mode_invalid", "mode 只允许 pve、pvp 或 pvps。", mode=value)
    return value  # type: ignore[return-value]


def _parameters(parameters: Mapping[str, ContextScalar] | None) -> tuple[tuple[str, ContextScalar], ...]:
    if parameters is None:
        return ()
    normalized: list[tuple[str, ContextScalar]] = []
    for key, value in parameters.items():
        checked_key = _stable_text(key, "parameter key")
        if checked_key.casefold() in {"locale", "format", "output_format"}:
            raise validation_error(
                "presentation_parameter_forbidden",
                "locale 与输出格式只属于 PresentationContext，不能进入数值身份。",
                key=checked_key,
            )
        if isinstance(value, float) or not (value is None or isinstance(value, (str, int, bool))):
            raise validation_error("context_parameter_invalid", "ComputationContext 参数只允许标量。", key=checked_key)
        normalized.append((checked_key, value))
    if len({key for key, _ in normalized}) != len(normalized):
        raise validation_error("context_parameter_duplicate", "ComputationContext 参数键重复。")
    return tuple(sorted(normalized))


def _route_id(source: str, item_id: str, evidence_key: str) -> str:
    suffix = evidence_key.strip() or "default"
    return f"{source}:{item_id}:{suffix}"


def _optional_text(value: object) -> str | None:
    return None if value is None else _stable_row_text(value, "text")


def _json_text_tuple(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, str):
        raise data_error("economy_json_field_invalid", "结构化 JSON 字段不是字符串。", field=field)
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as error:
        raise data_error("economy_json_field_invalid", "结构化 JSON 字段无法解析。", field=field) from error
    if not isinstance(decoded, list):
        raise data_error("economy_json_field_invalid", "结构化 JSON 字段必须是数组。", field=field)
    return tuple(_stable_row_text(item, field) for item in decoded)


def _optional_int(value: object) -> int | None:
    return None if value is None else _required_int(value, "integer")


def _required_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise data_error("economy_integer_invalid", "数据库中的 Economy 数值不是整数。", field=field)
    return value


def _required_bool_integer(value: object, field: str) -> int:
    number = _required_int(value, field)
    if number not in (0, 1):
        raise data_error("economy_boolean_invalid", "数据库中的布尔整数必须为 0 或 1。", field=field)
    return number


def _stable_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise validation_error("stable_id_invalid", f"{field} 必须是非空字符串。", field=field)
    return value.strip()


def _stable_row_text(value: object, field: str) -> str:
    try:
        return _stable_text(value, field)
    except AppError as error:
        raise data_error("economy_text_invalid", "数据库中的稳定文本无效。", field=field) from error


def _task_incomplete(value: object) -> bool:
    state = _stable_row_text(value, "task_state").casefold()
    if state not in {"complete", "completed", "incomplete"}:
        raise data_error("profile_task_state_unsupported", "Profile task state 不受支持。", state=state)
    return state == "incomplete"
