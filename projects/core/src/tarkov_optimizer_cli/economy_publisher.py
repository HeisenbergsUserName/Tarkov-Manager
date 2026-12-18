"""Typed validation and atomic publication of Economy generations."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from tarkov_optimizer_cli.database import DatabaseManager, utc_now
from tarkov_optimizer_cli.errors import validation_error

MAX_RUB = 9_223_372_036_854_775_807
MAX_COUNT = 2_147_483_647
MODES = frozenset({"pve", "pvp", "pvps"})
QUOTE_SOURCES = frozenset({"flea", "trader_cash"})
HISTORY_SOURCES = frozenset({"flea", "trader_cash", "barter"})


@dataclass(frozen=True, slots=True)
class EconomyQuote:
    item_id: str
    source: str
    evidence_key: str
    unit_price_rub: int | None
    missing_reason: str | None
    trader_id: str | None = None
    required_trader_level: int | None = None
    task_unlock_id: str | None = None
    min_player_level: int | None = None
    no_flea: bool = False
    allowed_editions: tuple[str, ...] = ()
    buy_limit: int | None = None
    last_low_price_rub: int | None = None
    avg_24h_price_rub: int | None = None
    offer_count: int | None = None

    def numeric_payload(self) -> dict[str, object]:
        return {
            "allowedEditions": list(self.allowed_editions),
            "avg24hPriceRUB": self.avg_24h_price_rub,
            "buyLimit": self.buy_limit,
            "evidenceKey": self.evidence_key,
            "itemId": self.item_id,
            "lastLowPriceRUB": self.last_low_price_rub,
            "minPlayerLevel": self.min_player_level,
            "missingReason": self.missing_reason,
            "noFlea": self.no_flea,
            "offerCount": self.offer_count,
            "requiredTraderLevel": self.required_trader_level,
            "source": self.source,
            "taskUnlockId": self.task_unlock_id,
            "traderId": self.trader_id,
            "unitPriceRUB": self.unit_price_rub,
        }


@dataclass(frozen=True, slots=True)
class EconomyBarterInput:
    item_id: str
    quantity: int

    def numeric_payload(self) -> dict[str, object]:
        return {"itemId": self.item_id, "quantity": self.quantity}


@dataclass(frozen=True, slots=True)
class EconomyBarter:
    barter_id: str
    output_item_id: str
    output_count: int
    trader_id: str
    required_trader_level: int | None
    task_unlock_id: str | None
    allowed_editions: tuple[str, ...]
    buy_limit: int | None
    requirements: tuple[EconomyBarterInput, ...]

    def numeric_payload(self) -> dict[str, object]:
        return {
            "allowedEditions": list(self.allowed_editions),
            "barterId": self.barter_id,
            "buyLimit": self.buy_limit,
            "outputCount": self.output_count,
            "outputItemId": self.output_item_id,
            "requiredTraderLevel": self.required_trader_level,
            "requirements": [requirement.numeric_payload() for requirement in self.requirements],
            "taskUnlockId": self.task_unlock_id,
            "traderId": self.trader_id,
        }


@dataclass(frozen=True, slots=True)
class EconomyFeeEvidence:
    fee_id: str
    item_id: str
    count: int
    require_all: bool
    base_price_rub: int | None
    sell_price_rub: int | None
    fee_rub: int | None
    missing_reason: str | None
    formula_version: int

    def numeric_payload(self) -> dict[str, object]:
        return {
            "basePriceRUB": self.base_price_rub,
            "count": self.count,
            "feeId": self.fee_id,
            "feeRUB": self.fee_rub,
            "formulaVersion": self.formula_version,
            "itemId": self.item_id,
            "missingReason": self.missing_reason,
            "requireAll": self.require_all,
            "sellPriceRUB": self.sell_price_rub,
        }


@dataclass(frozen=True, slots=True)
class EconomyPriceHistoryPoint:
    item_id: str
    source: str
    observed_at: str
    unit_price_rub: int | None
    missing_reason: str | None
    offer_count: int | None

    def numeric_payload(self) -> dict[str, object]:
        return {
            "itemId": self.item_id,
            "missingReason": self.missing_reason,
            "observedAt": self.observed_at,
            "offerCount": self.offer_count,
            "source": self.source,
            "unitPriceRUB": self.unit_price_rub,
        }


@dataclass(frozen=True, slots=True)
class EconomyTraderSellOffer:
    offer_id: str
    item_id: str
    trader_id: str
    price_rub: int | None
    original_price: int | None
    currency: str
    legal: bool
    missing_reason: str | None
    unavailable_reason: str | None

    def numeric_payload(self) -> dict[str, object]:
        return {
            "currency": self.currency,
            "itemId": self.item_id,
            "legal": self.legal,
            "missingReason": self.missing_reason,
            "offerId": self.offer_id,
            "originalPrice": self.original_price,
            "priceRUB": self.price_rub,
            "traderId": self.trader_id,
            "unavailableReason": self.unavailable_reason,
        }


@dataclass(frozen=True, slots=True)
class EconomyGeneration:
    generation_id: str
    catalog_revision_id: str
    mode: str
    source_fetched_at: str
    quotes: tuple[EconomyQuote, ...]
    barters: tuple[EconomyBarter, ...]
    fees: tuple[EconomyFeeEvidence, ...]
    price_history: tuple[EconomyPriceHistoryPoint, ...]
    trader_sell_offers: tuple[EconomyTraderSellOffer, ...]
    content_hash: str


class EconomyGenerationPublisher:
    """The sole writer for immutable, mode-isolated Economy evidence."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def publish(
        self,
        payload: object,
        *,
        failure_point: Literal["after_staging", "before_active_switch"] | None = None,
    ) -> dict[str, Any]:
        """Validate and atomically publish one explicitly supplied mode snapshot."""
        with self.database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                catalog_revision_id = _payload_catalog_revision(payload)
                catalog_items = _published_catalog_items(connection, catalog_revision_id)
                generation = normalize_generation(
                    payload,
                    expected_catalog_revision_id=catalog_revision_id,
                    catalog_item_ids=catalog_items,
                )
                _insert_generation(connection, generation)
                if failure_point == "after_staging":
                    raise RuntimeError("injected failure after staging")
                if failure_point == "before_active_switch":
                    raise RuntimeError("injected failure before active switch")
                EconomyWriteRepository.activate(connection, generation)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {
            "status": "published",
            "generationId": generation.generation_id,
            "catalogRevisionId": generation.catalog_revision_id,
            "mode": generation.mode,
            "quoteCount": len(generation.quotes),
            "barterCount": len(generation.barters),
            "barterInputCount": sum(len(barter.requirements) for barter in generation.barters),
            "feeCount": len(generation.fees),
            "priceHistoryCount": len(generation.price_history),
            "traderSellOfferCount": len(generation.trader_sell_offers),
            "contentHash": generation.content_hash,
        }


