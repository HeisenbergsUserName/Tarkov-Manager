from __future__ import annotations

import copy
import json
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from tarkov_optimizer_cli.catalog import CatalogQuery
from tarkov_optimizer_cli.catalog_publisher import (
    CatalogItemDTO,
    CatalogRevisionDTO,
    CatalogRevisionPublisher,
    CatalogTextDTO,
    _activate,
    stage_catalog,
)
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.head_taxonomy_contract import HEAD_TAXONOMY_ROLES, head_taxonomy_content_sha256
from tarkov_optimizer_cli.loadout_tree import MAX_SCALED_INTEGER

ROOT = Path(__file__).parents[3]
GOLDEN = ROOT / "docs" / "development" / "golden"


def _golden_catalog() -> dict[str, Any]:
    fixture = json.loads((GOLDEN / "m2-catalog-economy-minimal.json").read_text(encoding="utf-8"))
    return cast(dict[str, Any], fixture["catalog"])


def _database(tmp_path: Path) -> DatabaseManager:
    database = DatabaseManager(tmp_path / "catalog-publisher.sqlite3")
    database.initialize()
    return database


def _with_default_preset(payload: dict[str, Any]) -> dict[str, Any]:
    payload["presetsComplete"] = True
    payload["categoryConflictsComplete"] = True
    payload["slotConflictsComplete"] = True
    payload["items"][0]["types"] = ["weapon"]
    payload["items"][1]["types"] = ["mod"]
    payload["presets"] = [
        {
            "presetId": "fixture-default",
            "baseItemId": "fixture-base",
            "isDefault": True,
            "contents": [
                {"itemId": "fixture-part", "quantity": 1},
                {"itemId": "fixture-base", "quantity": 1},
            ],
        }
    ]
    return payload


def _with_head_taxonomy(payload: dict[str, Any]) -> dict[str, Any]:
    categories = {row["categoryId"]: row for row in payload.get("categories", [])}
    for role in HEAD_TAXONOMY_ROLES:
        categories.setdefault(role, {"categoryId": role})
    payload["categories"] = list(categories.values())
    payload["categoryConflictsComplete"] = True
    payload["slotConflictsComplete"] = True
    payload["headTaxonomy"] = {
        "taxonomyVersion": "head-v1",
        "complete": True,
        "roles": [{"role": role, "categoryId": role} for role in HEAD_TAXONOMY_ROLES],
    }
    return payload


def _counts(database: DatabaseManager) -> tuple[int, ...]:
    tables = (
        "catalog_revisions",
        "catalog_items",
        "catalog_texts",
        "catalog_aliases",
        "catalog_categories",
        "catalog_slots",
        "catalog_relationships",
    )
    with database.read_session() as connection:
        return tuple(int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in tables)


def test_golden_normalization_has_stable_order_hash_and_relationship_count() -> None:
    original = _golden_catalog()
    reordered = copy.deepcopy(original)
    reordered["items"].reverse()
    for item in reordered["items"]:
        item["texts"] = dict(reversed(tuple(item["texts"].items())))
        item["aliases"].reverse()

    first = stage_catalog(original)
    second = stage_catalog(reordered)

    assert [item.item_id for item in first.items] == ["fixture-base", "fixture-part"]
    assert first.content_sha256 == second.content_sha256
    assert first.numeric_content_sha256 == second.numeric_content_sha256
    assert first.items == second.items
    assert len(first.relationships) == 1
    assert first.relationships[0].relation_type == "slot_allowed"


def test_catalog_base_price_is_a_numeric_catalog_fact(tmp_path: Path) -> None:
    payload = _golden_catalog()
    absent = stage_catalog(payload)
    payload["items"][0]["basePrice"] = 75_000
    priced = stage_catalog(payload)
    assert priced.numeric_content_sha256 != absent.numeric_content_sha256

    database = _database(tmp_path)
    CatalogRevisionPublisher(database).publish(priced)
    with database.read_session() as connection:
        rows = connection.execute("SELECT raw_json FROM catalog_items ORDER BY item_id").fetchall()
    assert json.loads(rows[0][0])["basePrice"] == 75_000
    assert "basePrice" not in json.loads(rows[1][0])


