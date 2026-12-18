"""Read-only adapters from published Catalog/Economy facts to Market DTOs."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Protocol

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy import DEFAULT_BARTER_DEPTH, FleaQuote, GameMode
from tarkov_optimizer_cli.economy_evidence import (
    EconomyEvidenceRepository,
    PublishedEconomyEvidence,
    catalog_base_prices,
)
from tarkov_optimizer_cli.economy_repository import EconomyRepository, LoadedEconomy
from tarkov_optimizer_cli.economy_sell import TraderSellOffer
from tarkov_optimizer_cli.errors import data_error
from tarkov_optimizer_cli.market_contracts import MarketItemFact, MarketModeSnapshot


class MarketSnapshotPort(Protocol):
    def load(
        self,
        mode: GameMode,
        *,
        profile_revision_id: str | None = None,
        profile_id: str | None = None,
        price_mode: str = "avg24h",
        max_depth: int = DEFAULT_BARTER_DEPTH,
    ) -> MarketModeSnapshot: ...


class PublishedMarketRepository:
    """Freeze one mode and its revision-specific catalog base prices without refreshing."""

    def __init__(self, database: DatabaseManager) -> None:
        self._database = database
        self._economy = EconomyRepository(database)
        self._evidence = EconomyEvidenceRepository(database)

    def load(
        self,
        mode: GameMode,
        *,
        profile_revision_id: str | None = None,
        profile_id: str | None = None,
        price_mode: str = "avg24h",
        max_depth: int = DEFAULT_BARTER_DEPTH,
    ) -> MarketModeSnapshot:
        loaded = self._economy.load_active(
            mode,
            profile_revision_id=profile_revision_id,
            profile_id=profile_id,
            rules_version="market-intelligence-v2",
            parameters={"priceMode": price_mode, "maxDepth": max_depth},
        )
        evidence = self._evidence.load_active(mode)
        _same_generation(loaded, evidence)
        with self._database.read_session() as connection:
            item_ids, names, categories = _catalog_projection(connection, loaded.context.catalog_revision)
            base_prices = catalog_base_prices(connection, loaded.context.catalog_revision)
        flea_by_item = _flea_projection(loaded)
        base_prices.update(_base_prices(evidence))
        trader_sells = _trader_sells(evidence)
        history: dict[str, list[object]] = defaultdict(list)
        for point in evidence.price_history:
            history[point.item_id].append(point)
        items = tuple(
            _item_fact(
                item_id,
                names.get(item_id, ()),
                categories.get(item_id, ()),
                flea_by_item.get(item_id),
                base_prices.get(item_id),
                trader_sells.get(item_id, ()),
                tuple(history.get(item_id, ())),
            )
            for item_id in item_ids
        )
        return MarketModeSnapshot(
            mode,
            loaded.context,
            loaded.source_fetched_at,
            items,
            loaded.graph,
            loaded.profile,
            evidence.history_reader,
        )


def _same_generation(loaded: LoadedEconomy, evidence: PublishedEconomyEvidence) -> None:
    if (
        evidence.mode != loaded.context.mode
        or evidence.generation_id != loaded.context.economy_generation
        or evidence.catalog_revision_id != loaded.context.catalog_revision
        or evidence.source_fetched_at != loaded.source_fetched_at
    ):
        raise data_error(
            "market_snapshot_changed",
            "读取 Market 快照期间 active Economy generation 已改变。",
            mode=loaded.context.mode,
        )


def _catalog_projection(
    connection: sqlite3.Connection,
    revision_id: str,
) -> tuple[tuple[str, ...], dict[str, tuple[tuple[str, str], ...]], dict[str, tuple[str, ...]]]:
    revision = connection.execute(
        "SELECT revision_id FROM catalog_revisions WHERE revision_id=? AND m2_eligible=1",
        (revision_id,),
    ).fetchone()
    if revision is None:
        raise data_error("market_catalog_ineligible", "Market 快照的 Catalog revision 不可用。")
    item_ids = tuple(
        str(row[0])
        for row in connection.execute(
            "SELECT item_id FROM catalog_items WHERE revision_id=? ORDER BY item_id",
            (revision_id,),
        )
    )
    names: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for row in connection.execute(
        "SELECT item_id,locale,name FROM catalog_texts WHERE revision_id=? ORDER BY item_id,locale",
        (revision_id,),
    ):
        names[str(row["item_id"])].append((str(row["locale"]), str(row["name"])))
    categories: dict[str, list[str]] = defaultdict(list)
    for row in connection.execute(
        "SELECT source_item_id,target_id FROM catalog_relationships "
        "WHERE revision_id=? AND relation_type='category' AND target_kind='category' "
        "ORDER BY source_item_id,target_id",
        (revision_id,),
    ):
        categories[str(row["source_item_id"])].append(str(row["target_id"]))
    known = set(item_ids)
    if set(names) - known or set(categories) - known:
        raise data_error("market_catalog_projection_corrupt", "Catalog 展示投影包含孤立 item。")
    return (
        item_ids,
        {key: tuple(value) for key, value in names.items()},
        {key: tuple(value) for key, value in categories.items()},
    )


def _flea_projection(loaded: LoadedEconomy) -> dict[str, FleaQuote]:
    grouped: dict[str, list[FleaQuote]] = defaultdict(list)
    for quote in loaded.graph.flea_quotes:
        grouped[quote.item_id].append(quote)
    result: dict[str, FleaQuote] = {}
    for item_id, values in grouped.items():
        ordered = tuple(sorted(values, key=lambda row: row.route_id))
        signatures = {
            (
                row.no_flea,
                row.min_player_level,
                row.last_low_price_rub,
                row.avg_24h_price_rub,
                row.offer_count,
                row.missing_reason,
            )
            for row in ordered
        }
        if len(signatures) != 1:
            raise data_error(
                "market_flea_quote_ambiguous",
                "同一 generation 的 item 存在冲突 flea 快照。",
                itemId=item_id,
            )
        result[item_id] = ordered[0]
    return result


def _base_prices(evidence: PublishedEconomyEvidence) -> dict[str, int]:
    values: dict[str, set[int]] = defaultdict(set)
    for fee in evidence.fees:
        if fee.base_price_rub is not None and fee.base_price_rub > 0:
            values[fee.item_id].add(fee.base_price_rub)
    conflicts = tuple(sorted(item_id for item_id, prices in values.items() if len(prices) > 1))
    if conflicts:
        raise data_error(
            "market_fee_basis_ambiguous",
            "同一 generation 的 item 存在冲突手续费基价。",
            itemIds=list(conflicts),
        )
    return {item_id: next(iter(prices)) for item_id, prices in values.items()}


def _trader_sells(evidence: PublishedEconomyEvidence) -> dict[str, tuple[TraderSellOffer, ...]]:
    values: dict[str, list[TraderSellOffer]] = defaultdict(list)
    for offer in evidence.trader_sell_offers:
        values[offer.item_id].append(
            TraderSellOffer(
                offer.offer_id,
                offer.trader_id,
                offer.price_rub,
                offer.original_price,
                offer.currency,
                legal=offer.legal,
                missing_reason=offer.missing_reason,
            )
        )
    return {
        item_id: tuple(sorted(rows, key=lambda row: (row.offer_id, row.trader_id))) for item_id, rows in values.items()
    }


def _item_fact(
    item_id: str,
    names: tuple[tuple[str, str], ...],
    categories: tuple[str, ...],
    quote: FleaQuote | None,
    base_price: int | None,
    trader_sells: tuple[TraderSellOffer, ...],
    history: tuple[object, ...],
) -> MarketItemFact:
    from tarkov_optimizer_cli.economy_evidence import PublishedPriceHistoryPoint

    typed_history = tuple(point for point in history if isinstance(point, PublishedPriceHistoryPoint))
    if len(typed_history) != len(history):
        raise TypeError("history must contain PublishedPriceHistoryPoint values")
    if quote is None:
        return MarketItemFact(
            item_id,
            names,
            categories,
            base_price_rub=base_price,
            flea_missing_reason="flea_record_missing",
            trader_sell_offers=trader_sells,
            history=typed_history,
        )
    no_flea = quote.no_flea
    return MarketItemFact(
        item_id,
        names,
        categories,
        no_flea=no_flea,
        min_player_level=quote.min_player_level,
        last_low_price_rub=None if no_flea else quote.last_low_price_rub,
        avg_24h_price_rub=None if no_flea else quote.avg_24h_price_rub,
        offer_count=quote.offer_count,
        base_price_rub=base_price,
        flea_missing_reason="no_flea" if no_flea else quote.missing_reason,
        trader_sell_offers=trader_sells,
        history=typed_history,
    )


__all__ = ["MarketSnapshotPort", "PublishedMarketRepository"]