def normalize_generation(
    payload: object,
    *,
    expected_catalog_revision_id: str,
    catalog_item_ids: frozenset[str],
) -> EconomyGeneration:
    """Normalize the signed typed payload without consulting unversioned JSON evidence."""
    data = _object(payload, "economy_payload_invalid", "Economy generation 必须是 JSON object。")
    _known_fields(
        data,
        {
            "generationId",
            "catalogRevisionId",
            "mode",
            "sourceFetchedAt",
            "quotes",
            "barters",
            "fees",
            "priceHistory",
            "traderSellOffers",
        },
        "generation",
    )
    generation_id = _stable_id(data.get("generationId"), "generationId")
    catalog_revision_id = _stable_id(data.get("catalogRevisionId"), "catalogRevisionId")
    expected = _stable_id(expected_catalog_revision_id, "expectedCatalogRevisionId")
    if catalog_revision_id != expected:
        raise validation_error(
            "catalog_revision_mismatch",
            "Economy generation 绑定的 Catalog revision 与目标 revision 不一致。",
            expectedCatalogRevisionId=expected,
            catalogRevisionId=catalog_revision_id,
        )
    mode = _stable_id(data.get("mode"), "mode")
    if mode not in MODES:
        raise validation_error("mode_invalid", "mode 只允许 pve、pvp 或 pvps。", mode=mode)
    source_fetched_at = _utc_timestamp(data.get("sourceFetchedAt"))
    raw_quotes = data.get("quotes")
    if not isinstance(raw_quotes, list):
        raise validation_error("economy_quotes_invalid", "quotes 必须是 JSON array。")
    raw_barters = data.get("barters", [])
    if not isinstance(raw_barters, list):
        raise validation_error("economy_barters_invalid", "barters 必须是 JSON array。")
    raw_fees = data.get("fees", [])
    if not isinstance(raw_fees, list):
        raise validation_error("economy_fees_invalid", "fees 必须是 JSON array。")
    raw_history = data.get("priceHistory", [])
    if not isinstance(raw_history, list):
        raise validation_error("economy_price_history_invalid", "priceHistory 必须是 JSON array。")
    raw_trader_sells = data.get("traderSellOffers", [])
    if not isinstance(raw_trader_sells, list):
        raise validation_error("economy_trader_sell_invalid", "traderSellOffers 必须是 JSON array。")
    quotes = tuple(sorted((_normalize_quote(value, catalog_item_ids) for value in raw_quotes), key=_quote_key))
    quote_keys = [_quote_key(quote) for quote in quotes]
    if len(quote_keys) != len(set(quote_keys)):
        raise validation_error("economy_quote_duplicate", "同一 item/source/evidenceKey 在 generation 内只能出现一次。")
    barters = tuple(
        sorted((_normalize_barter(value, catalog_item_ids) for value in raw_barters), key=lambda x: x.barter_id)
    )
    barter_ids = [barter.barter_id for barter in barters]
    if len(barter_ids) != len(set(barter_ids)):
        raise validation_error("economy_barter_duplicate", "同一 barterId 在 generation 内只能出现一次。")
    fees = tuple(sorted((_normalize_fee(value, catalog_item_ids) for value in raw_fees), key=lambda x: x.fee_id))
    fee_ids = [fee.fee_id for fee in fees]
    if len(fee_ids) != len(set(fee_ids)):
        raise validation_error("economy_fee_duplicate", "同一 feeId 在 generation 内只能出现一次。")
    price_history = tuple(
        sorted(
            (_normalize_history_point(value, catalog_item_ids) for value in raw_history),
            key=lambda x: (x.item_id, x.source, x.observed_at),
        )
    )
    history_keys = [(point.item_id, point.source, point.observed_at) for point in price_history]
    if len(history_keys) != len(set(history_keys)):
        raise validation_error("economy_price_history_duplicate", "同一 item/source/time 只能有一个历史点。")
    trader_sell_offers = tuple(
        sorted(
            (_normalize_trader_sell_offer(value, catalog_item_ids) for value in raw_trader_sells),
            key=lambda x: (x.item_id, x.offer_id),
        )
    )
    trader_sell_ids = [offer.offer_id for offer in trader_sell_offers]
    if len(trader_sell_ids) != len(set(trader_sell_ids)):
        raise validation_error("economy_trader_sell_duplicate", "同一 generation 内 offerId 必须唯一。")
    numeric_payload = {
        "barters": [barter.numeric_payload() for barter in barters],
        "catalogRevisionId": catalog_revision_id,
        "fees": [fee.numeric_payload() for fee in fees],
        "mode": mode,
        "priceHistory": [point.numeric_payload() for point in price_history],
        "quotes": [quote.numeric_payload() for quote in quotes],
        "traderSellOffers": [offer.numeric_payload() for offer in trader_sell_offers],
    }
    canonical = _canonical_json(numeric_payload)
    return EconomyGeneration(
        generation_id,
        catalog_revision_id,
        mode,
        source_fetched_at,
        quotes,
        barters,
        fees,
        price_history,
        trader_sell_offers,
        hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    )