def test_signed_conflict_capabilities_and_facts_enter_hash_and_relationships() -> None:
    payload = _golden_catalog()
    payload["categoryConflictsComplete"] = True
    payload["slotConflictsComplete"] = True
    payload["categories"] = [{"categoryId": "weapon-part"}]
    payload["items"][1]["conflictingCategoryIds"] = ["weapon-part"]
    published_slot_id = payload["items"][0]["slots"][0]["slotId"]
    payload["items"][1]["conflictingSlotIds"] = [published_slot_id]

    staged = stage_catalog(payload)

    assert staged.category_conflicts_complete is True
    assert staged.slot_conflicts_complete is True
    assert {(row.relation_type, row.target_kind, row.target_id) for row in staged.relationships} >= {
        ("conflict", "category", "weapon-part"),
        ("conflict", "slot", published_slot_id),
    }
    without_capabilities = copy.deepcopy(payload)
    without_capabilities["categoryConflictsComplete"] = False
    without_capabilities["slotConflictsComplete"] = False
    assert stage_catalog(without_capabilities).content_sha256 != staged.content_sha256


def test_loadout_attributes_are_canonical_signed_and_enter_both_hashes() -> None:
    payload = _golden_catalog()
    payload["loadoutAttributesComplete"] = True
    payload["attributeScale"] = 1000
    payload["items"][0]["scaledAttributes"] = {"recoil": -12_500, "ergonomics": 4_250}

    staged = stage_catalog(payload)
    reordered = copy.deepcopy(payload)
    reordered["items"][0]["scaledAttributes"] = {"ergonomics": 4_250, "recoil": -12_500}

    assert staged.loadout_attributes_complete is True
    assert staged.attribute_scale == 1000
    assert staged.items[0].scaled_attributes == (("ergonomics", 4_250), ("recoil", -12_500))
    assert staged.content_sha256 == stage_catalog(reordered).content_sha256
    assert staged.numeric_content_sha256 == stage_catalog(reordered).numeric_content_sha256

    changed = copy.deepcopy(payload)
    changed["items"][0]["scaledAttributes"]["recoil"] = -12_499
    assert stage_catalog(changed).content_sha256 != staged.content_sha256
    assert stage_catalog(changed).numeric_content_sha256 != staged.numeric_content_sha256


def test_preset_and_item_type_facts_are_order_independent_and_enter_both_hashes() -> None:
    payload = _with_default_preset(_golden_catalog())
    staged = stage_catalog(payload)
    reordered = copy.deepcopy(payload)
    reordered["items"].reverse()
    reordered["items"][0]["types"].reverse()
    reordered["presets"][0]["contents"].reverse()

    assert stage_catalog(reordered).content_sha256 == staged.content_sha256
    assert stage_catalog(reordered).numeric_content_sha256 == staged.numeric_content_sha256

    changed = copy.deepcopy(payload)
    changed["presets"][0]["contents"][1]["quantity"] = 2
    with pytest.raises(AppError) as error:
        stage_catalog(changed)
    assert error.value.code == "preset_root_quantity_invalid"

    changed = copy.deepcopy(payload)
    changed["items"][1]["types"] = ["ammo"]
    assert stage_catalog(changed).content_sha256 != staged.content_sha256
    assert stage_catalog(changed).numeric_content_sha256 != staged.numeric_content_sha256


def test_head_taxonomy_facts_are_order_independent_and_enter_both_hashes() -> None:
    payload = _with_head_taxonomy(_golden_catalog())
    staged = stage_catalog(payload)
    reordered = copy.deepcopy(payload)
    reordered["categories"].reverse()
    reordered["headTaxonomy"]["roles"].reverse()

    assert stage_catalog(reordered).content_sha256 == staged.content_sha256
    assert stage_catalog(reordered).numeric_content_sha256 == staged.numeric_content_sha256
    assert staged.head_taxonomy_roles == tuple(sorted(staged.head_taxonomy_roles))
    assert staged.head_taxonomy_content_sha256 == head_taxonomy_content_sha256(
        catalog_revision=staged.revision_id,
        catalog_content_sha256=staged.content_sha256,
        taxonomy_version="head-v1",
        categories_by_role={role: (role,) for role in HEAD_TAXONOMY_ROLES},
    )

    changed = copy.deepcopy(payload)
    changed["headTaxonomy"]["taxonomyVersion"] = "head-v2"
    assert stage_catalog(changed).content_sha256 != staged.content_sha256
    assert stage_catalog(changed).numeric_content_sha256 != staged.numeric_content_sha256


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda value: value["headTaxonomy"].update(complete=1), "catalog_boolean_invalid"),
        (lambda value: value["headTaxonomy"]["roles"].pop(), "head_taxonomy_roles_incomplete"),
        (
            lambda value: value["headTaxonomy"]["roles"].append(copy.deepcopy(value["headTaxonomy"]["roles"][0])),
            "head_taxonomy_duplicate",
        ),
        (
            lambda value: value["headTaxonomy"]["roles"][0].update(role="unknown"),
            "head_taxonomy_role_unknown",
        ),
        (
            lambda value: value["headTaxonomy"].update(taxonomyVersion=" head-v1"),
            "head_taxonomy_text_unstable",
        ),
        (
            lambda value: value["headTaxonomy"]["roles"][0].update(categoryId=" helmet"),
            "head_taxonomy_text_unstable",
        ),
    ],
)
def test_head_taxonomy_invalid_and_ambiguous_facts_fail_closed(
    mutate: Callable[[dict[str, Any]], None],
    expected_code: str,
) -> None:
    payload = _with_head_taxonomy(_golden_catalog())
    mutate(payload)

    with pytest.raises(AppError) as error:
        stage_catalog(payload)

    assert error.value.code == expected_code


