from __future__ import annotations

import json
import sqlite3
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, cast

import pytest

from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionDTO, CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.head_taxonomy_contract import HEAD_TAXONOMY_ROLES
from tarkov_optimizer_cli.head_taxonomy_provider import RelationalHeadTaxonomyProvider
from tarkov_optimizer_cli.loadout_head import evaluate_head_loadout
from tarkov_optimizer_cli.migrations import MIGRATIONS, SCHEMA_VERSION

ROOT = Path(__file__).parents[3]
GOLDEN = ROOT / "docs" / "development" / "golden" / "m3-head-and-substitute.json"


def _payload(*, revision: str = "catalog-head", include_taxonomy: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "revisionId": revision,
        "categoryConflictsComplete": True,
        "slotConflictsComplete": True,
        "categories": [{"categoryId": f"role-{role}"} for role in HEAD_TAXONOMY_ROLES],
        "items": [
            {
                "itemId": "helmet-item",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Helmet"}},
                "categoryIds": ["role-helmet"],
            }
        ],
    }
    if include_taxonomy:
        payload["headTaxonomy"] = {
            "taxonomyVersion": "head-v1",
            "complete": True,
            "roles": [{"role": role, "categoryId": f"role-{role}"} for role in HEAD_TAXONOMY_ROLES],
        }
    return payload


def _database(tmp_path: Path, *, include_taxonomy: bool = True) -> DatabaseManager:
    database = DatabaseManager(tmp_path / "head-taxonomy.sqlite3")
    database.initialize()
    CatalogRevisionPublisher(database).publish(stage_catalog(_payload(include_taxonomy=include_taxonomy)))
    return database


def _context(*, revision: str = "catalog-head", schema_version: int = SCHEMA_VERSION) -> ComputationContext:
    return ComputationContext(
        schema_version,
        "pve",
        revision,
        "economy-not-read",
        None,
        "loadout-v1",
        (("disabledItemsRevision", 0),),
    )


def _create_v13_catalog(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        for version in range(1, 14):
            connection.executescript(
                "BEGIN IMMEDIATE;\n"
                + MIGRATIONS[version]
                + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
                + f"VALUES ({version}, '2026-01-01T00:00:00+00:00');\n"
                + f"PRAGMA user_version={version};\nCOMMIT;"
            )
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active,"
            "category_conflicts_complete,slot_conflicts_complete) "
            "VALUES ('catalog-head','manifest',?, ?,1,'fixture','now',1,1,1)",
            ("a" * 64, "b" * 64),
        )
        for role in HEAD_TAXONOMY_ROLES:
            connection.execute(
                "INSERT INTO catalog_categories(revision_id,category_id,raw_json) VALUES (?,?,?)",
                ("catalog-head", f"role-{role}", "{}"),
            )


def test_complete_bound_taxonomy_returns_frozen_deterministic_projection(tmp_path: Path) -> None:
    database = _database(tmp_path)
    context = _context()

    loaded = RelationalHeadTaxonomyProvider(database).load(context)

    assert loaded.context_identity == context.identity
    assert loaded.catalog_revision == "catalog-head"
    assert loaded.taxonomy_version == "head-v1"
    assert loaded.taxonomy.helmet_categories == frozenset({"role-helmet"})
    assert loaded.taxonomy.eye_coverage_categories == frozenset({"role-eye_coverage"})
    assert loaded.as_dict()["categories"] == {role: [f"role-{role}"] for role in HEAD_TAXONOMY_ROLES}
    with pytest.raises(FrozenInstanceError):
        loaded.taxonomy_version = "changed"  # type: ignore[misc]


def test_v13_revision_migrates_incomplete_and_never_guesses_from_category_names(tmp_path: Path) -> None:
    migrated_path = tmp_path / "v13.sqlite3"
    _create_v13_catalog(migrated_path)
    migrated = DatabaseManager(migrated_path)
    assert migrated.initialize()["schemaBefore"] == 13

    with pytest.raises(AppError) as old_revision:
        RelationalHeadTaxonomyProvider(migrated).load(_context())
    assert old_revision.value.code == "head_taxonomy_incomplete"

    unsigned_by_taxonomy = _database(tmp_path / "new", include_taxonomy=False)
    with pytest.raises(AppError) as no_guessing:
        RelationalHeadTaxonomyProvider(unsigned_by_taxonomy).load(_context())
    assert no_guessing.value.code == "head_taxonomy_incomplete"


def test_stale_catalog_is_rejected_unless_caller_explicitly_allows_it(tmp_path: Path) -> None:
    database = _database(tmp_path)
    CatalogRevisionPublisher(database).publish(stage_catalog(_payload(revision="catalog-new")))

    with pytest.raises(AppError) as error:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert error.value.code == "head_taxonomy_catalog_stale"

    loaded = RelationalHeadTaxonomyProvider(database).load(_context(), require_active=False)
    assert loaded.catalog_revision == "catalog-head"