def _normalize_quote(payload: object, catalog_item_ids: frozenset[str]) -> EconomyQuote:
    data = _object(payload, "economy_quote_invalid", "quote 必须是 JSON object。")
    source = _stable_id(data.get("source"), "source")
    if source not in QUOTE_SOURCES:
        raise validation_error("economy_source_invalid", "quote source 只允许 flea 或 trader_cash。", source=source)
    common = {"itemId", "source", "evidenceKey", "unitPriceRUB", "missingReason"}
    if source == "flea":
        _known_fields(
            data,
            common | {"minPlayerLevel", "noFlea", "lastLowPriceRUB", "avg24hPriceRUB", "offerCount"},
            "quote",
        )
    else:
        _known_fields(
            data,
            common | {"traderId", "requiredTraderLevel", "taskUnlockId", "allowedEditions", "buyLimit"},
            "quote",
        )
    item_id = _catalog_item(data.get("itemId"), catalog_item_ids, "quote")
    evidence_key = _optional_evidence_key(data.get("evidenceKey"))
    price, missing_reason = _price_or_missing(data)
    if source == "flea":
        return EconomyQuote(
            item_id,
            source,
            evidence_key,
            price,
            missing_reason,
            min_player_level=_optional_integer(data.get("minPlayerLevel"), "minPlayerLevel", minimum=0, maximum=10_000),
            no_flea=_boolean(data.get("noFlea", False), "noFlea"),
            last_low_price_rub=_optional_integer(
                data.get("lastLowPriceRUB"), "lastLowPriceRUB", minimum=1, maximum=MAX_RUB
            ),
            avg_24h_price_rub=_optional_integer(
                data.get("avg24hPriceRUB"), "avg24hPriceRUB", minimum=1, maximum=MAX_RUB
            ),
            offer_count=_optional_integer(data.get("offerCount"), "offerCount", minimum=0, maximum=MAX_COUNT),
        )
    return EconomyQuote(
        item_id,
        source,
        evidence_key,
        price,
        missing_reason,
        trader_id=_stable_id(data.get("traderId"), "traderId"),
        required_trader_level=_optional_integer(
            data.get("requiredTraderLevel"), "requiredTraderLevel", minimum=1, maximum=MAX_COUNT
        ),
        task_unlock_id=_optional_id(data.get("taskUnlockId"), "taskUnlockId"),
        allowed_editions=_editions(data.get("allowedEditions", [])),
        buy_limit=_optional_integer(data.get("buyLimit"), "buyLimit", minimum=1, maximum=MAX_COUNT),
    )