def test_head_taxonomy_unknown_category_and_missing_version_fail_closed() -> None:
    orphan = _with_head_taxonomy(_golden_catalog())
    orphan["headTaxonomy"]["roles"][0]["categoryId"] = "missing-category"
    with pytest.raises(AppError) as missing_category:
        stage_catalog(orphan)
    assert missing_category.value.code == "catalog_orphan_reference"
    assert missing_category.value.details["diagnostics"][0] == {
        "relationType": "head_taxonomy",
        "sourceId": "attachment",
        "targetKind": "category",
        "targetId": "missing-category",
    }

    missing_version = _with_head_taxonomy(_golden_catalog())
    missing_version["headTaxonomy"]["taxonomyVersion"] = None
    with pytest.raises(AppError) as no_version:
        stage_catalog(missing_version)
    assert no_version.value.code == "head_taxonomy_version_required"


def test_head_taxonomy_hash_mismatch_blocks_publication_before_write(tmp_path: Path) -> None:
    database = _database(tmp_path)
    staged = stage_catalog(_with_head_taxonomy(_golden_catalog()))
    tampered = replace(staged, head_taxonomy_content_sha256="0" * 64)

    with pytest.raises(AppError) as error:
        CatalogRevisionPublisher(database).publish(tampered)

    assert error.value.code == "head_taxonomy_hash_mismatch"
    with database.read_session() as connection:
        assert connection.execute("SELECT COUNT(*) FROM catalog_revisions").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda value: value.update(presetsComplete=1), "catalog_boolean_invalid"),
        (lambda value: value["presets"][0].update(isDefault=1), "catalog_preset_default_invalid"),
        (
            lambda value: value["presets"][0]["contents"][0].update(quantity=True),
            "integer_required",
        ),
        (
            lambda value: value["presets"][0]["contents"].append({"itemId": "fixture-part", "quantity": 2}),
            "catalog_preset_content_duplicate",
        ),
        (
            lambda value: value["presets"].append(copy.deepcopy(value["presets"][0])),
            "catalog_preset_duplicate",
        ),
        (
            lambda value: value["presets"].append(
                {
                    "presetId": "second-default",
                    "baseItemId": "fixture-base",
                    "isDefault": True,
                    "contents": [{"itemId": "fixture-base", "quantity": 1}],
                }
            ),
            "default_preset_duplicate",
        ),
        (
            lambda value: (
                value["presets"][0].update(baseItemId="fixture-part"),
                value["presets"][0]["contents"][0].update(quantity=2),
            ),
            "preset_root_quantity_invalid",
        ),
        (
            lambda value: value["presets"][0]["contents"].append({"itemId": "missing", "quantity": 1}),
            "catalog_orphan_reference",
        ),
        (
            lambda value: value["items"][0].update(types=["weapon", "weapon"]),
            "catalog_item_type_duplicate",
        ),
    ],
)
def test_preset_signed_facts_fail_closed(mutate: Callable[[dict[str, Any]], None], expected_code: str) -> None:
    payload = _with_default_preset(_golden_catalog())
    mutate(payload)

    with pytest.raises(AppError) as error:
        stage_catalog(payload)
    assert error.value.code == expected_code


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda value: value.update(attributeScale=0), "attribute_scale_invalid"),
        (lambda value: value.update(attributeScale=True), "attribute_scale_invalid"),
        (lambda value: value["items"][0].update(scaledAttributes={"ergonomics": True}), "scaled_attribute_invalid"),
        (
            lambda value: value["items"][0].update(scaledAttributes={"ergonomics": MAX_SCALED_INTEGER + 1}),
            "scaled_attribute_invalid",
        ),
        (lambda value: value["items"][0].update(scaledAttributes={" ergonomics": 1}), "attribute_name_invalid"),
        (lambda value: value["items"][0].update(scaledAttributes={"": 1}), "attribute_name_invalid"),
    ],
)
def test_loadout_attribute_mapping_rejects_invalid_scale_names_and_values(
    mutate: Callable[[dict[str, Any]], None], expected_code: str
) -> None:
    payload = _golden_catalog()
    payload["loadoutAttributesComplete"] = True
    payload["attributeScale"] = 1000
    mutate(payload)

    with pytest.raises(AppError) as error:
        stage_catalog(payload)
    assert error.value.code == expected_code