def test_missing_catalog_header_and_schema_contract_fail_closed(tmp_path: Path) -> None:
    database = _database(tmp_path / "catalog")
    with pytest.raises(AppError) as missing_catalog:
        RelationalHeadTaxonomyProvider(database).load(_context(revision="missing"))
    assert missing_catalog.value.code == "head_taxonomy_catalog_missing"

    database = _database(tmp_path / "unsigned")
    with database.write_session() as connection, connection:
        connection.execute("UPDATE catalog_revisions SET content_sha256='not-a-sha' WHERE revision_id='catalog-head'")
    with pytest.raises(AppError) as unsigned:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert unsigned.value.code == "head_taxonomy_catalog_unsigned"

    database = _database(tmp_path / "header")
    with database.write_session() as connection, connection:
        connection.execute("DELETE FROM catalog_head_taxonomies WHERE revision_id='catalog-head'")
    with pytest.raises(AppError) as missing_header:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert missing_header.value.code == "head_taxonomy_missing"

    database = _database(tmp_path / "table")
    with database.write_session() as connection, connection:
        connection.execute("DROP TABLE catalog_head_taxonomy_roles")
    with pytest.raises(AppError) as missing_table:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert missing_table.value.code == "head_taxonomy_contract_missing"
    assert missing_table.value.details["missingTables"] == ("catalog_head_taxonomy_roles",)

    database = _database(tmp_path / "column")
    with database.write_session() as connection, connection:
        connection.execute("DROP TABLE catalog_head_taxonomy_roles")
        connection.execute("CREATE TABLE catalog_head_taxonomy_roles(revision_id TEXT, role TEXT)")
    with pytest.raises(AppError) as missing_column:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert missing_column.value.code == "head_taxonomy_contract_missing"
    assert missing_column.value.details["missingColumns"] == {"catalog_head_taxonomy_roles": ("category_id",)}


def test_tampered_relation_and_header_identities_fail_closed(tmp_path: Path) -> None:
    database = _database(tmp_path)
    with database.write_session() as connection, connection:
        connection.execute(
            "DELETE FROM catalog_head_taxonomy_roles WHERE revision_id=? AND role=?",
            ("catalog-head", "thermal"),
        )

    with pytest.raises(AppError) as missing_role:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert missing_role.value.code == "head_taxonomy_roles_incomplete"
    assert missing_role.value.details["missingRoles"] == ("thermal",)

    database = _database(tmp_path / "digest")
    with database.write_session() as connection, connection:
        connection.execute(
            "UPDATE catalog_head_taxonomies SET content_sha256=? WHERE revision_id='catalog-head'",
            ("0" * 64,),
        )
    with pytest.raises(AppError) as digest:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert digest.value.code == "head_taxonomy_content_tampered"

    database = _database(tmp_path / "binding")
    with database.write_session() as connection, connection:
        connection.execute(
            "UPDATE catalog_head_taxonomies SET catalog_content_sha256=? WHERE revision_id='catalog-head'",
            ("0" * 64,),
        )
    with pytest.raises(AppError) as binding:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert binding.value.code == "head_taxonomy_catalog_binding_mismatch"


@pytest.mark.parametrize(
    ("declared_roles_json", "expected_code"),
    [
        ("not-json", "head_taxonomy_roles_invalid"),
        ("{}", "head_taxonomy_roles_invalid"),
        (json.dumps([*HEAD_TAXONOMY_ROLES, HEAD_TAXONOMY_ROLES[0]]), "head_taxonomy_roles_invalid"),
        (json.dumps([*HEAD_TAXONOMY_ROLES[:-1], "unknown"]), "head_taxonomy_roles_incomplete"),
    ],
)
def test_tampered_declared_roles_fail_closed(
    tmp_path: Path,
    declared_roles_json: str,
    expected_code: str,
) -> None:
    database = _database(tmp_path)
    with database.write_session() as connection, connection:
        connection.execute(
            "UPDATE catalog_head_taxonomies SET declared_roles_json=? WHERE revision_id='catalog-head'",
            (declared_roles_json,),
        )

    with pytest.raises(AppError) as error:
        RelationalHeadTaxonomyProvider(database).load(_context())

    assert error.value.code == expected_code