def _normalize_barter(payload: object, catalog_item_ids: frozenset[str]) -> EconomyBarter:
    data = _object(payload, "economy_barter_invalid", "barter 必须是 JSON object。")
    _known_fields(
        data,
        {
            "barterId",
            "outputItemId",
            "outputCount",
            "traderId",
            "requiredTraderLevel",
            "taskUnlockId",
            "allowedEditions",
            "buyLimit",
            "requirements",
        },
        "barter",
    )
    raw_requirements = data.get("requirements")
    if not isinstance(raw_requirements, list) or not raw_requirements:
        raise validation_error("barter_requirements_invalid", "barter requirements 必须是非空 JSON array。")
    requirements = tuple(
        sorted(
            (_normalize_barter_input(value, catalog_item_ids) for value in raw_requirements),
            key=lambda requirement: requirement.item_id,
        )
    )
    input_ids = [requirement.item_id for requirement in requirements]
    if len(input_ids) != len(set(input_ids)):
        raise validation_error("barter_requirement_duplicate", "同一 barter 不得重复引用相同 input item。")
    return EconomyBarter(
        _stable_id(data.get("barterId"), "barterId"),
        _catalog_item(data.get("outputItemId"), catalog_item_ids, "barter output"),
        _bounded_integer(data.get("outputCount"), "outputCount", minimum=1, maximum=MAX_COUNT),
        _stable_id(data.get("traderId"), "traderId"),
        _optional_integer(data.get("requiredTraderLevel"), "requiredTraderLevel", minimum=1, maximum=MAX_COUNT),
        _optional_id(data.get("taskUnlockId"), "taskUnlockId"),
        _editions(data.get("allowedEditions", [])),
        _optional_integer(data.get("buyLimit"), "buyLimit", minimum=1, maximum=MAX_COUNT),
        requirements,
    )


def _normalize_barter_input(payload: object, catalog_item_ids: frozenset[str]) -> EconomyBarterInput:
    data = _object(payload, "barter_requirement_invalid", "barter requirement 必须是 JSON object。")
    _known_fields(data, {"itemId", "quantity"}, "barter requirement")
    return EconomyBarterInput(
        _catalog_item(data.get("itemId"), catalog_item_ids, "barter requirement"),
        _bounded_integer(data.get("quantity"), "quantity", minimum=1, maximum=MAX_COUNT),
    )


def _normalize_fee(payload: object, catalog_item_ids: frozenset[str]) -> EconomyFeeEvidence:
    data = _object(payload, "economy_fee_invalid", "fee evidence 必须是 JSON object。")
    _known_fields(
        data,
        {
            "feeId",
            "itemId",
            "count",
            "requireAll",
            "basePriceRUB",
            "sellPriceRUB",
            "feeRUB",
            "missingReason",
            "formulaVersion",
        },
        "fee evidence",
    )
    fee_rub, missing_reason = _value_or_missing(data, "feeRUB")
    return EconomyFeeEvidence(
        _stable_id(data.get("feeId"), "feeId"),
        _catalog_item(data.get("itemId"), catalog_item_ids, "fee evidence"),
        _bounded_integer(data.get("count"), "count", minimum=1, maximum=10_000),
        _boolean(data.get("requireAll"), "requireAll"),
        _optional_integer(data.get("basePriceRUB"), "basePriceRUB", minimum=0, maximum=MAX_RUB),
        _optional_integer(data.get("sellPriceRUB"), "sellPriceRUB", minimum=0, maximum=MAX_RUB),
        fee_rub,
        missing_reason,
        _bounded_integer(data.get("formulaVersion"), "formulaVersion", minimum=1, maximum=MAX_COUNT),
    )