def test_loadout_attribute_dto_rejects_duplicate_names() -> None:
    dto = CatalogRevisionDTO(
        "revision",
        (
            CatalogItemDTO(
                "item",
                1,
                1,
                1,
                (CatalogTextDTO("en", "Item"),),
                scaled_attributes=(("ergonomics", 1), ("ergonomics", 2)),
            ),
        ),
        loadout_attributes_complete=True,
    )

    with pytest.raises(AppError) as error:
        stage_catalog(dto)
    assert error.value.code == "attribute_name_duplicate"


@pytest.mark.parametrize(
    ("field", "target"),
    [("conflictingCategoryIds", "missing-category"), ("conflictingSlotIds", "missing-slot")],
)
def test_signed_conflict_facts_must_reference_published_catalog_facts(field: str, target: str) -> None:
    payload = _golden_catalog()
    payload["items"][1][field] = [target]

    with pytest.raises(AppError) as error:
        stage_catalog(payload)

    assert error.value.code == "catalog_orphan_reference"
    assert error.value.details["diagnostics"][0]["targetId"] == target


def test_aliases_are_nfkc_normalized_deduplicated_and_empty_alias_fails() -> None:
    payload = _golden_catalog()
    payload["items"][0]["aliases"] = [" ＢＡＳＥ   TEST ", "base test"]

    staged = stage_catalog(payload)

    payload["items"][0]["aliases"].reverse()
    reordered = stage_catalog(payload)

    assert staged.items[0].aliases[0].alias == "BASE TEST"
    assert staged.items[0].aliases[0].normalized_alias == "base test"
    assert len(staged.items[0].aliases) == 1
    assert reordered.content_sha256 == staged.content_sha256

    payload["items"][0]["aliases"] = ["　 "]
    with pytest.raises(AppError) as error:
        stage_catalog(payload)
    assert error.value.code == "catalog_alias_invalid"


@pytest.mark.parametrize(
    ("mutate", "expected_code", "expected_field"),
    [
        (lambda value: value["items"][1].update(stackMaxSize=True), "integer_required", "stackMaxSize"),
        (lambda value: value["items"][1]["texts"]["en"].update(name=""), "catalog_name_missing", None),
        (
            lambda value: value["items"][0]["slots"][0].update(allowedItemIds=["missing-item"]),
            "catalog_orphan_reference",
            None,
        ),
    ],
)
def test_signed_ingestion_failures_block_before_writes(
    mutate: Callable[[dict[str, Any]], None],
    expected_code: str,
    expected_field: str | None,
) -> None:
    payload = _golden_catalog()
    mutate(payload)

    with pytest.raises(AppError) as error:
        stage_catalog(payload)

    assert error.value.code == expected_code
    if expected_field is not None:
        assert error.value.details["field"] == expected_field


def test_orphan_diagnostics_are_complete_and_stably_sorted() -> None:
    payload = _golden_catalog()
    payload["items"][0]["slots"][0]["allowedItemIds"] = ["z-missing", "a-missing"]

    with pytest.raises(AppError) as error:
        stage_catalog(payload)

    assert error.value.code == "catalog_orphan_reference"
    assert error.value.details["count"] == 2
    assert [row["targetId"] for row in error.value.details["diagnostics"]] == ["a-missing", "z-missing"]


def test_duplicate_item_same_content_is_deduplicated_but_conflict_fails() -> None:
    payload = _golden_catalog()
    payload["items"].append(copy.deepcopy(payload["items"][0]))
    assert len(stage_catalog(payload).items) == 2

    payload["items"][-1]["width"] = 3
    with pytest.raises(AppError) as error:
        stage_catalog(payload)
    assert error.value.code == "catalog_item_conflict"


