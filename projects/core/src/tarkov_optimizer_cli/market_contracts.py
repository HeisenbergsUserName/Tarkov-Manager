"""Typed, presentation-neutral contracts for Market Intelligence.

The module is deliberately free of persistence, networking, and CLI concerns.
Every missing numeric fact is represented by ``None`` plus a stable reason; a
different mode's value is never a fallback.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType
from typing import Literal, cast

from tarkov_optimizer_cli.economy import EconomyGraph, GameMode, PlayerProfile
from tarkov_optimizer_cli.economy_evidence import HistoryReader, PublishedPriceHistoryPoint
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.economy_sell import TraderSellOffer

MARKET_ANALYSIS_SCHEMA_VERSION = 2
FIXED_MODES: tuple[GameMode, ...] = ("pve", "pvp", "pvps")

type MarketAnalysisKind = Literal["market_radar", "market_price_gap"]
type MarketAnalysisStatus = Literal["complete", "partial", "failed"]
type MarketPriceBasis = Literal["last_low", "robust_history", "acquisition_cost"]
type ConfidenceLevel = Literal["very_low", "low", "medium", "high", "very_high", "unavailable"]


@dataclass(frozen=True, slots=True)
class MarketFilters:
    query: str = ""
    category_ids: tuple[str, ...] = ()
    min_price_rub: int | None = None
    min_offer_count: int = 0
    min_confidence: ConfidenceLevel = "very_low"
    flea_state: Literal["any", "available", "no_flea", "missing"] = "any"

    def __post_init__(self) -> None:
        if not isinstance(self.query, str):
            raise ValueError("query must be text")
        categories = tuple(sorted({_stable(value, "category_id") for value in self.category_ids}))
        if self.min_price_rub is not None:
            _nonnegative(self.min_price_rub, "min_price_rub")
        _nonnegative(self.min_offer_count, "min_offer_count")
        if self.min_confidence not in {"very_low", "low", "medium", "high", "very_high", "unavailable"}:
            raise ValueError("unsupported confidence filter")
        if self.flea_state not in {"any", "available", "no_flea", "missing"}:
            raise ValueError("unsupported flea state filter")
        object.__setattr__(self, "query", " ".join(self.query.split()).casefold())
        object.__setattr__(self, "category_ids", categories)

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "categoryIds": list(self.category_ids),
            "minPriceRUB": self.min_price_rub,
            "minOfferCount": self.min_offer_count,
            "minConfidence": self.min_confidence,
            "fleaState": self.flea_state,
        }


@dataclass(frozen=True, slots=True)
class MarketItemFact:
    item_id: str
    names: tuple[tuple[str, str], ...] = ()
    category_ids: tuple[str, ...] = ()
    no_flea: bool = False
    min_player_level: int | None = None
    last_low_price_rub: int | None = None
    avg_24h_price_rub: int | None = None
    offer_count: int | None = None
    base_price_rub: int | None = None
    flea_missing_reason: str | None = None
    trader_sell_offers: tuple[TraderSellOffer, ...] = ()
    history: tuple[PublishedPriceHistoryPoint, ...] = ()

    def __post_init__(self) -> None:
        _stable(self.item_id, "item_id")
        if not isinstance(self.no_flea, bool):
            raise ValueError("no_flea must be bool")
        if self.min_player_level is not None:
            _nonnegative(self.min_player_level, "min_player_level")
        names = tuple(sorted((_stable(locale, "locale"), _stable(name, "name")) for locale, name in self.names))
        if len({locale for locale, _name in names}) != len(names):
            raise ValueError("names must have unique locales")
        categories = tuple(sorted({_stable(value, "category_id") for value in self.category_ids}))
        for field_name in ("last_low_price_rub", "avg_24h_price_rub", "base_price_rub"):
            value = getattr(self, field_name)
            if value is not None:
                _positive(value, field_name)
        if self.offer_count is not None:
            _nonnegative(self.offer_count, "offer_count")
        if self.flea_missing_reason is not None:
            _stable(self.flea_missing_reason, "flea_missing_reason")
        if self.no_flea and (self.last_low_price_rub is not None or self.avg_24h_price_rub is not None):
            raise ValueError("no_flea item cannot expose flea prices")
        object.__setattr__(self, "names", names)
        object.__setattr__(self, "category_ids", categories)
        object.__setattr__(
            self,
            "trader_sell_offers",
            tuple(sorted(self.trader_sell_offers, key=lambda row: (row.offer_id, row.trader_id))),
        )
        object.__setattr__(
            self,
            "history",
            tuple(sorted(self.history, key=lambda row: (row.observed_at, row.source))),
        )

    @property
    def search_text(self) -> str:
        return " ".join((self.item_id, *(name for _locale, name in self.names))).casefold()

    def name(self, locale: str) -> str:
        labels = dict(self.names)
        return labels.get(locale) or labels.get("en") or labels.get("zh-CN") or self.item_id


@dataclass(frozen=True, slots=True)
class MarketModeSnapshot:
    mode: GameMode
    context: ComputationContext
    source_utc: str
    items: tuple[MarketItemFact, ...]
    graph: EconomyGraph
    profile: PlayerProfile | None
    history_reader: HistoryReader | None = field(default=None, compare=False, repr=False)
    window_reader: Callable[[str, str, str, str], MarketWindow] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.mode not in FIXED_MODES or self.context.mode != self.mode or self.graph.mode != self.mode:
            raise ValueError("snapshot mode/context/graph must match")
        _stable(self.source_utc, "source_utc")
        ordered = tuple(sorted(self.items, key=lambda row: row.item_id))
        if len({row.item_id for row in ordered}) != len(ordered):
            raise ValueError("snapshot items must be unique")
        object.__setattr__(self, "items", ordered)

    @property
    def item_map(self) -> Mapping[str, MarketItemFact]:
        return MappingProxyType({row.item_id: row for row in self.items})


@dataclass(frozen=True, slots=True)
class MarketConfidence:
    score: Decimal | None
    level: ConfidenceLevel
    components: tuple[tuple[str, Decimal], ...] = ()
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "score": _decimal_text(self.score),
            "level": self.level,
            "components": {key: _decimal_text(value) for key, value in self.components},
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class MarketWindow:
    summary: MarketHistorySummary
    latest: str | None
    low_24h: int | None
    high_24h: int | None
    change_48h: str | None


@dataclass(frozen=True, slots=True)
class MarketHistorySummary:
    analysis_start_utc: str
    analysis_end_utc: str
    expected_buckets: int
    occupied_price_buckets: int
    occupied_offer_buckets: int
    robust_center_price_rub: int | None
    p10_price_rub: int | None
    p90_price_rub: int | None
    price_coverage: Decimal
    span_coverage: Decimal
    offer_count_coverage: Decimal
    median_offer_count: int | None
    mean_offer_count: Decimal | None
    volatility_percent: Decimal | None
    outlier_count: int
    basis_usable: bool
    missing_reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "analysisStartUTC": self.analysis_start_utc,
            "analysisEndUTC": self.analysis_end_utc,
            "bucketSeconds": 7200,
            "expectedBuckets": self.expected_buckets,
            "occupiedPriceBuckets": self.occupied_price_buckets,
            "occupiedOfferBuckets": self.occupied_offer_buckets,
            "robustCenterPriceRUB": self.robust_center_price_rub,
            "p10PriceRUB": self.p10_price_rub,
            "p90PriceRUB": self.p90_price_rub,
            "priceCoverage": _decimal_text(self.price_coverage),
            "spanCoverage": _decimal_text(self.span_coverage),
            "offerCountCoverage": _decimal_text(self.offer_count_coverage),
            "medianOfferCount": self.median_offer_count,
            "meanOfferCount": _decimal_text(self.mean_offer_count),
            "volatilityPercent": _decimal_text(self.volatility_percent),
            "outlierCount": self.outlier_count,
            "basisUsable": self.basis_usable,
            "missingReason": self.missing_reason,
        }


@dataclass(frozen=True, slots=True)
class MarketAnalysis:
    kind: MarketAnalysisKind
    status: MarketAnalysisStatus
    request: Mapping[str, object]
    contexts: tuple[ComputationContext, ...]
    payload: Mapping[str, object]
    warnings: tuple[str, ...] = field(default_factory=tuple)
    schema_version: int = MARKET_ANALYSIS_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.kind not in {"market_radar", "market_price_gap"}:
            raise ValueError("unsupported market analysis kind")
        if self.status not in {"complete", "partial", "failed"}:
            raise ValueError("unsupported market analysis status")
        contexts = tuple(self.contexts)
        if len(contexts) != 1:
            raise ValueError("market analysis requires exactly one mode")
        request = _json_object(self.request)
        payload = _json_object(self.payload)
        warnings = tuple(sorted({_stable(value, "warning") for value in self.warnings}))
        object.__setattr__(self, "contexts", contexts)
        object.__setattr__(self, "request", request)
        object.__setattr__(self, "payload", payload)
        object.__setattr__(self, "warnings", warnings)

    @property
    def identity(self) -> str:
        return _digest(
            {
                "schemaVersion": self.schema_version,
                "kind": self.kind,
                "request": self.request,
                "contexts": [row.as_dict() for row in self.contexts],
                "payload": self.payload,
            }
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": self.schema_version,
            "kind": self.kind,
            "status": self.status,
            "networkRequested": False,
            "analysisId": self.identity,
            "request": _json_ready(self.request),
            "contexts": [row.as_dict() for row in self.contexts],
            "contextIdentities": [row.identity for row in self.contexts],
            "warnings": list(self.warnings),
            "calculationContract": {
                "marketRulesVersion": "market-intelligence-v2",
                "historyBucketSeconds": 7200,
                "rounding": "ROUND_HALF_UP",
                "missingValues": "null_with_reason",
                "modes": [self.contexts[0].mode],
            },
            "result": _json_ready(self.payload),
        }


def _json_object(value: Mapping[str, object]) -> Mapping[str, object]:
    try:
        decoded = json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    except (TypeError, ValueError) as error:
        raise ValueError("market contract values must be JSON objects") from error
    if not isinstance(decoded, dict):
        raise ValueError("market contract values must be JSON objects")
    return cast(Mapping[str, object], MappingProxyType(decoded))


def _json_ready(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(child) for key, child in value.items()}
    if isinstance(value, tuple):
        return [_json_ready(child) for child in value]
    return value


def _digest(value: object) -> str:
    canonical = json.dumps(_json_ready(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _decimal_text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _stable(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field_name} must be non-empty trimmed text")
    return value


def _positive(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _nonnegative(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a nonnegative integer")
    return value


__all__ = [
    "FIXED_MODES",
    "MARKET_ANALYSIS_SCHEMA_VERSION",
    "ConfidenceLevel",
    "MarketAnalysis",
    "MarketConfidence",
    "MarketFilters",
    "MarketHistorySummary",
    "MarketItemFact",
    "MarketModeSnapshot",
    "MarketPriceBasis",
]