def _normalize_history_point(payload: object, catalog_item_ids: frozenset[str]) -> EconomyPriceHistoryPoint:
    data = _object(payload, "economy_price_history_invalid", "price history point 必须是 JSON object。")
    _known_fields(
        data,
        {"itemId", "source", "observedAt", "unitPriceRUB", "missingReason", "offerCount"},
        "price history point",
    )
    source = _stable_id(data.get("source"), "source")
    if source not in HISTORY_SOURCES:
        raise validation_error("economy_source_invalid", "history source 不受支持。", source=source)
    unit_price_rub, missing_reason = _value_or_missing(data, "unitPriceRUB")
    return EconomyPriceHistoryPoint(
        _catalog_item(data.get("itemId"), catalog_item_ids, "price history"),
        source,
        _utc_timestamp(data.get("observedAt"), field="observedAt"),
        unit_price_rub,
        missing_reason,
        _optional_integer(data.get("offerCount"), "offerCount", minimum=0, maximum=MAX_COUNT),
    )


def _normalize_trader_sell_offer(payload: object, catalog_item_ids: frozenset[str]) -> EconomyTraderSellOffer:
    data = _object(payload, "economy_trader_sell_invalid", "trader sell offer 必须是 JSON object。")
    _known_fields(
        data,
        {
            "offerId",
            "itemId",
            "traderId",
            "priceRUB",
            "originalPrice",
            "currency",
            "legal",
            "missingReason",
            "unavailableReason",
        },
        "trader sell offer",
    )
    price_rub, missing_reason = _value_or_missing(data, "priceRUB")
    legal = _boolean(data.get("legal"), "legal")
    raw_unavailable_reason = data.get("unavailableReason")
    if legal:
        if raw_unavailable_reason is not None:
            raise validation_error(
                "trader_sell_availability_conflict",
                "legal trader sell offer 不得包含 unavailableReason。",
            )
        unavailable_reason = None
    else:
        unavailable_reason = _stable_id(raw_unavailable_reason, "unavailableReason")
    return EconomyTraderSellOffer(
        _stable_id(data.get("offerId"), "offerId"),
        _catalog_item(data.get("itemId"), catalog_item_ids, "trader sell offer"),
        _stable_id(data.get("traderId"), "traderId"),
        price_rub,
        _optional_integer(data.get("originalPrice"), "originalPrice", minimum=0, maximum=MAX_RUB),
        _stable_id(data.get("currency"), "currency"),
        legal,
        missing_reason,
        unavailable_reason,
    )