def test_slot_overlap_and_duplicate_slot_are_rejected() -> None:
    payload = _golden_catalog()
    payload["items"][0]["slots"][0]["excludedItemIds"] = ["fixture-part"]
    with pytest.raises(AppError) as overlap:
        stage_catalog(payload)
    assert overlap.value.code == "catalog_slot_filter_overlap"

    payload = _golden_catalog()
    payload["items"][0]["slots"].append(copy.deepcopy(payload["items"][0]["slots"][0]))
    with pytest.raises(AppError) as duplicate:
        stage_catalog(payload)
    assert duplicate.value.code == "catalog_slot_duplicate"


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda value: value.update(sourceLabel=" "), "catalog_source_label_invalid"),
        (lambda value: value.update(items="not-an-array"), "catalog_items_invalid"),
        (lambda value: value.update(items=["not-an-object"]), "catalog_item_invalid"),
        (lambda value: value["items"][0].update(texts=[]), "catalog_name_missing"),
        (lambda value: value["items"][0].update(aliases="not-an-array"), "catalog_sequence_invalid"),
        (lambda value: value["items"][0].update(aliases=[3]), "catalog_id_invalid"),
        (lambda value: value["items"][0]["texts"].update({3: {"name": "bad"}}), "catalog_locale_invalid"),
        (
            lambda value: value["items"][0]["texts"]["en"].update(shortName=3),
            "catalog_short_name_invalid",
        ),
        (lambda value: value["items"][0]["slots"][0].update(required=1), "catalog_slot_required_invalid"),
        (lambda value: value.update(categories=[{"categoryId": 3}]), "catalog_category_id_invalid"),
        (
            lambda value: value.update(categories=[{"categoryId": "root", "parentCategoryId": 3}]),
            "catalog_category_parent_invalid",
        ),
        (lambda value: value["items"][0].update(width=0), "integer_out_of_range"),
        (lambda value: value["items"][0].update(itemId=" "), "catalog_item_id_invalid"),
    ],
)
def test_dto_shape_and_boundary_validation_is_fail_closed(
    mutate: Callable[[dict[str, Any]], None],
    expected_code: str,
) -> None:
    payload = _golden_catalog()
    mutate(payload)
    with pytest.raises(AppError) as error:
        stage_catalog(payload)
    assert error.value.code == expected_code


def test_manually_built_dto_still_passes_normalization_guards() -> None:
    empty = CatalogRevisionDTO("revision", ())
    with pytest.raises(AppError) as no_items:
        stage_catalog(empty)
    assert no_items.value.code == "catalog_items_invalid"

    blank_id = CatalogRevisionDTO(
        "revision",
        (CatalogItemDTO(" ", 1, 1, 1, (CatalogTextDTO("en", "Name"),)),),
    )
    with pytest.raises(AppError) as bad_id:
        stage_catalog(blank_id)
    assert bad_id.value.code == "catalog_id_invalid"

    no_text = CatalogRevisionDTO("revision", (CatalogItemDTO("item", 1, 1, 1, ()),))
    with pytest.raises(AppError) as missing_name:
        stage_catalog(no_text)
    assert missing_name.value.code == "catalog_name_missing"

    conflicting_text = CatalogRevisionDTO(
        "revision",
        (
            CatalogItemDTO(
                "item",
                1,
                1,
                1,
                (CatalogTextDTO("en", "First"), CatalogTextDTO("en", "Second")),
            ),
        ),
    )
    with pytest.raises(AppError) as text_conflict:
        stage_catalog(conflicting_text)
    assert text_conflict.value.code == "catalog_text_conflict"

    blank_name = CatalogRevisionDTO(
        "revision",
        (CatalogItemDTO("item", 1, 1, 1, (CatalogTextDTO("en", " "),)),),
    )
    with pytest.raises(AppError) as missing_manual_name:
        stage_catalog(blank_name)
    assert missing_manual_name.value.code == "catalog_name_missing"

    boolean_width = CatalogRevisionDTO(
        "revision",
        (CatalogItemDTO("item", True, 1, 1, (CatalogTextDTO("en", "Name"),)),),
    )
    with pytest.raises(AppError) as boolean_integer:
        stage_catalog(boolean_width)
    assert boolean_integer.value.code == "integer_required"


