from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import write_json

from tarkov_optimizer_cli.economy_publisher import normalize_generation
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.legacy_economy_import import (
    OPTIMIZER_PRICE_CONTRACT,
    LegacyEconomyPreflight,
    preflight_legacy_economy,
)


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _optimizer_payload(*, price: int = 90, item_id: str = "item-a") -> dict[str, Any]:
    return {
        "contract": OPTIMIZER_PRICE_CONTRACT,
        "schemaVersion": 1,
        "gameMode": "pve",
        "sourceFetchedAt": "2026-09-28T00:00:00Z",
        "prices": [
            {
                "itemId": item_id,
                "lastLowPrice": price,
                "avg24hPrice": price + 10,
                "lastOfferCount": 3,
                "updated": "2026-09-27T23:00:00+00:00",
            }
        ],
    }


def _acquisition_payload(*, price: int = 200, mode: str = "pve") -> dict[str, Any]:
    data: dict[str, object] = {
        "items": {
            "item-a": {
                "id": "item-a",
                "lastLowPrice": price,
                "avg24hPrice": price + 10,
                "lastOfferCount": 4,
                "minLevelForFlea": 15,
                "types": [],
                "buyFromTrader": [
                    {
                        "trader": "trader-a",
                        "currency": "RUB",
                        "currencyItem": "item-a",
                        "price": 150,
                        "priceRUB": 150,
                        "minTraderLevel": 1,
                        "taskUnlock": "task-a",
                        "buyLimit": 5,
                        "restockAmount": 100,
                    }
                ],
                "sellToTrader": [],
            },
            "item-b": {
                "id": "item-b",
                "lastLowPrice": None,
                "avg24hPrice": None,
                "lastOfferCount": 0,
                "types": ["noFlea"],
                "buyFromTrader": [],
                "sellToTrader": [
                    {
                        "trader": "trader-a",
                        "currency": "RUB",
                        "currencyItem": "item-a",
                        "price": 75,
                        "priceRUB": 75,
                    }
                ],
            },
        },
        "traders": {"trader-a": {"id": "trader-a", "buyAllowed": {"items": ["item-a"]}}},
        "barters": [
            {
                "id": "barter-a",
                "trader": "trader-a",
                "requiredItems": [{"item": "item-a", "count": 3, "attributes": {}}],
                "offeredItem": {"item": "item-b", "count": 2, "attributes": {}},
                "minTraderLevel": 1,
                "taskUnlock": "task-a",
                "buyLimit": 5,
                "restockAmount": 10,
            }
        ],
        "tasks": {"task-a": {"id": "task-a", "taskRequirements": []}},
    }
    return {
        "schemaVersion": 1,
        "gameMode": mode,
        "sourceMode": mode,
        "contentId": hashlib.sha256(_canonical(data).encode()).hexdigest(),
        "generationId": f"generation-{mode}",
        "fetchedAt": "2026-09-28T00:00:00Z",
        "sources": {},
        "counts": {"items": 2, "traders": 1, "barters": 1, "tasks": 1},
        "data": data,
    }


def _write_acquisition(root: Path, payload: dict[str, Any], *, mode: str = "pve") -> None:
    generation = str(payload["generationId"])
    write_json(
        root / "config" / "acquisition" / mode / "current.json",
        {"schemaVersion": payload["schemaVersion"], "generationId": generation},
    )
    write_json(root / "config" / "acquisition" / mode / "generations" / generation / "numeric.json", payload)


def _preflight(root: Path) -> LegacyEconomyPreflight:
    return preflight_legacy_economy(
        root,
        catalog_revision_id="catalog-1",
        catalog_item_ids=frozenset({"item-a", "item-b"}),
    )