def _object(value: object, code: str, message: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise validation_error(code, message)
    return value


def _known_fields(data: dict[str, object], allowed: set[str], object_name: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise validation_error(
            "economy_field_unknown",
            f"{object_name} 包含未签署字段。",
            object=object_name,
            fields=unknown,
        )


def _catalog_item(value: object, catalog_item_ids: frozenset[str], use: str) -> str:
    item_id = _stable_id(value, "itemId")
    if item_id not in catalog_item_ids:
        raise validation_error("economy_item_unknown", f"{use} 引用了 Catalog 中不存在的 item。", itemId=item_id)
    return item_id


def _price_or_missing(data: dict[str, object]) -> tuple[int | None, str | None]:
    return _value_or_missing(data, "unitPriceRUB")


def _value_or_missing(data: dict[str, object], value_field: str) -> tuple[int | None, str | None]:
    raw_price = data.get(value_field)
    raw_reason = data.get("missingReason")
    if raw_price is not None and raw_reason is not None:
        raise validation_error("quote_value_conflict", f"{value_field} 不能与缺失原因同时存在。")
    if raw_price is None:
        return None, _stable_id(raw_reason, "missingReason")
    return _bounded_integer(raw_price, value_field, minimum=0, maximum=MAX_RUB), None


def _stable_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise validation_error("stable_id_invalid", f"{field} 必须是去除首尾空白后仍非空的字符串。", field=field)
    return value.strip()


def _optional_id(value: object, field: str) -> str | None:
    return None if value is None else _stable_id(value, field)


def _optional_evidence_key(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise validation_error("stable_id_invalid", "evidenceKey 必须是字符串。", field="evidenceKey")
    return value.strip()


def _bounded_integer(value: object, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise validation_error("integer_required", f"{field} 必须是整数。", field=field)
    if not minimum <= value <= maximum:
        raise validation_error(
            "integer_out_of_range",
            f"{field} 超出允许范围。",
            field=field,
            minimum=minimum,
            maximum=maximum,
        )
    return value


def _optional_integer(value: object, field: str, *, minimum: int, maximum: int) -> int | None:
    return None if value is None else _bounded_integer(value, field, minimum=minimum, maximum=maximum)


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise validation_error("boolean_required", f"{field} 必须是布尔值。", field=field)
    return value


def _editions(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise validation_error("allowed_editions_invalid", "allowedEditions 必须是 JSON array。")
    editions = tuple(sorted(_stable_id(edition, "allowedEditions") for edition in value))
    if len(editions) != len(set(editions)):
        raise validation_error("allowed_editions_duplicate", "allowedEditions 不得包含重复值。")
    return editions


def _utc_timestamp(value: object, *, field: str = "sourceFetchedAt") -> str:
    text = _stable_id(value, field)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise validation_error("source_time_invalid", f"{field} 必须是带时区的 UTC 时间。") from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise validation_error("source_time_invalid", f"{field} 必须是带时区的 UTC 时间。")
    return parsed.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _quote_key(quote: EconomyQuote) -> tuple[str, str, str]:
    return quote.item_id, quote.source, quote.evidence_key


def _payload_catalog_revision(payload: object) -> str:
    data = _object(payload, "economy_payload_invalid", "Economy generation 必须是 JSON object。")
    return _stable_id(data.get("catalogRevisionId"), "catalogRevisionId")


def _published_catalog_items(connection: sqlite3.Connection, revision_id: str) -> frozenset[str]:
    revision = connection.execute(
        "SELECT m2_eligible FROM catalog_revisions WHERE revision_id = ?",
        (revision_id,),
    ).fetchone()
    if revision is None:
        raise validation_error(
            "catalog_revision_unknown",
            "Economy generation 引用了尚未发布的 Catalog revision。",
            catalogRevisionId=revision_id,
        )
    if int(revision[0]) != 1:
        raise validation_error(
            "catalog_revision_ineligible",
            "Economy generation 只能绑定已验证数值字段的 M2 Catalog revision。",
            catalogRevisionId=revision_id,
        )
    return frozenset(
        str(row[0])
        for row in connection.execute(
            "SELECT item_id FROM catalog_items WHERE revision_id = ? ORDER BY item_id",
            (revision_id,),
        )
    )


class EconomyWriteRepository:
    """The only low-level writer for normalized Economy generations.

    Callers own the surrounding transaction so a migration may publish Catalog,
    Economy and its import receipt as one all-or-nothing operation.
    """

    @staticmethod
    def insert_inactive(
        connection: sqlite3.Connection,
        generation: EconomyGeneration,
        *,
        source_label: str,
        published_at: str,
    ) -> None:
        try:
            _insert_generation_rows(connection, generation, source_label=source_label, published_at=published_at)
        except sqlite3.IntegrityError as error:
            raise validation_error(
                "economy_generation_conflict",
                "Economy generation identity 或其 typed route 与现有数据冲突。",
                generationId=generation.generation_id,
            ) from error

    @staticmethod
    def activate(connection: sqlite3.Connection, generation: EconomyGeneration) -> None:
        connection.execute("UPDATE economy_generations SET active = 0 WHERE mode = ?", (generation.mode,))
        connection.execute(
            "UPDATE economy_generations SET active = 1 WHERE generation_id = ?",
            (generation.generation_id,),
        )


def _insert_generation(connection: sqlite3.Connection, generation: EconomyGeneration) -> None:
    """Compatibility seam used by cancellation acceptance tests."""
    EconomyWriteRepository.insert_inactive(
        connection,
        generation,
        source_label="explicit_typed_payload",
        published_at=utc_now(),
    )


def _insert_generation_rows(
    connection: sqlite3.Connection,
    generation: EconomyGeneration,
    *,
    source_label: str,
    published_at: str,
) -> None:
    connection.execute(
        "INSERT INTO economy_generations("
        "generation_id, catalog_revision_id, mode, content_sha256, source_fetched_at, "
        "source_label, published_at, active"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
        (
            generation.generation_id,
            generation.catalog_revision_id,
            generation.mode,
            generation.content_hash,
            generation.source_fetched_at,
            source_label,
            published_at,
        ),
    )
    connection.executemany(
        "INSERT INTO economy_quotes("
        "generation_id, mode, catalog_revision_id, item_id, source, evidence_key, "
        "unit_price_rub, missing_reason, buy_limit, evidence_json, trader_id, "
        "required_trader_level, task_unlock_id, min_player_level, no_flea, allowed_editions_json, "
        "last_low_price_rub, avg_24h_price_rub, offer_count"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            (
                generation.generation_id,
                generation.mode,
                generation.catalog_revision_id,
                quote.item_id,
                quote.source,
                quote.evidence_key,
                quote.unit_price_rub,
                quote.missing_reason,
                quote.buy_limit,
                quote.trader_id,
                quote.required_trader_level,
                quote.task_unlock_id,
                quote.min_player_level,
                int(quote.no_flea),
                _canonical_json(list(quote.allowed_editions)),
                quote.last_low_price_rub,
                quote.avg_24h_price_rub,
                quote.offer_count,
            )
            for quote in generation.quotes
        ),
    )
    connection.executemany(
        "INSERT INTO economy_barters("
        "generation_id, mode, catalog_revision_id, barter_id, output_item_id, output_count, "
        "trader_id, trader_level, task_id, buy_limit, evidence_json, allowed_editions_json"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?)",
        (
            (
                generation.generation_id,
                generation.mode,
                generation.catalog_revision_id,
                barter.barter_id,
                barter.output_item_id,
                barter.output_count,
                barter.trader_id,
                barter.required_trader_level,
                barter.task_unlock_id,
                barter.buy_limit,
                _canonical_json(list(barter.allowed_editions)),
            )
            for barter in generation.barters
        ),
    )
    connection.executemany(
        "INSERT INTO economy_barter_inputs("
        "generation_id, mode, catalog_revision_id, barter_id, input_item_id, quantity"
        ") VALUES (?, ?, ?, ?, ?, ?)",
        (
            (
                generation.generation_id,
                generation.mode,
                generation.catalog_revision_id,
                barter.barter_id,
                requirement.item_id,
                requirement.quantity,
            )
            for barter in generation.barters
            for requirement in barter.requirements
        ),
    )
    connection.executemany(
        "INSERT INTO economy_fees("
        "generation_id, mode, catalog_revision_id, fee_id, item_id, count, fee_rub, "
        "missing_reason, evidence_json, base_price_rub, sell_price_rub, require_all, formula_version"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?)",
        (
            (
                generation.generation_id,
                generation.mode,
                generation.catalog_revision_id,
                fee.fee_id,
                fee.item_id,
                fee.count,
                fee.fee_rub,
                fee.missing_reason,
                fee.base_price_rub,
                fee.sell_price_rub,
                int(fee.require_all),
                fee.formula_version,
            )
            for fee in generation.fees
        ),
    )
    connection.executemany(
        "INSERT INTO economy_price_history("
        "generation_id, mode, catalog_revision_id, item_id, source, observed_at, "
        "unit_price_rub, missing_reason, offer_count, evidence_json"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}')",
        (
            (
                generation.generation_id,
                generation.mode,
                generation.catalog_revision_id,
                point.item_id,
                point.source,
                point.observed_at,
                point.unit_price_rub,
                point.missing_reason,
                point.offer_count,
            )
            for point in generation.price_history
        ),
    )
    connection.executemany(
        "INSERT INTO economy_trader_sell_offers("
        "generation_id, mode, catalog_revision_id, offer_id, item_id, trader_id, "
        "price_rub, original_price, currency, legal, missing_reason, unavailable_reason, evidence_json"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}')",
        (
            (
                generation.generation_id,
                generation.mode,
                generation.catalog_revision_id,
                offer.offer_id,
                offer.item_id,
                offer.trader_id,
                offer.price_rub,
                offer.original_price,
                offer.currency,
                int(offer.legal),
                offer.missing_reason,
                offer.unavailable_reason,
            )
            for offer in generation.trader_sell_offers
        ),
    )


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