def test_empty_short_name_is_normalized_to_missing() -> None:
    payload = _golden_catalog()
    payload["items"][0]["texts"]["en"]["shortName"] = " "
    staged = stage_catalog(payload)
    assert staged.items[0].texts[0].short_name is None


def test_localized_labels_do_not_change_numeric_content_identity() -> None:
    original = stage_catalog(_golden_catalog())
    translated_payload = _golden_catalog()
    translated_payload["items"][0]["texts"]["en"]["name"] = "Renamed presentation"
    translated_payload["items"][0]["aliases"] = ["renamed alias"]
    translated = stage_catalog(translated_payload)

    assert translated.numeric_content_sha256 == original.numeric_content_sha256
    assert translated.content_sha256 != original.content_sha256


def test_category_and_direct_relationships_require_same_revision_closure() -> None:
    payload = _golden_catalog()
    payload["categories"] = [{"categoryId": "root"}]
    payload["items"][0].update(
        categoryIds=["root"],
        containsItemIds=["fixture-part"],
        conflictingItemIds=["fixture-part"],
        allowedAmmoItemIds=["fixture-part"],
    )
    staged = stage_catalog(payload)
    assert [(row.relation_type, row.target_kind) for row in staged.relationships] == [
        ("ammo", "item"),
        ("category", "category"),
        ("conflict", "item"),
        ("contains", "item"),
        ("slot_allowed", "item"),
    ]

    payload["categories"][0]["parentCategoryId"] = "missing-category"
    with pytest.raises(AppError) as error:
        stage_catalog(payload)
    assert error.value.code == "catalog_orphan_reference"
    assert error.value.details["diagnostics"][0]["relationType"] == "category_parent"


def test_duplicate_category_identity_conflict_is_rejected() -> None:
    payload = _golden_catalog()
    payload["categories"] = [
        {"categoryId": "root"},
        {"categoryId": "child", "parentCategoryId": "root"},
        {"categoryId": "child", "parentCategoryId": None},
    ]

    with pytest.raises(AppError) as error:
        stage_catalog(payload)

    assert error.value.code == "catalog_category_conflict"
    assert error.value.details["categoryId"] == "child"


def test_publish_populates_all_tables_and_switches_active_atomically(tmp_path: Path) -> None:
    database = _database(tmp_path)
    payload = _golden_catalog()
    payload["loadoutAttributesComplete"] = True
    payload["attributeScale"] = 1000
    payload["items"][0]["scaledAttributes"] = {"recoil": -12_500, "ergonomics": 4_250}
    staged = stage_catalog(payload, source_label="golden-fixture")

    result = CatalogRevisionPublisher(database, clock=lambda: "2026-09-28T00:00:00+00:00").publish(staged)

    assert result.as_dict() == {
        "revisionId": "cat-fixture-001",
        "requestedRevisionId": "cat-fixture-001",
        "contentSha256": staged.content_sha256,
        "numericContentSha256": staged.numeric_content_sha256,
        "itemCount": 2,
        "relationshipCount": 1,
        "published": True,
        "activated": True,
    }
    assert _counts(database) == (1, 2, 4, 2, 0, 1, 1)
    assert CatalogQuery(database).search("测试零件", locale="zh-CN")["results"][0]["itemId"] == "fixture-part"
    with database.read_session() as connection:
        revision = connection.execute(
            "SELECT revision_id, source_label, created_at, source_manifest_hash, content_sha256, "
            "numeric_content_sha256, m2_eligible, loadout_attributes_complete, attribute_scale "
            "FROM catalog_revisions WHERE active = 1"
        ).fetchone()
        assert tuple(revision) == (
            "cat-fixture-001",
            "golden-fixture",
            "2026-09-28T00:00:00+00:00",
            None,
            staged.content_sha256,
            staged.numeric_content_sha256,
            1,
            1,
            1000,
        )
        assert [
            row[0]
            for row in connection.execute(
                "SELECT item_id FROM catalog_items WHERE revision_id = ? ORDER BY item_id",
                (staged.revision_id,),
            )
        ] == ["fixture-base", "fixture-part"]
        assert tuple(
            connection.execute(
                "SELECT width, height, stack_max_size FROM catalog_items "
                "WHERE revision_id = ? AND item_id = 'fixture-base'",
                (staged.revision_id,),
            ).fetchone()
        ) == (2, 1, 1)
        assert (
            connection.execute(
                "SELECT required FROM catalog_slots WHERE revision_id = ? AND item_id = 'fixture-base'",
                (staged.revision_id,),
            ).fetchone()[0]
            == 1
        )
        attribute_rows = connection.execute(
            "SELECT attribute_name,value_scaled FROM catalog_item_attributes "
            "WHERE revision_id=? AND item_id='fixture-base' ORDER BY attribute_name",
            (staged.revision_id,),
        ).fetchall()
        assert [tuple(row) for row in attribute_rows] == [("ergonomics", 4_250), ("recoil", -12_500)]


