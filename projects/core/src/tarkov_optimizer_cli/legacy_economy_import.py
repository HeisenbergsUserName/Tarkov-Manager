"""Versioned, read-only preflight for deferred legacy Economy configuration.

This module defines a clean-room migration contract.  It does not infer shapes
from legacy implementation code and never writes either source files or SQLite.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, cast

from tarkov_optimizer_cli.acquisition_pricing import select_flea_price
from tarkov_optimizer_cli.economy_publisher import normalize_generation
from tarkov_optimizer_cli.errors import AppError, validation_error

OPTIMIZER_PRICE_CONTRACT: Final = "tarkov-optimizer/optimizer-prices"
OPTIMIZER_PRICE_SCHEMA_VERSION: Final = 1
ACQUISITION_SCHEMA_VERSION: Final = 1
MODES: Final = frozenset({"pve", "pvp", "pvps"})
MAX_RUB: Final = 9_223_372_036_854_775_807
MAX_COUNT: Final = 2_147_483_647

Disposition = Literal["imported", "deferred", "ignored", "blocked"]


@dataclass(frozen=True, slots=True)
class StagedConfigFile:
    relative_path: str
    sha256: str
    domain: Literal["optimizer_prices", "acquisition"]
    disposition: Disposition
    reason: str


@dataclass(frozen=True, slots=True)
class PriceEvidence:
    mode: str
    item_id: str
    last_low_price: int | None
    avg_24h_price: int | None
    last_offer_count: int | None
    updated: str | None
    source: Literal["optimizer_prices", "acquisition"]
    source_file: str
    priority: int


@dataclass(frozen=True, slots=True)
class AcquisitionDocument:
    mode: str
    generation_id: str
    content_id: str
    fetched_at: str
    canonical_json: str
    source_file: str


@dataclass(frozen=True, slots=True)
class TypedPublisherPayload:
    """Immutable canonical JSON that ``EconomyGenerationPublisher.publish`` accepts."""

    mode: str
    generation_id: str
    canonical_json: str

    def as_dict(self) -> dict[str, object]:
        return cast(dict[str, object], json.loads(self.canonical_json))


@dataclass(frozen=True, slots=True)
class LegacyEconomyPreflight:
    contract_version: str
    catalog_revision_id: str
    files: tuple[StagedConfigFile, ...]
    selected_prices: tuple[PriceEvidence, ...]
    acquisition_documents: tuple[AcquisitionDocument, ...]
    publisher_payloads: tuple[TypedPublisherPayload, ...]
    diagnostics: tuple[Mapping[str, object], ...]

    @property
    def publishable(self) -> bool:
        return not any(item.disposition == "blocked" for item in self.files)

    def disposition_counts(self) -> dict[str, int]:
        counts = Counter(item.disposition for item in self.files)
        return {key: counts.get(key, 0) for key in ("imported", "deferred", "ignored", "blocked")}


def preflight_legacy_economy(
    source: Path,
    *,
    catalog_revision_id: str,
    catalog_item_ids: frozenset[str],
) -> LegacyEconomyPreflight:
    """Inspect supported config files and return deterministic, zero-write staging."""
    root = _validated_root(source)
    revision_id = _stable_id(catalog_revision_id, "catalogRevisionId")
    if not catalog_item_ids or any(not isinstance(item_id, str) or not item_id for item_id in catalog_item_ids):
        raise validation_error("catalog_binding_invalid", "Catalog 绑定必须包含稳定的 item ID。")

    staged_files: list[StagedConfigFile] = []
    diagnostics: list[Mapping[str, object]] = []
    evidence: list[PriceEvidence] = []
    documents: list[AcquisitionDocument] = []
    publisher_payloads: list[TypedPublisherPayload] = []
    config = root / "config"

    if config.is_dir():
        for path in sorted(config.glob("optimizer_prices*.json"), key=lambda item: item.as_posix()):
            _assert_regular_inside(root, path)
            relative = _relative(root, path)
            digest = _sha256_file(path)
            try:
                payload = _load_json(path)
                parsed = _parse_optimizer_prices(payload, relative, catalog_item_ids)
            except _DeferredContract as error:
                staged_files.append(StagedConfigFile(relative, digest, "optimizer_prices", "deferred", error.reason))
            except _BlockedContract as error:
                staged_files.append(StagedConfigFile(relative, digest, "optimizer_prices", "blocked", error.reason))
                diagnostics.extend(error.diagnostics)
            else:
                staged_files.append(StagedConfigFile(relative, digest, "optimizer_prices", "imported", "contract_v1"))
                evidence.extend(parsed)

    acquisition = config / "acquisition"
    if acquisition.is_dir():
        _assert_directory_inside(root, acquisition)
        referenced_numeric: set[Path] = set()
        for mode in sorted(MODES):
            current = acquisition / mode / "current.json"
            if not current.exists():
                continue
            _assert_regular_inside(root, current)
            current_relative = _relative(root, current)
            current_digest = _sha256_file(current)
            try:
                manifest = _parse_current_manifest(_load_json(current), mode)
            except _BlockedContract as error:
                staged_files.append(
                    StagedConfigFile(current_relative, current_digest, "acquisition", "blocked", error.reason)
                )
                diagnostics.extend(error.diagnostics)
                continue
            numeric = acquisition / mode / "generations" / manifest / "numeric.json"
            if not numeric.is_file():
                missing_error = _blocked("active_numeric_missing", current_relative, generationId=manifest)
                staged_files.append(
                    StagedConfigFile(current_relative, current_digest, "acquisition", "blocked", missing_error.reason)
                )
                diagnostics.extend(missing_error.diagnostics)
                continue
            _assert_regular_inside(root, numeric)
            numeric_relative = _relative(root, numeric)
            numeric_digest = _sha256_file(numeric)
            referenced_numeric.add(numeric)
            try:
                document, prices, publisher_payload = _parse_acquisition_numeric(
                    _load_json(numeric), numeric_relative, mode, revision_id, catalog_item_ids
                )
                if document.generation_id != manifest:
                    raise _blocked(
                        "acquisition_generation_mismatch",
                        numeric_relative,
                        expectedGenerationId=manifest,
                        actualGenerationId=document.generation_id,
                    )
            except _BlockedContract as error:
                staged_files.extend(
                    (
                        StagedConfigFile(
                            current_relative, current_digest, "acquisition", "blocked", "active_numeric_blocked"
                        ),
                        StagedConfigFile(numeric_relative, numeric_digest, "acquisition", "blocked", error.reason),
                    )
                )
                diagnostics.extend(error.diagnostics)
                continue
            staged_files.extend(
                (
                    StagedConfigFile(
                        current_relative, current_digest, "acquisition", "imported", "active_pointer_schema_1_or_2"
                    ),
                    StagedConfigFile(
                        numeric_relative, numeric_digest, "acquisition", "imported", "numeric_schema_1_or_2"
                    ),
                )
            )
            documents.append(document)
            evidence.extend(prices)
            publisher_payloads.append(publisher_payload)

        for path in sorted(acquisition.rglob("*"), key=lambda item: item.as_posix()):
            if not path.is_file() or path.name == "current.json" or path in referenced_numeric:
                continue
            _assert_regular_inside(root, path)
            relative = _relative(root, path)
            if path.name.startswith("labels_") and path.suffix == ".json":
                disposition: Disposition = "ignored"
                reason = "presentation_only"
            else:
                disposition = "deferred"
                reason = "not_active_numeric_generation"
            staged_files.append(StagedConfigFile(relative, _sha256_file(path), "acquisition", disposition, reason))

    selected, conflict_files, conflict_diagnostics = _select_prices(evidence)
    diagnostics.extend(conflict_diagnostics)
    if conflict_files:
        staged_files = [
            StagedConfigFile(row.relative_path, row.sha256, row.domain, "blocked", "same_priority_conflict")
            if row.relative_path in conflict_files
            else row
            for row in staged_files
        ]
    staged_files.sort(key=lambda row: (row.relative_path, row.domain, row.disposition, row.reason))
    diagnostics.sort(key=_diagnostic_key)
    publishable = not any(row.disposition == "blocked" for row in staged_files)
    return LegacyEconomyPreflight(
        contract_version="legacy-economy-preflight-v1",
        catalog_revision_id=revision_id,
        files=tuple(staged_files),
        selected_prices=tuple(selected if publishable else ()),
        acquisition_documents=(
            tuple(sorted(documents, key=lambda row: (row.mode, row.generation_id))) if publishable else ()
        ),
        publisher_payloads=(
            tuple(sorted(publisher_payloads, key=lambda row: (row.mode, row.generation_id))) if publishable else ()
        ),
        diagnostics=tuple(diagnostics),
    )


class _DeferredContract(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason


class _BlockedContract(Exception):
    def __init__(self, reason: str, diagnostics: list[Mapping[str, object]]) -> None:
        self.reason = reason
        self.diagnostics = diagnostics


def _parse_optimizer_prices(
    payload: object,
    relative: str,
    catalog_item_ids: frozenset[str],
) -> tuple[PriceEvidence, ...]:
    value = _mapping(payload, relative)
    if value.get("contract") != OPTIMIZER_PRICE_CONTRACT:
        raise _DeferredContract("unversioned_or_unknown_contract")
    version = value.get("schemaVersion")
    if isinstance(version, bool) or version != OPTIMIZER_PRICE_SCHEMA_VERSION:
        raise _DeferredContract("unsupported_schema_version")
    mode = _mode(value.get("gameMode"), relative)
    fetched_at = _utc_timestamp(value.get("sourceFetchedAt"), "sourceFetchedAt", relative)
    raw_prices = value.get("prices")
    if not isinstance(raw_prices, list):
        raise _blocked("prices_invalid", relative, field="prices")
    result: list[PriceEvidence] = []
    seen: dict[str, PriceEvidence] = {}
    for index, raw in enumerate(raw_prices):
        row = _mapping_or_block(raw, relative, f"prices[{index}]")
        item_id = _stable_id_or_block(row.get("itemId"), "itemId", relative)
        if item_id not in catalog_item_ids:
            raise _blocked("economy_item_orphan", relative, itemId=item_id)
        evidence = _price_evidence(row, mode, item_id, "optimizer_prices", relative, 100, fetched_at)
        existing = seen.get(item_id)
        if existing is not None and existing != evidence:
            raise _blocked("optimizer_price_conflict", relative, itemId=item_id)
        seen[item_id] = evidence
    result.extend(seen[key] for key in sorted(seen))
    return tuple(result)


def _parse_current_manifest(payload: object, expected_mode: str) -> str:
    value = _mapping_or_block(payload, "current.json", "root")
    if set(value) != {"schemaVersion", "generationId"}:
        raise _blocked("acquisition_current_fields_invalid", "current.json", mode=expected_mode)
    version = value.get("schemaVersion")
    if isinstance(version, bool) or version not in {1, 2}:
        raise _blocked("acquisition_schema_unsupported", "current.json", field="schemaVersion")
    return _stable_id_or_block(value.get("generationId"), "generationId", "current.json")


def _parse_acquisition_numeric(
    payload: object,
    relative: str,
    expected_mode: str,
    catalog_revision_id: str,
    catalog_item_ids: frozenset[str],
) -> tuple[AcquisitionDocument, tuple[PriceEvidence, ...], TypedPublisherPayload]:
    value = _mapping_or_block(payload, relative, "root")
    version = value.get("schemaVersion")
    if isinstance(version, bool) or version not in {1, 2}:
        raise _blocked("acquisition_schema_unsupported", relative, field="schemaVersion")
    mode = _mode(value.get("gameMode"), relative)
    if mode != expected_mode or value.get("sourceMode") != mode:
        raise _blocked("acquisition_mode_mismatch", relative, expectedMode=expected_mode)
    generation_id = _stable_id_or_block(value.get("generationId"), "generationId", relative)
    content_id = _stable_id_or_block(value.get("contentId"), "contentId", relative)
    fetched_at = _utc_timestamp(value.get("fetchedAt"), "fetchedAt", relative)
    data = _mapping_or_block(value.get("data"), relative, "data")
    canonical_data = _canonical_json(data)
    expected_content_id = hashlib.sha256(canonical_data.encode("utf-8")).hexdigest()
    if content_id != expected_content_id:
        raise _blocked("acquisition_content_hash_mismatch", relative, expectedContentId=expected_content_id)
    keyed_containers = {
        name: _mapping_or_block(data.get(name), relative, name) for name in ("items", "traders", "tasks")
    }
    barter_container = _list_or_block(data.get("barters"), "barters", relative)
    counts = _mapping_or_block(value.get("counts"), relative, "counts")
    for name, rows in (*keyed_containers.items(), ("barters", barter_container)):
        if _bounded_integer(counts.get(name), f"counts.{name}", relative, minimum=0, maximum=MAX_COUNT) != len(rows):
            raise _blocked("acquisition_count_mismatch", relative, field=name)

    item_rows = _keyed_rows(data.get("items"), "id", relative, "items")
    trader_rows = _keyed_rows(data.get("traders"), "id", relative, "traders")
    task_rows = _keyed_rows(data.get("tasks"), "id", relative, "tasks")
    barter_rows = _unique_rows(barter_container, "id", relative, "barters")
    item_ids = frozenset(item_rows)
    if item_ids - catalog_item_ids:
        raise _blocked("economy_item_orphan", relative, itemIds=sorted(item_ids - catalog_item_ids))
    trader_ids = frozenset(trader_rows)
    task_ids = frozenset(task_rows)
    for item_id, row in item_rows.items():
        _validate_item_references(row, item_id, relative, catalog_item_ids, trader_ids, task_ids)
    for trader_id, row in trader_rows.items():
        _validate_trader_references(row, trader_id, relative, catalog_item_ids)
    for task_id, row in task_rows.items():
        _validate_task_references(row, task_id, relative, task_ids)
    for barter_id, row in barter_rows.items():
        _validate_barter(row, barter_id, relative, catalog_item_ids, trader_ids, task_ids)

    prices = tuple(
        _price_evidence(row, mode, item_id, "acquisition", relative, 200, fetched_at)
        for item_id, row in sorted(item_rows.items())
    )
    typed = _publisher_payload(
        generation_id,
        catalog_revision_id,
        mode,
        fetched_at,
        item_rows,
        barter_rows,
        catalog_item_ids,
        relative,
    )
    document = AcquisitionDocument(mode, generation_id, content_id, fetched_at, _canonical_json(value), relative)
    return document, prices, typed


def _price_evidence(
    row: Mapping[str, Any],
    mode: str,
    item_id: str,
    source: Literal["optimizer_prices", "acquisition"],
    relative: str,
    priority: int,
    default_updated: str,
) -> PriceEvidence:
    last_low = _optional_positive_integer(row.get("lastLowPrice"), "lastLowPrice", relative, MAX_RUB)
    avg_24h = _optional_positive_integer(row.get("avg24hPrice"), "avg24hPrice", relative, MAX_RUB)
    offer_count = _optional_integer(row.get("lastOfferCount"), "lastOfferCount", relative, 0, MAX_COUNT)
    updated_raw = row.get("updated")
    updated = default_updated if updated_raw is None else _utc_timestamp(updated_raw, "updated", relative)
    return PriceEvidence(mode, item_id, last_low, avg_24h, offer_count, updated, source, relative, priority)


def _validate_barter(
    row: Mapping[str, Any],
    barter_id: str,
    relative: str,
    catalog_item_ids: frozenset[str],
    trader_ids: frozenset[str],
    task_ids: frozenset[str],
) -> None:
    output = _mapping_or_block(row.get("offeredItem"), relative, f"barters.{barter_id}.offeredItem")
    output_id = _stable_id_or_block(output.get("item"), "item", relative)
    _bounded_integer(output.get("count"), "offeredItem.count", relative, minimum=1, maximum=MAX_COUNT)
    requirements = _list_or_block(row.get("requiredItems"), "requiredItems", relative)
    if not requirements:
        raise _blocked("barter_requirements_missing", relative, barterId=barter_id)
    referenced = {output_id}
    for index, raw in enumerate(requirements):
        requirement = _mapping_or_block(raw, relative, f"requiredItems[{index}]")
        referenced.add(_stable_id_or_block(requirement.get("item"), "item", relative))
        _bounded_integer(requirement.get("count"), "requiredItems.count", relative, minimum=1, maximum=MAX_COUNT)
    missing = sorted(referenced - catalog_item_ids)
    if missing:
        raise _blocked("barter_item_orphan", relative, barterId=barter_id, itemIds=missing)
    trader_id = _stable_id_or_block(row.get("trader"), "trader", relative)
    if trader_id not in trader_ids:
        raise _blocked("barter_trader_orphan", relative, barterId=barter_id, traderId=trader_id)
    task_unlock = row.get("taskUnlock")
    if task_unlock is not None:
        task_id = _stable_id_or_block(task_unlock, "taskUnlock", relative)
        if task_id not in task_ids:
            raise _blocked("barter_task_orphan", relative, barterId=barter_id, taskId=task_id)
    for field in ("minTraderLevel", "buyLimit", "restockAmount"):
        _optional_integer(row.get(field), field, relative, 1, MAX_COUNT)


def _validate_item_references(
    row: Mapping[str, Any],
    item_id: str,
    relative: str,
    catalog_item_ids: frozenset[str],
    trader_ids: frozenset[str],
    task_ids: frozenset[str],
) -> None:
    _optional_integer(row.get("basePrice"), "basePrice", relative, 0, MAX_RUB)
    _optional_integer(row.get("minLevelForFlea"), "minLevelForFlea", relative, 0, 10_000)
    _price_evidence(row, "pve", item_id, "acquisition", relative, 200, "1970-01-01T00:00:00Z")
    raw_types = row.get("types", [])
    if not isinstance(raw_types, list) or any(not isinstance(value, str) or not value for value in raw_types):
        raise _blocked("item_types_invalid", relative, itemId=item_id)
    for field in ("containsItems",):
        values = row.get(field, [])
        if not isinstance(values, list):
            raise _blocked("item_references_invalid", relative, itemId=item_id, field=field)
        for index, raw in enumerate(values):
            reference = _mapping_or_block(raw, relative, f"{field}[{index}]")
            target = _stable_id_or_block(reference.get("item"), "item", relative)
            _bounded_integer(reference.get("count"), "count", relative, minimum=1, maximum=MAX_COUNT)
            _require_reference(target, catalog_item_ids, "item_reference_orphan", relative, itemId=item_id)

    properties = row.get("properties")
    if properties is not None:
        properties_value = _mapping_or_block(properties, relative, "properties")
        for field in ("baseItem", "defaultPreset"):
            raw_target = properties_value.get(field)
            if raw_target is not None:
                _require_reference(
                    _stable_id_or_block(raw_target, field, relative),
                    catalog_item_ids,
                    "item_reference_orphan",
                    relative,
                    itemId=item_id,
                )
        if "default" in properties_value and not isinstance(properties_value["default"], bool):
            raise _blocked("boolean_invalid", relative, itemId=item_id, field="properties.default")

    for field, validator in (("buyFromTrader", _validate_buy_offer), ("sellToTrader", _validate_sell_offer)):
        offers = row.get(field, [])
        if not isinstance(offers, list):
            raise _blocked("trader_offers_invalid", relative, itemId=item_id, field=field)
        for index, raw in enumerate(offers):
            offer = _mapping_or_block(raw, relative, f"{field}[{index}]")
            validator(offer, item_id, relative, catalog_item_ids, trader_ids, task_ids)


def _validate_buy_offer(
    offer: Mapping[str, Any],
    item_id: str,
    relative: str,
    catalog_item_ids: frozenset[str],
    trader_ids: frozenset[str],
    task_ids: frozenset[str],
) -> None:
    trader_id = _stable_id_or_block(offer.get("trader"), "trader", relative)
    _require_reference(trader_id, trader_ids, "trader_reference_orphan", relative, itemId=item_id)
    currency_item = _stable_id_or_block(offer.get("currencyItem"), "currencyItem", relative)
    _require_reference(currency_item, catalog_item_ids, "item_reference_orphan", relative, itemId=item_id)
    _stable_id_or_block(offer.get("currency"), "currency", relative)
    _bounded_integer(offer.get("price"), "price", relative, minimum=0, maximum=MAX_RUB)
    _bounded_integer(offer.get("priceRUB"), "priceRUB", relative, minimum=0, maximum=MAX_RUB)
    _bounded_integer(offer.get("minTraderLevel"), "minTraderLevel", relative, minimum=1, maximum=MAX_COUNT)
    _optional_integer(offer.get("buyLimit"), "buyLimit", relative, 1, MAX_COUNT)
    _optional_integer(offer.get("restockAmount"), "restockAmount", relative, 1, MAX_COUNT)
    task_id = offer.get("taskUnlock")
    if task_id is not None:
        task = _stable_id_or_block(task_id, "taskUnlock", relative)
        _require_reference(task, task_ids, "task_reference_orphan", relative, itemId=item_id)


def _validate_sell_offer(
    offer: Mapping[str, Any],
    item_id: str,
    relative: str,
    catalog_item_ids: frozenset[str],
    trader_ids: frozenset[str],
    _task_ids: frozenset[str],
) -> None:
    trader_id = _stable_id_or_block(offer.get("trader"), "trader", relative)
    _require_reference(trader_id, trader_ids, "trader_reference_orphan", relative, itemId=item_id)
    currency_item = _stable_id_or_block(offer.get("currencyItem"), "currencyItem", relative)
    _require_reference(currency_item, catalog_item_ids, "item_reference_orphan", relative, itemId=item_id)
    _stable_id_or_block(offer.get("currency"), "currency", relative)
    _bounded_integer(offer.get("price"), "price", relative, minimum=0, maximum=MAX_RUB)
    _bounded_integer(offer.get("priceRUB"), "priceRUB", relative, minimum=0, maximum=MAX_RUB)


def _validate_trader_references(
    row: Mapping[str, Any],
    trader_id: str,
    relative: str,
    catalog_item_ids: frozenset[str],
) -> None:
    for field in ("buyAllowed", "buyProhibited"):
        policy = row.get(field)
        if policy is None:
            continue
        value = _mapping_or_block(policy, relative, field)
        items = value.get("items", [])
        if not isinstance(items, list):
            raise _blocked("trader_policy_invalid", relative, traderId=trader_id, field=field)
        for target in items:
            item_id = _stable_id_or_block(target, "item", relative)
            _require_reference(item_id, catalog_item_ids, "item_reference_orphan", relative, traderId=trader_id)


def _validate_task_references(
    row: Mapping[str, Any],
    task_id: str,
    relative: str,
    task_ids: frozenset[str],
) -> None:
    requirements = row.get("taskRequirements", [])
    if not isinstance(requirements, list):
        raise _blocked("task_requirements_invalid", relative, taskId=task_id)
    for index, raw in enumerate(requirements):
        requirement = _mapping_or_block(raw, relative, f"taskRequirements[{index}]")
        required_task = _stable_id_or_block(requirement.get("task"), "task", relative)
        _require_reference(required_task, task_ids, "task_reference_orphan", relative, taskId=task_id)


def _require_reference(
    identity: str,
    identities: frozenset[str],
    code: str,
    relative: str,
    **details: object,
) -> None:
    if identity not in identities:
        raise _blocked(code, relative, targetId=identity, **details)


def _publisher_payload(
    generation_id: str,
    catalog_revision_id: str,
    mode: str,
    fetched_at: str,
    item_rows: Mapping[str, Mapping[str, Any]],
    barter_rows: Mapping[str, Mapping[str, Any]],
    catalog_item_ids: frozenset[str],
    relative: str,
) -> TypedPublisherPayload:
    quotes: list[dict[str, object]] = []
    trader_sells: list[dict[str, object]] = []
    for item_id, item in sorted(item_rows.items()):
        last_low = _optional_positive_integer(item.get("lastLowPrice"), "lastLowPrice", relative, MAX_RUB)
        avg_24h = _optional_positive_integer(item.get("avg24hPrice"), "avg24hPrice", relative, MAX_RUB)
        offer_count = _optional_integer(item.get("lastOfferCount"), "lastOfferCount", relative, 0, MAX_COUNT)
        selected = select_flea_price(
            mode,
            "smart",
            last_low_price_rub=last_low,
            avg_24h_price_rub=avg_24h,
            offer_count=offer_count,
        )
        raw_types = cast(list[object], item.get("types", []))
        no_flea = "noFlea" in raw_types
        quotes.append(
            {
                "itemId": item_id,
                "source": "flea",
                "evidenceKey": "lastLowPrice",
                "unitPriceRUB": selected.price_rub,
                "missingReason": None if selected.price_rub is not None else "flea_prices_missing",
                "lastLowPriceRUB": last_low,
                "avg24hPriceRUB": avg_24h,
                "offerCount": offer_count,
                "minPlayerLevel": _optional_integer(
                    item.get("minLevelForFlea"), "minLevelForFlea", relative, 0, 10_000
                ),
                "noFlea": no_flea,
            }
        )
        for offer in _deduplicated_mappings(item.get("buyFromTrader", []), "buyFromTrader", relative):
            trader_id = cast(str, offer["trader"])
            price_rub = cast(int | None, offer.get("priceRUB"))
            evidence_key = f"legacy-buy:{_sha256_text(_canonical_json(offer))[:24]}"
            quotes.append(
                {
                    "itemId": item_id,
                    "source": "trader_cash",
                    "evidenceKey": evidence_key,
                    "unitPriceRUB": price_rub,
                    "missingReason": None if price_rub is not None else "trader_price_missing",
                    "traderId": trader_id,
                    "requiredTraderLevel": offer.get("minTraderLevel"),
                    "taskUnlockId": offer.get("taskUnlock"),
                    "allowedEditions": [],
                    "buyLimit": offer.get("buyLimit"),
                }
            )
        for offer in _deduplicated_mappings(item.get("sellToTrader", []), "sellToTrader", relative):
            price_rub = cast(int | None, offer.get("priceRUB"))
            identity = _sha256_text(_canonical_json({"itemId": item_id, **offer}))[:24]
            trader_sells.append(
                {
                    "offerId": f"legacy-sell:{identity}",
                    "itemId": item_id,
                    "traderId": offer["trader"],
                    "priceRUB": price_rub,
                    "originalPrice": offer.get("price"),
                    "currency": offer["currency"],
                    "legal": True,
                    "missingReason": None if price_rub is not None else "trader_sell_price_missing",
                    "unavailableReason": None,
                }
            )

    barters: list[dict[str, object]] = []
    for barter_id, barter in sorted(barter_rows.items()):
        offered = cast(Mapping[str, Any], barter["offeredItem"])
        requirements = _deduplicated_barter_requirements(barter.get("requiredItems"), barter_id, relative)
        barters.append(
            {
                "barterId": barter_id,
                "outputItemId": offered["item"],
                "outputCount": offered["count"],
                "traderId": barter["trader"],
                "requiredTraderLevel": barter.get("minTraderLevel"),
                "taskUnlockId": barter.get("taskUnlock"),
                "allowedEditions": [],
                "buyLimit": barter.get("buyLimit"),
                "requirements": [
                    {"itemId": requirement["item"], "quantity": requirement["count"]} for requirement in requirements
                ],
            }
        )

    raw: dict[str, object] = {
        "generationId": generation_id,
        "catalogRevisionId": catalog_revision_id,
        "mode": mode,
        "sourceFetchedAt": fetched_at,
        "quotes": quotes,
        "barters": barters,
        "fees": [],
        "priceHistory": [],
        "traderSellOffers": trader_sells,
    }
    try:
        normalize_generation(
            raw,
            expected_catalog_revision_id=catalog_revision_id,
            catalog_item_ids=catalog_item_ids,
        )
    except AppError as error:
        raise _blocked(
            "publisher_payload_invalid",
            relative,
            publisherCode=error.code,
        ) from error
    return TypedPublisherPayload(mode, generation_id, _canonical_json(raw))


def _deduplicated_mappings(value: object, field: str, relative: str) -> tuple[Mapping[str, Any], ...]:
    if not isinstance(value, list):
        raise _blocked("array_required", relative, field=field)
    unique: dict[str, Mapping[str, Any]] = {}
    for index, raw in enumerate(value):
        row = _mapping_or_block(raw, relative, f"{field}[{index}]")
        unique[_canonical_json(row)] = row
    return tuple(unique[key] for key in sorted(unique))


def _deduplicated_barter_requirements(
    value: object,
    barter_id: str,
    relative: str,
) -> tuple[Mapping[str, Any], ...]:
    rows = _deduplicated_mappings(value, "requiredItems", relative)
    by_item: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        item_id = cast(str, row["item"])
        if item_id in by_item:
            raise _blocked("barter_requirement_conflict", relative, barterId=barter_id, itemId=item_id)
        by_item[item_id] = row
    return tuple(by_item[key] for key in sorted(by_item))


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _select_prices(
    evidence: list[PriceEvidence],
) -> tuple[list[PriceEvidence], set[str], list[Mapping[str, object]]]:
    by_identity: dict[tuple[str, str], list[PriceEvidence]] = {}
    for row in evidence:
        by_identity.setdefault((row.mode, row.item_id), []).append(row)
    selected: list[PriceEvidence] = []
    conflict_files: set[str] = set()
    diagnostics: list[Mapping[str, object]] = []
    for identity in sorted(by_identity):
        rows = sorted(by_identity[identity], key=lambda row: (-row.priority, row.source_file))
        top_priority = rows[0].priority
        peers = [row for row in rows if row.priority == top_priority]
        values = {(row.last_low_price, row.avg_24h_price, row.last_offer_count, row.updated) for row in peers}
        if len(values) > 1:
            files = sorted(row.source_file for row in peers)
            conflict_files.update(files)
            diagnostics.append(
                {"code": "same_priority_price_conflict", "mode": identity[0], "itemId": identity[1], "files": files}
            )
        else:
            selected.append(peers[0])
    return selected, conflict_files, diagnostics


def _unique_rows(rows: list[object], id_field: str, relative: str, container: str) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    canonical: dict[str, str] = {}
    for index, raw in enumerate(rows):
        row = _mapping_or_block(raw, relative, f"{container}[{index}]")
        identity = _stable_id_or_block(row.get(id_field), id_field, relative)
        encoded = _canonical_json(row)
        if identity in canonical and canonical[identity] != encoded:
            raise _blocked("stable_id_conflict", relative, field=id_field, identity=identity)
        canonical[identity] = encoded
        result[identity] = row
    return result


def _keyed_rows(value: object, id_field: str, relative: str, container: str) -> dict[str, Mapping[str, Any]]:
    mapping = _mapping_or_block(value, relative, container)
    result: dict[str, Mapping[str, Any]] = {}
    for raw_key in sorted(mapping):
        key = _stable_id_or_block(raw_key, f"{container} key", relative)
        row = _mapping_or_block(mapping[raw_key], relative, f"{container}.{key}")
        record_id = _stable_id_or_block(row.get(id_field), id_field, relative)
        if key != record_id:
            raise _blocked("key_record_id_mismatch", relative, container=container, key=key, recordId=record_id)
        result[key] = row
    return result


def _mapping(value: object, relative: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise _BlockedContract("json_root_invalid", [{"code": "json_root_invalid", "file": relative}])
    return value


def _mapping_or_block(value: object, relative: str, field: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise _blocked("object_required", relative, field=field)
    return value


def _list_or_block(value: object, field: str, relative: str) -> list[object]:
    if not isinstance(value, list):
        raise _blocked("array_required", relative, field=field)
    return value


def _mode(value: object, relative: str) -> str:
    if not isinstance(value, str) or value not in MODES:
        raise _blocked("mode_invalid", relative, field="gameMode")
    return value


def _stable_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise validation_error("stable_id_invalid", f"{field} 必须是非空字符串。", field=field)
    return value.strip()


def _stable_id_or_block(value: object, field: str, relative: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _blocked("stable_id_invalid", relative, field=field)
    return value.strip()


def _optional_positive_integer(value: object, field: str, relative: str, maximum: int) -> int | None:
    if value is None:
        return None
    return _bounded_integer(value, field, relative, minimum=1, maximum=maximum)


def _optional_integer(value: object, field: str, relative: str, minimum: int, maximum: int) -> int | None:
    if value is None:
        return None
    return _bounded_integer(value, field, relative, minimum=minimum, maximum=maximum)


def _bounded_integer(value: object, field: str, relative: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise _blocked("integer_invalid", relative, field=field, minimum=minimum, maximum=maximum)
    return value


def _utc_timestamp(value: object, field: str, relative: str) -> str:
    if not isinstance(value, str):
        raise _blocked("utc_timestamp_invalid", relative, field=field)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise _blocked("utc_timestamp_invalid", relative, field=field) from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise _blocked("utc_timestamp_invalid", relative, field=field)
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _blocked(code: str, relative: str, **details: object) -> _BlockedContract:
    return _BlockedContract(code, [{"code": code, "file": relative, **details}])


def _load_json(path: Path) -> object:
    try:
        return json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=_reject_json_constant,
            object_pairs_hook=_unique_json_object,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
        raise _blocked("json_invalid", path.name) from error


def _reject_json_constant(value: str) -> object:
    raise ValueError(value)


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _validated_root(source: Path) -> Path:
    try:
        root = source.expanduser().resolve(strict=True)
    except OSError as error:
        raise validation_error("legacy_source_missing", "旧资源目录不存在。") from error
    if not root.is_dir():
        raise validation_error("legacy_source_not_directory", "旧资源来源必须是目录。")
    if source.is_symlink():
        raise validation_error("legacy_path_escape", "旧资源根目录不能是符号链接。")
    return root


def _assert_directory_inside(root: Path, path: Path) -> None:
    if path.is_symlink():
        raise validation_error("legacy_path_escape", "旧资源目录不能是符号链接。")
    _assert_inside(root, path)


def _assert_regular_inside(root: Path, path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise validation_error("legacy_path_escape", "旧资源文件必须是普通文件。")
    _assert_inside(root, path)


def _assert_inside(root: Path, path: Path) -> None:
    try:
        path.resolve(strict=True).relative_to(root)
    except (OSError, ValueError) as error:
        raise validation_error("legacy_path_escape", "旧资源路径逃出了所选目录。") from error


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve(strict=True).relative_to(root).as_posix()
    except (OSError, ValueError) as error:
        raise validation_error("legacy_path_escape", "旧资源路径逃出了所选目录。") from error


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _diagnostic_key(value: Mapping[str, object]) -> str:
    return _canonical_json(value)