def test_acquisition_has_priority_over_optimizer_prices_and_classifies_all_files(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    write_json(root / "config" / "optimizer_prices.json", _optimizer_payload())
    _write_acquisition(root, _acquisition_payload())
    write_json(root / "config/acquisition/pve/generations/old/numeric.json", {"schemaVersion": 1})
    write_json(root / "config/acquisition/pve/generations/generation-pve/labels_en.json", {"labels": {}})

    before = {
        path.relative_to(root).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    }
    result = _preflight(root)
    after = {
        path.relative_to(root).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    }

    assert result.publishable is True
    assert result.contract_version == "legacy-economy-preflight-v1"
    assert result.disposition_counts() == {"imported": 3, "deferred": 1, "ignored": 1, "blocked": 0}
    selected = {(row.mode, row.item_id): row for row in result.selected_prices}
    assert selected[("pve", "item-a")].last_low_price == 200
    assert selected[("pve", "item-a")].source == "acquisition"
    assert selected[("pve", "item-b")].last_low_price is None
    assert len(result.acquisition_documents) == 1
    assert len(result.publisher_payloads) == 1
    publisher_payload: Any = result.publisher_payloads[0].as_dict()
    assert len(publisher_payload["quotes"]) == 3
    assert len(publisher_payload["barters"]) == 1
    assert len(publisher_payload["traderSellOffers"]) == 1
    normalized = normalize_generation(
        publisher_payload,
        expected_catalog_revision_id="catalog-1",
        catalog_item_ids=frozenset({"item-a", "item-b"}),
    )
    assert normalized.mode == "pve"
    flea = next(quote for quote in normalized.quotes if quote.item_id == "item-a" and quote.source == "flea")
    assert (flea.unit_price_rub, flea.last_low_price_rub, flea.avg_24h_price_rub, flea.offer_count) == (
        210,
        200,
        210,
        4,
    )
    assert [(quote.item_id, quote.source) for quote in normalized.quotes] == [
        ("item-a", "flea"),
        ("item-a", "trader_cash"),
        ("item-b", "flea"),
    ]
    assert normalized.barters[0].requirements[0].quantity == 3
    assert normalized.trader_sell_offers[0].price_rub == 75
    assert before == after


@pytest.mark.parametrize("schema_version", [1, 2])
def test_acquisition_schema_one_and_two_produce_same_typed_shape(tmp_path: Path, schema_version: int) -> None:
    root = tmp_path / f"schema-{schema_version}"
    payload = _acquisition_payload()
    payload["schemaVersion"] = schema_version
    _write_acquisition(root, payload)

    result = _preflight(root)

    assert result.publishable is True
    assert result.publisher_payloads[0].as_dict()["mode"] == "pve"


def test_unversioned_and_future_optimizer_contracts_are_deferred(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    write_json(root / "config/optimizer_prices-old.json", {"item-a": 100})
    future = _optimizer_payload()
    future["schemaVersion"] = 2
    write_json(root / "config/optimizer_prices-future.json", future)

    result = _preflight(root)

    assert result.publishable is True
    assert result.disposition_counts() == {"imported": 0, "deferred": 2, "ignored": 0, "blocked": 0}
    assert [row.reason for row in result.files] == [
        "unsupported_schema_version",
        "unversioned_or_unknown_contract",
    ]
    assert result.selected_prices == ()


def test_optimizer_orphan_blocks_entire_staging_without_partial_prices(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    write_json(root / "config/optimizer_prices.json", _optimizer_payload(item_id="missing"))

    result = _preflight(root)

    assert result.publishable is False
    assert result.disposition_counts()["blocked"] == 1
    assert result.selected_prices == ()
    assert result.diagnostics == (
        {"code": "economy_item_orphan", "file": "config/optimizer_prices.json", "itemId": "missing"},
    )


def test_same_priority_conflict_blocks_both_files_but_exact_duplicate_is_deduplicated(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    write_json(root / "config/optimizer_prices-a.json", _optimizer_payload(price=100))
    write_json(root / "config/optimizer_prices-b.json", _optimizer_payload(price=101))

    blocked = _preflight(root)

    assert blocked.publishable is False
    assert blocked.disposition_counts()["blocked"] == 2
    assert blocked.selected_prices == ()
    assert blocked.diagnostics[0]["code"] == "same_priority_price_conflict"
    assert blocked.diagnostics[0]["files"] == [
        "config/optimizer_prices-a.json",
        "config/optimizer_prices-b.json",
    ]

    write_json(root / "config/optimizer_prices-b.json", _optimizer_payload(price=100))
    repeated = _preflight(root)
    assert repeated.publishable is True
    assert len(repeated.selected_prices) == 1
    assert repeated.selected_prices[0].source_file == "config/optimizer_prices-a.json"


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        (lambda value: value["counts"].update(items=3), "acquisition_count_mismatch"),
        (lambda value: value.update(contentId="wrong"), "acquisition_content_hash_mismatch"),
        (lambda value: value["data"]["items"]["item-a"].update(lastLowPrice=True), "integer_invalid"),
        (lambda value: value["data"]["barters"][0]["offeredItem"].update(item="missing"), "barter_item_orphan"),
        (lambda value: value["data"]["barters"][0].update(trader="missing"), "barter_trader_orphan"),
        (lambda value: value["data"]["barters"][0].update(taskUnlock="missing"), "barter_task_orphan"),
    ],
)
def test_acquisition_invalid_or_orphan_data_is_blocked(
    tmp_path: Path,
    mutation: Any,
    expected_code: str,
) -> None:
    root = tmp_path / "legacy"
    payload = _acquisition_payload()
    mutation(payload)
    if expected_code not in {"acquisition_content_hash_mismatch", "acquisition_count_mismatch"}:
        payload["contentId"] = hashlib.sha256(_canonical(payload["data"]).encode()).hexdigest()
    _write_acquisition(root, payload)

    result = _preflight(root)

    assert result.publishable is False
    assert result.selected_prices == ()
    assert result.acquisition_documents == ()
    assert result.diagnostics[0]["code"] == expected_code


def test_mode_mapping_and_utc_are_strict(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    bad_timestamp = _optimizer_payload()
    bad_timestamp["sourceFetchedAt"] = "2026-09-28T08:00:00+08:00"
    write_json(root / "config/optimizer_prices.json", bad_timestamp)
    result = _preflight(root)
    assert result.diagnostics[0]["code"] == "utc_timestamp_invalid"

    root2 = tmp_path / "legacy2"
    payload = _acquisition_payload(mode="pvp")
    payload["sourceMode"] = "regular"
    payload["contentId"] = hashlib.sha256(_canonical(payload["data"]).encode()).hexdigest()
    _write_acquisition(root2, payload, mode="pvp")
    result2 = _preflight(root2)
    assert result2.diagnostics[0]["code"] == "acquisition_mode_mismatch"


@pytest.mark.parametrize(
    ("payload", "expected_disposition", "expected_code"),
    [
        (
            {
                "contract": OPTIMIZER_PRICE_CONTRACT,
                "schemaVersion": 1,
                "gameMode": "pve",
                "sourceFetchedAt": "2026-09-28T00:00:00Z",
                "prices": {},
            },
            "blocked",
            "prices_invalid",
        ),
        (
            {
                "contract": OPTIMIZER_PRICE_CONTRACT,
                "schemaVersion": 1,
                "gameMode": "bad",
                "sourceFetchedAt": "2026-09-28T00:00:00Z",
                "prices": [],
            },
            "blocked",
            "mode_invalid",
        ),
        (
            {
                "contract": OPTIMIZER_PRICE_CONTRACT,
                "schemaVersion": 1,
                "gameMode": "pve",
                "sourceFetchedAt": 1,
                "prices": [],
            },
            "blocked",
            "utc_timestamp_invalid",
        ),
        (
            {
                "contract": OPTIMIZER_PRICE_CONTRACT,
                "schemaVersion": 1,
                "gameMode": "pve",
                "sourceFetchedAt": "bad",
                "prices": [],
            },
            "blocked",
            "utc_timestamp_invalid",
        ),
        ({"contract": OPTIMIZER_PRICE_CONTRACT, "schemaVersion": True}, "deferred", None),
        ([], "blocked", "json_root_invalid"),
    ],
)
def test_optimizer_contract_shape_is_fail_closed(
    tmp_path: Path,
    payload: object,
    expected_disposition: str,
    expected_code: str | None,
) -> None:
    root = tmp_path / "legacy"
    write_json(root / "config/optimizer_prices.json", payload)

    result = _preflight(root)

    assert result.files[0].disposition == expected_disposition
    if expected_code is not None:
        assert result.diagnostics[0]["code"] == expected_code


def test_optimizer_duplicate_identity_conflict_and_malformed_row_are_blocked(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    payload = _optimizer_payload()
    payload["prices"].append({**payload["prices"][0], "lastLowPrice": 999})
    write_json(root / "config/optimizer_prices.json", payload)
    conflict = _preflight(root)
    assert conflict.diagnostics[0]["code"] == "optimizer_price_conflict"

    payload["prices"] = [3]
    write_json(root / "config/optimizer_prices.json", payload)
    malformed = _preflight(root)
    assert malformed.diagnostics[0]["code"] == "object_required"


def test_manifest_missing_numeric_generation_and_manifest_validation_are_blocked(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    current = root / "config/acquisition/pve/current.json"
    write_json(current, {"schemaVersion": 1, "generationId": "missing"})
    missing = _preflight(root)
    assert missing.diagnostics[0]["code"] == "active_numeric_missing"

    write_json(current, {"schemaVersion": True, "generationId": "missing"})
    bad_schema = _preflight(root)
    assert bad_schema.diagnostics[0]["code"] == "acquisition_schema_unsupported"

    write_json(current, {"schemaVersion": 1, "generationId": "missing", "gameMode": "pvp"})
    bad_fields = _preflight(root)
    assert bad_fields.diagnostics[0]["code"] == "acquisition_current_fields_invalid"


def test_numeric_generation_identity_schema_and_catalog_membership_are_strict(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    payload = _acquisition_payload()
    _write_acquisition(root, payload)
    payload["generationId"] = "different"
    write_json(root / "config/acquisition/pve/generations/generation-pve/numeric.json", payload)
    mismatch = _preflight(root)
    assert mismatch.diagnostics[0]["code"] == "acquisition_generation_mismatch"

    payload = _acquisition_payload()
    payload["schemaVersion"] = True
    _write_acquisition(root, payload)
    schema = _preflight(root)
    assert schema.diagnostics[0]["code"] == "acquisition_schema_unsupported"

    payload = _acquisition_payload()
    payload["data"]["items"]["missing"] = {"id": "missing"}
    payload["counts"]["items"] = 3
    payload["contentId"] = hashlib.sha256(_canonical(payload["data"]).encode()).hexdigest()
    _write_acquisition(root, payload)
    orphan = _preflight(root)
    assert orphan.diagnostics[0]["code"] == "economy_item_orphan"


def test_acquisition_duplicate_identity_empty_barter_and_optional_fields(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    payload = _acquisition_payload()
    payload["data"]["traders"]["trader-a"]["id"] = "different"
    payload["contentId"] = hashlib.sha256(_canonical(payload["data"]).encode()).hexdigest()
    _write_acquisition(root, payload)
    conflict = _preflight(root)
    assert conflict.diagnostics[0]["code"] == "key_record_id_mismatch"

    payload = _acquisition_payload()
    payload["data"]["barters"][0]["requiredItems"] = []
    payload["contentId"] = hashlib.sha256(_canonical(payload["data"]).encode()).hexdigest()
    _write_acquisition(root, payload)
    empty = _preflight(root)
    assert empty.diagnostics[0]["code"] == "barter_requirements_missing"

    payload = _acquisition_payload()
    barter = payload["data"]["barters"][0]
    barter["taskUnlock"] = None
    barter["buyLimit"] = None
    barter["restockAmount"] = None
    payload["data"]["items"]["item-a"].pop("lastOfferCount")
    payload["contentId"] = hashlib.sha256(_canonical(payload["data"]).encode()).hexdigest()
    _write_acquisition(root, payload)
    valid = _preflight(root)
    assert valid.publishable is True
    assert valid.selected_prices[0].last_offer_count is None


def test_invalid_json_empty_directory_file_root_and_catalog_binding(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    target = root / "config/optimizer_prices.json"
    target.parent.mkdir(parents=True)
    target.write_text("{", encoding="utf-8")
    invalid = _preflight(root)
    assert invalid.diagnostics[0]["code"] == "json_invalid"

    empty = tmp_path / "empty"
    empty.mkdir()
    assert _preflight(empty).files == ()

    file_root = tmp_path / "file-root"
    file_root.write_text("x", encoding="utf-8")
    with pytest.raises(AppError) as not_directory:
        _preflight(file_root)
    assert not_directory.value.code == "legacy_source_not_directory"

    with pytest.raises(AppError) as invalid_items:
        preflight_legacy_economy(
            empty,
            catalog_revision_id="catalog-1",
            catalog_item_ids=frozenset({""}),
        )
    assert invalid_items.value.code == "catalog_binding_invalid"


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        (lambda data: data["items"]["item-a"].update(types="bad"), "item_types_invalid"),
        (lambda data: data["items"]["item-a"].update(containsItems="bad"), "item_references_invalid"),
        (
            lambda data: data["items"]["item-a"].update(containsItems=[{"item": "missing", "count": 1}]),
            "item_reference_orphan",
        ),
        (
            lambda data: data["items"]["item-a"].update(properties={"default": 1}),
            "boolean_invalid",
        ),
        (lambda data: data["items"]["item-a"].update(buyFromTrader={}), "trader_offers_invalid"),
        (
            lambda data: data["traders"]["trader-a"].update(buyAllowed={"items": "bad"}),
            "trader_policy_invalid",
        ),
        (
            lambda data: data["traders"]["trader-a"].update(buyAllowed={"items": ["missing"]}),
            "item_reference_orphan",
        ),
        (lambda data: data["tasks"]["task-a"].update(taskRequirements={}), "task_requirements_invalid"),
        (
            lambda data: data["tasks"]["task-a"].update(taskRequirements=[{"task": "missing", "status": ["complete"]}]),
            "task_reference_orphan",
        ),
        (
            lambda data: data["barters"][0]["requiredItems"].append({"item": "item-a", "count": 4, "attributes": {}}),
            "barter_requirement_conflict",
        ),
    ],
)
def test_nested_reference_contracts_fail_closed(
    tmp_path: Path,
    mutation: Any,
    expected_code: str,
) -> None:
    root = tmp_path / expected_code
    payload = _acquisition_payload()
    mutation(payload["data"])
    payload["contentId"] = hashlib.sha256(_canonical(payload["data"]).encode()).hexdigest()
    _write_acquisition(root, payload)

    result = _preflight(root)

    assert result.publishable is False
    assert result.publisher_payloads == ()
    assert result.diagnostics[0]["code"] == expected_code


def test_numeric_version_json_constants_and_duplicate_keys_are_blocked(tmp_path: Path) -> None:
    root = tmp_path / "numeric-version"
    payload = _acquisition_payload()
    _write_acquisition(root, payload)
    payload["schemaVersion"] = 3
    write_json(root / "config/acquisition/pve/generations/generation-pve/numeric.json", payload)
    unsupported = _preflight(root)
    assert unsupported.diagnostics[0]["code"] == "acquisition_schema_unsupported"

    malformed_root = tmp_path / "malformed"
    target = malformed_root / "config/optimizer_prices.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"contract":"x","schemaVersion":NaN}', encoding="utf-8")
    constant = _preflight(malformed_root)
    assert constant.diagnostics[0]["code"] == "json_invalid"

    target.write_text('{"contract":"x","contract":"y"}', encoding="utf-8")
    duplicate = _preflight(malformed_root)
    assert duplicate.diagnostics[0]["code"] == "json_invalid"


def test_ordering_is_deterministic_across_json_and_file_creation_order(tmp_path: Path) -> None:
    roots = [tmp_path / "first", tmp_path / "second"]
    payloads = [_optimizer_payload(item_id="item-a"), _optimizer_payload(item_id="item-b")]
    for root, ordered in zip(roots, (payloads, list(reversed(payloads))), strict=True):
        for index, payload in enumerate(ordered):
            reordered = dict(reversed(tuple(copy.deepcopy(payload).items())))
            write_json(root / f"config/optimizer_prices-{index}.json", reordered)

    first = _preflight(roots[0])
    second = _preflight(roots[1])

    assert [(row.mode, row.item_id, row.last_low_price) for row in first.selected_prices] == [
        (row.mode, row.item_id, row.last_low_price) for row in second.selected_prices
    ]


def test_invalid_root_and_catalog_binding_fail_before_inspection(tmp_path: Path) -> None:
    with pytest.raises(AppError) as missing:
        preflight_legacy_economy(
            tmp_path / "missing",
            catalog_revision_id="catalog-1",
            catalog_item_ids=frozenset({"item-a"}),
        )
    assert missing.value.code == "legacy_source_missing"

    root = tmp_path / "root"
    root.mkdir()
    with pytest.raises(AppError) as binding:
        preflight_legacy_economy(root, catalog_revision_id=" ", catalog_item_ids=frozenset())
    assert binding.value.code == "stable_id_invalid"