def test_publish_persists_typed_default_preset_facts_and_identity(tmp_path: Path) -> None:
    database = _database(tmp_path)
    staged = stage_catalog(_with_default_preset(_golden_catalog()))

    CatalogRevisionPublisher(database).publish(staged)

    with database.read_session() as connection:
        assert (
            connection.execute(
                "SELECT presets_complete FROM catalog_revisions WHERE revision_id=?", (staged.revision_id,)
            ).fetchone()[0]
            == 1
        )
        type_rows = connection.execute(
            "SELECT item_id,item_type FROM catalog_item_types WHERE revision_id=? ORDER BY item_id,item_type",
            (staged.revision_id,),
        ).fetchall()
        assert [tuple(row) for row in type_rows] == [("fixture-base", "weapon"), ("fixture-part", "mod")]
        preset = connection.execute(
            "SELECT preset_id,base_item_id,is_default,content_sha256 FROM catalog_presets WHERE revision_id=?",
            (staged.revision_id,),
        ).fetchone()
        assert tuple(preset[:3]) == ("fixture-default", "fixture-base", 1)
        assert preset[3] == staged.presets[0].content_sha256
        content_rows = connection.execute(
            "SELECT item_id,quantity FROM catalog_preset_contents WHERE revision_id=? AND preset_id=? ORDER BY item_id",
            (staged.revision_id, "fixture-default"),
        ).fetchall()
        assert [tuple(row) for row in content_rows] == [("fixture-base", 1), ("fixture-part", 1)]


def test_publish_persists_signed_head_taxonomy_header_and_rows(tmp_path: Path) -> None:
    database = _database(tmp_path)
    staged = stage_catalog(_with_head_taxonomy(_golden_catalog()))

    CatalogRevisionPublisher(database).publish(staged)

    with database.read_session() as connection:
        header = connection.execute(
            "SELECT taxonomy_version,catalog_content_sha256,content_sha256,declared_roles_json,complete "
            "FROM catalog_head_taxonomies WHERE revision_id=?",
            (staged.revision_id,),
        ).fetchone()
        assert tuple(header) == (
            "head-v1",
            staged.content_sha256,
            staged.head_taxonomy_content_sha256,
            json.dumps(HEAD_TAXONOMY_ROLES, ensure_ascii=False, separators=(",", ":")),
            1,
        )
        rows = connection.execute(
            "SELECT role,category_id FROM catalog_head_taxonomy_roles WHERE revision_id=? ORDER BY role,category_id",
            (staged.revision_id,),
        ).fetchall()
        assert [tuple(row) for row in rows] == [(role, role) for role in HEAD_TAXONOMY_ROLES]


def test_failure_before_active_switch_rolls_back_candidate_and_preserves_old_active(tmp_path: Path) -> None:
    database = _database(tmp_path)
    publisher = CatalogRevisionPublisher(database)
    old = _golden_catalog()
    old["revisionId"] = "cat-old"
    old_stage = stage_catalog(old)
    publisher.publish(old_stage)
    before = _counts(database)

    candidate = _golden_catalog()
    candidate["revisionId"] = "cat-new"
    candidate["items"][1]["width"] = 2
    candidate["loadoutAttributesComplete"] = True
    candidate["items"][0]["scaledAttributes"] = {"ergonomics": 1}
    new_stage = stage_catalog(candidate)

    def fail() -> None:
        raise RuntimeError("injected-before-active-switch")

    with pytest.raises(RuntimeError, match="injected-before-active-switch"):
        publisher.publish(new_stage, before_active_switch=fail)

    assert _counts(database) == before
    with database.read_session() as connection:
        active = connection.execute("SELECT revision_id FROM catalog_revisions WHERE active = 1").fetchone()
        assert tuple(active) == ("cat-old",)
        candidate_count = connection.execute(
            "SELECT COUNT(*) FROM catalog_revisions WHERE revision_id = 'cat-new'"
        ).fetchone()
        assert candidate_count[0] == 0
        attribute_count = connection.execute(
            "SELECT COUNT(*) FROM catalog_item_attributes WHERE revision_id='cat-new'"
        ).fetchone()
        assert attribute_count[0] == 0