def test_duplicate_relation_unstable_text_and_invalid_boolean_tampering_fail_closed(tmp_path: Path) -> None:
    database = _database(tmp_path / "duplicate")
    with sqlite3.connect(database.path) as connection:
        rows = connection.execute(
            "SELECT revision_id,role,category_id FROM catalog_head_taxonomy_roles ORDER BY role,category_id"
        ).fetchall()
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("DROP TABLE catalog_head_taxonomy_roles")
        connection.execute("CREATE TABLE catalog_head_taxonomy_roles(revision_id TEXT, role TEXT, category_id TEXT)")
        connection.executemany("INSERT INTO catalog_head_taxonomy_roles VALUES (?,?,?)", [*rows, rows[0]])
    with pytest.raises(AppError) as duplicate:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert duplicate.value.code == "head_taxonomy_duplicate"

    database = _database(tmp_path / "text")
    with sqlite3.connect(database.path) as connection:
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute(
            "UPDATE catalog_head_taxonomies SET taxonomy_version=' head-v1' WHERE revision_id='catalog-head'"
        )
    with pytest.raises(AppError) as unstable:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert unstable.value.code == "head_taxonomy_value_invalid"

    database = _database(tmp_path / "boolean")
    with sqlite3.connect(database.path) as connection:
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute("UPDATE catalog_head_taxonomies SET complete=2 WHERE revision_id='catalog-head'")
    with pytest.raises(AppError) as invalid_boolean:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert invalid_boolean.value.code == "head_taxonomy_boolean_invalid"

    database = _database(tmp_path / "active-boolean")
    with sqlite3.connect(database.path) as connection:
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute("UPDATE catalog_revisions SET active=2 WHERE revision_id='catalog-head'")
    with pytest.raises(AppError) as invalid_active:
        RelationalHeadTaxonomyProvider(database).load(_context(), require_active=False)
    assert invalid_active.value.code == "head_taxonomy_boolean_invalid"
    assert invalid_active.value.details["field"] == "catalog_revisions.active"


def test_orphan_and_unknown_role_tampering_fail_closed_without_name_inference(tmp_path: Path) -> None:
    database = _database(tmp_path)
    with sqlite3.connect(database.path) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "UPDATE catalog_head_taxonomy_roles SET category_id='helmet-looking-name' "
            "WHERE revision_id='catalog-head' AND role='helmet'"
        )
    with pytest.raises(AppError) as orphan:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert orphan.value.code == "head_taxonomy_category_orphan"

    database = _database(tmp_path / "role")
    with sqlite3.connect(database.path) as connection:
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute(
            "UPDATE catalog_head_taxonomy_roles SET role='helmet_name_guess' "
            "WHERE revision_id='catalog-head' AND role='helmet'"
        )
    with pytest.raises(AppError) as unknown:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert unknown.value.code == "head_taxonomy_role_unknown"


def test_capability_and_context_schema_mismatch_fail_before_projection(tmp_path: Path) -> None:
    database = _database(tmp_path)
    with database.write_session() as connection, connection:
        connection.execute(
            "UPDATE catalog_revisions SET category_conflicts_complete=0 WHERE revision_id='catalog-head'"
        )

    with pytest.raises(AppError) as capability:
        RelationalHeadTaxonomyProvider(database).load(_context())
    assert capability.value.code == "head_taxonomy_catalog_capability_missing"
    assert capability.value.details["missingCapabilities"] == ("category_conflicts",)

    with pytest.raises(AppError) as schema:
        RelationalHeadTaxonomyProvider(database).load(_context(schema_version=SCHEMA_VERSION - 1))
    assert schema.value.code == "head_taxonomy_context_schema_mismatch"


def test_published_taxonomy_drives_approved_head_golden_recursive_chain(tmp_path: Path) -> None:
    fixture = cast(dict[str, Any], json.loads(GOLDEN.read_text(encoding="utf-8")))
    expected_head = cast(dict[str, Any], fixture["head"])
    payload = _payload()
    payload["items"] = [
        {
            "itemId": "helmet-alpha",
            "width": 1,
            "height": 1,
            "stackMaxSize": 1,
            "texts": {"en": {"name": "Helmet Alpha"}},
            "categoryIds": ["role-helmet"],
            "slots": [{"slotId": "face_shield", "required": False, "allowedItemIds": ["face-shield-alpha"]}],
        },
        {
            "itemId": "face-shield-alpha",
            "width": 1,
            "height": 1,
            "stackMaxSize": 1,
            "texts": {"en": {"name": "Face Shield Alpha"}},
            "categoryIds": ["role-attachment", "role-face_cover", "role-eye_coverage"],
            "slots": [
                {
                    "slotId": "shield_attachment",
                    "required": False,
                    "allowedItemIds": ["shield-insert-alpha"],
                }
            ],
        },
        {
            "itemId": "shield-insert-alpha",
            "width": 1,
            "height": 1,
            "stackMaxSize": 1,
            "texts": {"en": {"name": "Shield Insert Alpha"}},
            "categoryIds": ["role-attachment"],
        },
    ]
    database = DatabaseManager(tmp_path / "golden.sqlite3")
    database.initialize()
    staged = stage_catalog(payload)
    domain_items = CatalogRevisionDTO.from_mapping(payload).items
    CatalogRevisionPublisher(database).publish(staged)
    taxonomy = RelationalHeadTaxonomyProvider(database).load(_context()).taxonomy

    result = evaluate_head_loadout(
        domain_items,
        taxonomy,
        helmet_id="helmet-alpha",
        selected_item_ids=("shield-insert-alpha", "face-shield-alpha"),
    )

    accepted = next(row for row in expected_head["candidates"] if row["candidate_id"] == "head-accepted-chain")
    assert result.compatible is accepted["accepted"]
    assert result.rejections == ()
    assert [
        {"parent": edge.parent_item_id, "slot": edge.slot_id, "child": edge.item_id} for edge in result.attachment_chain
    ] == expected_head["allowed_recursive_chain"]