def test_same_revision_is_idempotent_but_explicit_refresh_gets_new_identity(tmp_path: Path) -> None:
    database = _database(tmp_path)
    publisher = CatalogRevisionPublisher(database)
    first_stage = stage_catalog(_golden_catalog())
    first = publisher.publish(first_stage)
    before = _counts(database)

    repeated = publisher.publish(first_stage)
    renamed_payload = _golden_catalog()
    renamed_payload["revisionId"] = "cat-request-retry"
    renamed = publisher.publish(stage_catalog(renamed_payload))

    assert first.published is True
    assert repeated.published is False
    assert repeated.activated is False
    assert renamed.revision_id == "cat-request-retry"
    assert renamed.requested_revision_id == "cat-request-retry"
    assert renamed.published is True
    assert renamed.content_sha256 == first.content_sha256
    after = _counts(database)
    assert after[0] == before[0] + 1
    assert after[1:] == tuple(value * 2 for value in before[1:])


def test_existing_content_can_be_reactivated_without_duplicate_rows(tmp_path: Path) -> None:
    database = _database(tmp_path)
    publisher = CatalogRevisionPublisher(database)
    original = stage_catalog(_golden_catalog())
    publisher.publish(original)

    changed_payload = _golden_catalog()
    changed_payload["revisionId"] = "cat-changed"
    changed_payload["items"][1]["width"] = 2
    publisher.publish(stage_catalog(changed_payload))
    before = _counts(database)

    result = publisher.publish(original)

    assert result.published is False
    assert result.activated is True
    assert _counts(database) == before
    with database.read_session() as connection:
        active = connection.execute("SELECT revision_id FROM catalog_revisions WHERE active = 1").fetchone()
        assert tuple(active) == ("cat-fixture-001",)


def test_reactivation_failure_keeps_the_current_active_revision(tmp_path: Path) -> None:
    database = _database(tmp_path)
    publisher = CatalogRevisionPublisher(database)
    original = stage_catalog(_golden_catalog())
    publisher.publish(original)
    changed_payload = _golden_catalog()
    changed_payload["revisionId"] = "cat-changed"
    changed_payload["items"][1]["width"] = 2
    publisher.publish(stage_catalog(changed_payload))

    def fail() -> None:
        raise RuntimeError("reactivation-stopped")

    with pytest.raises(RuntimeError, match="reactivation-stopped"):
        publisher.publish(original, before_active_switch=fail)

    with database.read_session() as connection:
        active = connection.execute("SELECT revision_id FROM catalog_revisions WHERE active = 1").fetchone()
        assert active[0] == "cat-changed"


def test_revision_id_cannot_be_rebound_to_different_content(tmp_path: Path) -> None:
    database = _database(tmp_path)
    publisher = CatalogRevisionPublisher(database)
    publisher.publish(stage_catalog(_golden_catalog()))
    changed = _golden_catalog()
    changed["items"][0]["width"] = 3

    with pytest.raises(AppError) as error:
        publisher.publish(stage_catalog(changed))

    assert error.value.code == "catalog_revision_conflict"
    assert _counts(database) == (1, 2, 4, 2, 0, 1, 1)


def test_database_rows_follow_canonical_order_not_input_order(tmp_path: Path) -> None:
    payload = _golden_catalog()
    payload["items"].reverse()
    database = _database(tmp_path)
    CatalogRevisionPublisher(database).publish(stage_catalog(payload))

    with sqlite3.connect(database.path) as connection:
        item_rows = connection.execute("SELECT item_id FROM catalog_items ORDER BY rowid").fetchall()
        text_rows = connection.execute("SELECT item_id, locale FROM catalog_texts ORDER BY rowid").fetchall()

    assert item_rows == [("fixture-base",), ("fixture-part",)]
    assert text_rows == [
        ("fixture-base", "en"),
        ("fixture-base", "zh-CN"),
        ("fixture-part", "en"),
        ("fixture-part", "zh-CN"),
    ]


def test_activation_fails_if_revision_is_missing() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE catalog_revisions(revision_id TEXT PRIMARY KEY, active INTEGER NOT NULL)")

    with pytest.raises(RuntimeError, match="disappeared before activation"):
        _activate(connection, "missing")
