from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

import tarkov_optimizer_cli.database as database_module
from tarkov_optimizer_cli.database import DatabaseManager, sha256_file
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.migrations import MIGRATION_001, MIGRATIONS, SCHEMA_VERSION


def _create_database_at_version(path: Path, version: int) -> None:
    with sqlite3.connect(path) as connection:
        for target in range(1, version + 1):
            connection.executescript(
                "BEGIN IMMEDIATE;\n"
                + MIGRATIONS[target]
                + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
                + f"VALUES ({target}, '2026-01-01T00:00:00+00:00');\n"
                + f"PRAGMA user_version={target};\nCOMMIT;"
            )


def _create_v1_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            "BEGIN IMMEDIATE;\n" + MIGRATION_001 + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
            "VALUES (1, '2026-01-01T00:00:00+00:00');\n"
            "PRAGMA user_version=1;\n"
            "COMMIT;"
        )


def _create_v3_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        for version in range(1, 4):
            connection.executescript(
                "BEGIN IMMEDIATE;\n"
                + MIGRATIONS[version]
                + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
                + f"VALUES ({version}, '2026-01-01T00:00:00+00:00');\n"
                + f"PRAGMA user_version={version};\nCOMMIT;"
            )


def _create_v11_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        for version in range(1, 12):
            connection.executescript(
                "BEGIN IMMEDIATE;\n"
                + MIGRATIONS[version]
                + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
                + f"VALUES ({version}, '2026-01-01T00:00:00+00:00');\n"
                + f"PRAGMA user_version={version};\nCOMMIT;"
            )


def _create_v12_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        for version in range(1, 13):
            connection.executescript(
                "BEGIN IMMEDIATE;\n"
                + MIGRATIONS[version]
                + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
                + f"VALUES ({version}, '2026-01-01T00:00:00+00:00');\n"
                + f"PRAGMA user_version={version};\nCOMMIT;"
            )


def _create_v13_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        for version in range(1, 14):
            connection.executescript(
                "BEGIN IMMEDIATE;\n"
                + MIGRATIONS[version]
                + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
                + f"VALUES ({version}, '2026-01-01T00:00:00+00:00');\n"
                + f"PRAGMA user_version={version};\nCOMMIT;"
            )


def _create_v15_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        for version in range(1, 16):
            connection.executescript(
                "BEGIN IMMEDIATE;\n"
                + MIGRATIONS[version]
                + "\nINSERT INTO platform_schema_migrations(version, applied_at) "
                + f"VALUES ({version}, '2026-01-01T00:00:00+00:00');\n"
                + f"PRAGMA user_version={version};\nCOMMIT;"
            )


def test_schema_v16_adds_immutable_delivery_receipts(tmp_path: Path) -> None:
    database = tmp_path / "v15.sqlite3"
    _create_v15_database(database)

    result = DatabaseManager(database).initialize()

    assert result["schemaBefore"] == 15
    assert result["schemaVersion"] == SCHEMA_VERSION
    with sqlite3.connect(database) as connection:
        names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type IN ('table','trigger') AND name LIKE 'loadout_delivery_%'"
            )
        }
    assert names == {
        "loadout_delivery_exports",
        "loadout_delivery_exports_immutable_delete",
        "loadout_delivery_exports_immutable_update",
        "loadout_delivery_receipts",
        "loadout_delivery_receipts_immutable_delete",
        "loadout_delivery_receipts_immutable_update",
    }


@pytest.mark.parametrize("start_version", range(1, SCHEMA_VERSION))
def test_every_prior_schema_head_upgrades_to_current_without_losing_marker(
    tmp_path: Path,
    start_version: int,
) -> None:
    database = tmp_path / f"v{start_version}.sqlite3"
    _create_database_at_version(database, start_version)
    marker = f'"kept-from-v{start_version}"'
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO platform_settings(key,value_json,revision,updated_at) VALUES (?,?,1,'2026-01-01')",
            (f"migration-marker-v{start_version}", marker),
        )

    manager = DatabaseManager(database)
    first = manager.initialize()
    second = manager.initialize()

    assert first["schemaBefore"] == start_version
    assert first["schemaVersion"] == SCHEMA_VERSION
    assert first["changed"] is True
    assert second["schemaBefore"] == second["schemaVersion"] == SCHEMA_VERSION
    assert second["changed"] is False
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
        assert connection.execute("SELECT version FROM platform_schema_migrations ORDER BY version").fetchall() == [
            (version,) for version in range(1, SCHEMA_VERSION + 1)
        ]
        assert connection.execute(
            "SELECT value_json FROM platform_settings WHERE key=?",
            (f"migration-marker-v{start_version}",),
        ).fetchone() == (marker,)
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("SELECT COUNT(*) FROM platform_schema_migrations WHERE version=16").fetchone() == (1,)


@pytest.mark.parametrize("start_version", range(1, SCHEMA_VERSION))
def test_every_prior_schema_head_rolls_back_a_failing_next_migration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    start_version: int,
) -> None:
    database = tmp_path / f"rollback-v{start_version}.sqlite3"
    _create_database_at_version(database, start_version)
    marker_key = f"rollback-marker-v{start_version}"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO platform_settings(key,value_json,revision,updated_at) VALUES (?, '\"kept\"', 1, 'now')",
            (marker_key,),
        )
    next_version = start_version + 1
    failing = dict(MIGRATIONS)
    failing[next_version] = "CREATE TABLE migration_should_rollback(value TEXT); SELECT * FROM no_such_table;"
    monkeypatch.setattr(database_module, "MIGRATIONS", failing)

    with pytest.raises(sqlite3.OperationalError):
        DatabaseManager(database).initialize()

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (start_version,)
        assert connection.execute("SELECT version FROM platform_schema_migrations ORDER BY version").fetchall() == [
            (version,) for version in range(1, start_version + 1)
        ]
        assert connection.execute("SELECT value_json FROM platform_settings WHERE key=?", (marker_key,)).fetchone() == (
            '"kept"',
        )
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_schema WHERE type='table' AND name='migration_should_rollback'"
        ).fetchone() == (0,)
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_schema_v14_marks_existing_catalog_taxonomy_incomplete_exactly_once(tmp_path: Path) -> None:
    database = tmp_path / "v13.sqlite3"
    _create_v13_database(database)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active) "
            "VALUES ('old','manifest',?, 'numeric',1,'fixture','now',1)",
            ("a" * 64,),
        )
        connection.execute(
            "INSERT INTO catalog_categories(revision_id,category_id,raw_json) VALUES ('old','helmet','{}')"
        )

    manager = DatabaseManager(database)
    first = manager.initialize()
    second = manager.initialize()

    assert first["schemaBefore"] == 13
    assert first["schemaVersion"] == SCHEMA_VERSION
    assert first["changed"] is True
    assert second["schemaBefore"] == SCHEMA_VERSION
    assert second["schemaVersion"] == SCHEMA_VERSION
    assert second["changed"] is False
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT taxonomy_version,catalog_content_sha256,content_sha256,declared_roles_json,complete "
            "FROM catalog_head_taxonomies WHERE revision_id='old'"
        ).fetchone() == (None, "a" * 64, None, "[]", 0)
        assert connection.execute("SELECT COUNT(*) FROM catalog_head_taxonomy_roles").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM platform_schema_migrations WHERE version=14").fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM platform_schema_migrations WHERE version=15").fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM platform_schema_migrations WHERE version=16").fetchone() == (1,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_schema_v13_adds_preset_relations_and_preserves_v12_catalog(tmp_path: Path) -> None:
    database = tmp_path / "v12.sqlite3"
    _create_v12_database(database)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active) "
            "VALUES ('old','manifest','content','numeric',1,'fixture','now',1)"
        )
        connection.execute(
            "INSERT INTO catalog_items(revision_id,item_id,content_sha256,source_path,raw_json,width,height,"
            "stack_max_size) VALUES ('old','gun','item','fixture','{}',1,1,1)"
        )

    result = DatabaseManager(database).initialize()

    assert result["schemaBefore"] == 12
    assert result["schemaVersion"] == SCHEMA_VERSION
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT item_id FROM catalog_items WHERE revision_id='old'").fetchone() == ("gun",)
        assert connection.execute(
            "SELECT presets_complete FROM catalog_revisions WHERE revision_id='old'"
        ).fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM catalog_presets").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM catalog_preset_contents").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM catalog_item_types").fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_schema_v4_adds_rebuildable_route_cache_once(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    _create_v3_database(database)

    manager = DatabaseManager(database)
    first = manager.initialize()
    second = manager.initialize()

    assert first["schemaBefore"] == 3
    assert first["schemaVersion"] == SCHEMA_VERSION
    assert first["changed"] is True
    assert second["schemaBefore"] == SCHEMA_VERSION
    assert second["schemaVersion"] == SCHEMA_VERSION
    assert second["changed"] is False
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
        assert connection.execute("SELECT version FROM platform_schema_migrations ORDER BY version").fetchall() == [
            (version,) for version in range(1, SCHEMA_VERSION + 1)
        ]
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(economy_routes)")}
        assert {
            "cache_key",
            "schema_version",
            "mode",
            "catalog_revision_id",
            "economy_generation_id",
            "profile_revision_id",
            "rules_version",
            "computation_context_identity",
            "parameters_identity",
            "item_id",
            "quantity",
            "source_policy",
            "availability_mode",
            "max_depth",
            "result_json",
            "result_sha256",
            "created_at",
            "accessed_at",
        } <= columns
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_schema_v12_backfills_and_freezes_platform_loadout_indexes(tmp_path: Path) -> None:
    database = tmp_path / "v11.sqlite3"
    _create_v11_database(database)
    result_id = "a" * 64
    sensitivity_id = "b" * 64
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active) "
            "VALUES ('cat','manifest','content','numeric',1,'fixture','now',1)"
        )
        connection.execute(
            "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
            "source_fetched_at,source_label,published_at,active) "
            "VALUES ('eco','cat','pve','hash','now','fixture','now',1)"
        )
        connection.execute(
            "INSERT INTO loadout_results(result_id,mode,context_schema_version,catalog_revision_id,"
            "economy_generation_id,rules_version,parameters_json,computation_context_identity,solution_id,"
            "request_json,request_sha256,valid,violation_codes_json,payload_json,payload_sha256,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                result_id,
                "pve",
                11,
                "cat",
                "eco",
                "loadout-v1",
                "{}",
                "c" * 64,
                "d" * 64,
                "{}",
                "e" * 64,
                1,
                "[]",
                "{}",
                "f" * 64,
                "now",
            ),
        )
        connection.execute(
            "INSERT INTO loadout_sensitivity_runs(sensitivity_id,result_id,mode,context_schema_version,"
            "catalog_revision_id,economy_generation_id,rules_version,parameters_json,"
            "computation_context_identity,request_json,request_sha256,status,boundaries_proven,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sensitivity_id,
                result_id,
                "pve",
                11,
                "cat",
                "eco",
                "loadout-v1",
                "{}",
                "c" * 64,
                "{}",
                "e" * 64,
                "complete",
                1,
                "now",
            ),
        )

    result = DatabaseManager(database).initialize()

    assert result["schemaBefore"] == 11
    assert result["schemaVersion"] == SCHEMA_VERSION
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT result_id,module,parent_result_id,payload_json FROM platform_results ORDER BY result_id"
        ).fetchall()
        assert [(row[0], row[1], row[2], json.loads(row[3])) for row in rows] == [
            (result_id, "loadout", None, {"domainResultId": result_id, "kind": "loadout"}),
            (
                sensitivity_id,
                "loadout_sensitivity",
                result_id,
                {"domainResultId": sensitivity_id, "kind": "loadout_sensitivity"},
            ),
        ]
        with pytest.raises(sqlite3.IntegrityError, match="platform_result_immutable"):
            connection.execute("UPDATE platform_results SET payload_json='{}' WHERE result_id=?", (result_id,))


def _insert_catalog_fixture(connection: sqlite3.Connection) -> None:
    connection.execute(
        "INSERT INTO catalog_revisions "
        "(revision_id, migration_legacy_hash, content_sha256, numeric_content_sha256, m2_eligible, "
        "source_label, created_at, active) VALUES "
        "('cat-1', 'cat-hash-1', 'content-1', 'numeric-1', 1, "
        "'fixture', '2026-01-01T00:00:00+00:00', 1)"
    )
    connection.execute(
        "INSERT INTO catalog_items "
        "(revision_id, item_id, content_sha256, source_path, raw_json, width, height, stack_max_size) "
        "VALUES ('cat-1', 'item-1', 'item-hash-1', 'fixture/item-1.json', '{}', 2, 1, 1)"
    )


def _write_manifest(database: Path, schema_version: int) -> None:
    Path(str(database) + ".manifest.json").write_text(
        json.dumps(
            {
                "schemaVersion": schema_version,
                "applicationVersion": "0.1.0",
                "createdAt": "2026-01-01T00:00:00+00:00",
                "sha256": sha256_file(database),
                "sourceDatabaseId": "fixture-source",
            }
        ),
        encoding="utf-8",
    )


def test_schema_v3_migrates_v1_once_and_preserves_v1_rows(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    _create_v1_database(database)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO platform_settings(key, value_json, revision, updated_at) "
            "VALUES ('v1-evidence', '\"kept\"', 1, '2026-01-01T00:00:00+00:00')"
        )
        connection.execute(
            "INSERT INTO catalog_revisions "
            "(revision_id, manifest_hash, source_label, created_at, active) "
            "VALUES ('v1-catalog', 'v1-catalog-hash', 'v1', '2026-01-01T00:00:00+00:00', 1)"
        )
        connection.execute(
            "INSERT INTO catalog_items "
            "(revision_id, item_id, content_sha256, source_path, raw_json) "
            "VALUES ('v1-catalog', 'v1-item', 'v1-item-hash', 'v1-item.json', '{}')"
        )

    manager = DatabaseManager(database)
    first = manager.initialize()
    second = manager.initialize()

    assert first == {
        "database": first["database"],
        "schemaBefore": 1,
        "schemaVersion": SCHEMA_VERSION,
        "changed": True,
    }
    assert second["schemaBefore"] == SCHEMA_VERSION
    assert second["schemaVersion"] == SCHEMA_VERSION
    assert second["changed"] is False
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
        assert connection.execute("SELECT version FROM platform_schema_migrations ORDER BY version").fetchall() == [
            (version,) for version in range(1, SCHEMA_VERSION + 1)
        ]
        assert connection.execute("SELECT value_json FROM platform_settings WHERE key='v1-evidence'").fetchone() == (
            '"kept"',
        )
        assert connection.execute(
            "SELECT width, height, stack_max_size FROM catalog_items WHERE item_id='v1-item'"
        ).fetchone() == (1, 1, 1)
        assert connection.execute(
            "SELECT content_sha256, numeric_content_sha256, m2_eligible "
            "FROM catalog_revisions WHERE revision_id='v1-catalog'"
        ).fetchone() == (None, None, 0)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_schema_v3_has_catalog_economy_and_profile_tables(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    DatabaseManager(database).initialize()

    with sqlite3.connect(database) as connection:
        table_names = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        item_columns = {
            str(row[1]): (str(row[2]), int(row[3])) for row in connection.execute("PRAGMA table_info(catalog_items)")
        }

    assert {
        "catalog_revisions",
        "catalog_items",
        "catalog_texts",
        "catalog_aliases",
        "catalog_categories",
        "catalog_slots",
        "catalog_relationships",
        "economy_generations",
        "economy_quotes",
        "economy_barters",
        "economy_barter_inputs",
        "economy_fees",
        "economy_price_history",
        "profile_profiles",
        "profile_revisions",
        "profile_trader_levels",
        "profile_task_states",
    } <= table_names
    assert item_columns["width"] == ("INTEGER", 1)
    assert item_columns["height"] == ("INTEGER", 1)
    assert item_columns["stack_max_size"] == ("INTEGER", 1)


def test_schema_v11_adds_relational_loadout_attributes_with_incomplete_legacy_defaults(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    _create_v3_database(database)
    DatabaseManager(database).initialize()

    with sqlite3.connect(database) as connection:
        revision_columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(catalog_revisions)")}
        assert {"loadout_attributes_complete", "attribute_scale"} <= revision_columns
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,source_label,created_at,active) "
            "VALUES ('legacy','legacy-hash','fixture','2026-01-01',0)"
        )
        assert connection.execute(
            "SELECT loadout_attributes_complete,attribute_scale FROM catalog_revisions WHERE revision_id='legacy'"
        ).fetchone() == (0, 1000)
        table_sql = str(
            connection.execute(
                "SELECT sql FROM sqlite_schema WHERE type='table' AND name='catalog_item_attributes'"
            ).fetchone()[0]
        )
        assert "value_scaled" in table_sql


def test_schema_v9_adds_loadout_storage_and_enforces_immutable_results(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    result_id = "a" * 64
    solution_id = "b" * 64
    context_id = "c" * 64
    request_hash = "d" * 64
    payload_hash = "e" * 64
    sensitivity_id = "f" * 64

    with manager.write_session() as connection:
        _insert_catalog_fixture(connection)
        connection.execute(
            "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
            "source_fetched_at,source_label,published_at,active) VALUES "
            "('eco','cat-1','pve','eco-hash','2026-01-01','fixture','2026-01-01',1)"
        )
        connection.execute(
            "INSERT INTO loadout_plans(plan_id,mode,root_item_id,plan_kind,request_json,request_sha256,"
            "created_at,updated_at) VALUES ('plan','pve','item-1','from_zero','{}',?,"
            "'2026-01-01','2026-01-01')",
            (request_hash,),
        )
        connection.execute(
            "INSERT INTO loadout_results(result_id,plan_id,mode,context_schema_version,catalog_revision_id,"
            "economy_generation_id,rules_version,parameters_json,computation_context_identity,solution_id,"
            "request_json,request_sha256,valid,"
            "violation_codes_json,payload_json,payload_sha256,created_at) VALUES "
            "(?,'plan','pve',1,'cat-1','eco','loadout-v1','{}',?,?,'{}',?,1,'[]','{}',?,'2026-01-01')",
            (result_id, context_id, solution_id, request_hash, payload_hash),
        )
        connection.execute(
            "INSERT INTO loadout_procurement_batches(result_id,batch_id,source_kind,quantity,gross_cost_rub,"
            "recovery_rub,net_cost_rub,evidence_json) VALUES (?, 'batch', 'route', 1, 100, 25, 75, '{}')",
            (result_id,),
        )
        connection.execute(
            "INSERT INTO loadout_result_nodes(result_id,catalog_revision_id,instance_id,item_id,path_key,"
            "occurrence,procurement_batch_id) VALUES (?,'cat-1',?,'item-1','root:item-1',0,'batch')",
            (result_id, "1" * 64),
        )
        connection.execute(
            "INSERT INTO loadout_sensitivity_runs(sensitivity_id,result_id,mode,context_schema_version,"
            "catalog_revision_id,economy_generation_id,rules_version,parameters_json,"
            "computation_context_identity,request_json,request_sha256,status,boundaries_proven,created_at) VALUES "
            "(?,?,'pve',1,'cat-1','eco','loadout-v1','{}',?,'{}',?,'complete',1,'2026-01-01')",
            (sensitivity_id, result_id, context_id, request_hash),
        )
        connection.execute(
            "INSERT INTO loadout_sensitivity_points(sensitivity_id,axis,point_index,requested_value,"
            "solution_id,proof_status,selectable,point_json) VALUES (?, 'budget',0,'150000',?,"
            "'optimal',1,'{}')",
            (sensitivity_id, solution_id),
        )

        with pytest.raises(sqlite3.IntegrityError, match="loadout_result_immutable"):
            connection.execute("UPDATE loadout_results SET valid=0 WHERE result_id=?", (result_id,))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO loadout_procurement_batches VALUES (?, 'bad', 'route', 1, 100, 25, 74, '{}')",
                (result_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO loadout_results(result_id,mode,context_schema_version,catalog_revision_id,"
                "economy_generation_id,rules_version,parameters_json,computation_context_identity,solution_id,"
                "request_json,request_sha256,valid,"
                "violation_codes_json,payload_json,payload_sha256,created_at) VALUES "
                "(?,'pve',1,'cat-1','eco','loadout-v1','{}',?,?,'{}',?,0,'[]','{}',?,'2026-01-01')",
                ("9" * 64, context_id, solution_id, request_hash, payload_hash),
            )

        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_v3_backfills_only_verified_dimensions_and_keeps_old_revisions_ineligible(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    _create_v1_database(database)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id, manifest_hash, source_label, created_at, active) "
            "VALUES ('old', 'old-manifest', 'fixture', '2026-01-01', 1)"
        )
        connection.execute(
            "INSERT INTO catalog_items(revision_id,item_id,content_sha256,source_path,raw_json) "
            "VALUES ('old','valid','a','a.json','{\"width\":2,\"height\":3,\"stackMaxSize\":4}'), "
            "('old','missing','b','b.json','{\"width\":9,\"height\":8}')"
        )

    DatabaseManager(database).initialize()

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT item_id,width,height,stack_max_size FROM catalog_items ORDER BY item_id"
        ).fetchall() == [("missing", 1, 1, 1), ("valid", 2, 3, 4)]
        assert connection.execute(
            "SELECT source_manifest_hash,content_sha256,numeric_content_sha256,m2_eligible FROM catalog_revisions"
        ).fetchone() == (None, None, None, 0)


def test_v3_barter_inputs_are_complete_and_economy_rejects_ineligible_catalog(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        _insert_catalog_fixture(connection)
        connection.execute(
            "INSERT INTO catalog_items"
            "(revision_id,item_id,content_sha256,source_path,raw_json,width,height,stack_max_size) "
            "VALUES ('cat-1','input-1','input-hash','input.json','{}',1,1,1)"
        )
        connection.execute(
            "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
            "source_fetched_at,source_label,published_at,active) VALUES "
            "('eco','cat-1','pve','eco-hash','2026-01-01','fixture','2026-01-01',1)"
        )
        connection.execute(
            "INSERT INTO economy_barters(generation_id,mode,catalog_revision_id,barter_id,output_item_id,"
            "output_count) VALUES ('eco','pve','cat-1','barter-1','item-1',1)"
        )
        connection.execute(
            "INSERT INTO economy_barter_inputs"
            "(generation_id,mode,catalog_revision_id,barter_id,input_item_id,quantity) "
            "VALUES ('eco','pve','cat-1','barter-1','input-1',2)"
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO economy_barter_inputs VALUES ('eco','pvp','cat-1','barter-1','input-1',2)")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO economy_barter_inputs VALUES ('eco','pve','cat-1','barter-1','input-1',0)")
        connection.execute("UPDATE catalog_revisions SET active=0, m2_eligible=0 WHERE revision_id='cat-1'")
        with pytest.raises(sqlite3.IntegrityError, match="catalog_revision_not_m2_eligible"):
            connection.execute(
                "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
                "source_fetched_at,source_label,published_at,active) VALUES "
                "('blocked','cat-1','pvp','blocked','2026-01-01','fixture','2026-01-01',0)"
            )


def test_schema_v3_enforces_mode_active_integer_and_quote_constraints(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        _insert_catalog_fixture(connection)
        for mode, generation in (("pve", "eco-pve"), ("pvp", "eco-pvp"), ("pvps", "eco-pvps")):
            connection.execute(
                "INSERT INTO economy_generations "
                "(generation_id, catalog_revision_id, mode, content_sha256, source_fetched_at, "
                "source_label, published_at, active) VALUES (?, 'cat-1', ?, ?, "
                "'2026-01-01T00:00:00+00:00', 'fixture', '2026-01-01T00:00:01+00:00', 1)",
                (generation, mode, f"hash-{mode}"),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO economy_generations VALUES "
                "('eco-pve-2', 'cat-1', 'pve', 'hash-pve-2', '2026-01-01T00:00:00+00:00', "
                "'fixture', '2026-01-01T00:00:02+00:00', 1)"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO economy_generations VALUES "
                "('eco-arena', 'cat-1', 'arena', 'hash-arena', '2026-01-01T00:00:00+00:00', "
                "'fixture', '2026-01-01T00:00:02+00:00', 0)"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO catalog_items "
                "(revision_id, item_id, content_sha256, source_path, raw_json, width, height, stack_max_size) "
                "VALUES ('cat-1', 'bad-size', 'bad-size-hash', 'fixture/bad.json', '{}', 0, 1, 1)"
            )

        connection.execute(
            "INSERT INTO economy_quotes "
            "(generation_id, mode, catalog_revision_id, item_id, source, evidence_key, unit_price_rub, "
            "missing_reason, buy_limit, evidence_json) "
            "VALUES ('eco-pve', 'pve', 'cat-1', 'item-1', 'flea', '', 100, NULL, NULL, '{}')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO economy_quotes "
                "(generation_id, mode, catalog_revision_id, item_id, source, evidence_key, unit_price_rub, "
                "missing_reason, buy_limit, evidence_json) "
                "VALUES ('eco-pve', 'pvp', 'cat-1', 'item-1', 'flea', 'wrong-mode', 100, NULL, NULL, '{}')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO economy_quotes "
                "(generation_id, mode, catalog_revision_id, item_id, source, evidence_key, unit_price_rub, "
                "missing_reason, buy_limit, evidence_json) "
                "VALUES ('eco-pve', 'pve', 'cat-1', 'missing-item', 'flea', 'orphan', 100, NULL, NULL, '{}')"
            )
        for price, reason, buy_limit in (
            (-1, None, None),
            (100, "also-missing", None),
            (None, None, None),
            (100, None, 0),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO economy_quotes "
                    "(generation_id, mode, catalog_revision_id, item_id, source, evidence_key, "
                    "unit_price_rub, missing_reason, buy_limit, evidence_json) "
                    "VALUES ('eco-pve', 'pve', 'cat-1', 'item-1', 'trader_cash', ?, ?, ?, ?, '{}')",
                    (f"bad-{price}-{reason}-{buy_limit}", price, reason, buy_limit),
                )

        connection.execute(
            "INSERT INTO economy_quotes "
            "(generation_id, mode, catalog_revision_id, item_id, source, evidence_key, unit_price_rub, "
            "missing_reason, buy_limit, evidence_json) "
            "VALUES ('eco-pve', 'pve', 'cat-1', 'item-1', 'barter', 'missing', NULL, "
            "'input_quote_missing', NULL, '{}')"
        )
        connection.commit()


def test_schema_v3_enforces_profile_mode_active_and_child_foreign_keys(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO profile_profiles(profile_id, display_name, created_at) "
            "VALUES ('profile-1', 'Fixture', '2026-01-01T00:00:00+00:00')"
        )
        for mode, revision in (("pve", "profile-pve"), ("pvp", "profile-pvp"), ("pvps", "profile-pvps")):
            connection.execute(
                "INSERT INTO profile_revisions "
                "(revision_id, profile_id, mode, content_sha256, player_level, flea_access, created_at, active) "
                "VALUES (?, 'profile-1', ?, ?, 1, 0, '2026-01-01T00:00:00+00:00', 1)",
                (revision, mode, f"hash-{mode}"),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO profile_revisions("
                "revision_id, profile_id, mode, content_sha256, player_level, flea_access, created_at, active"
                ") VALUES "
                "('profile-pve-2', 'profile-1', 'pve', 'hash-pve-2', 1, 0, "
                "'2026-01-01T00:00:01+00:00', 1)"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO profile_revisions("
                "revision_id, profile_id, mode, content_sha256, player_level, flea_access, created_at, active"
                ") VALUES "
                "('profile-arena', 'profile-1', 'arena', 'hash-arena', 1, 0, "
                "'2026-01-01T00:00:01+00:00', 0)"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO profile_revisions("
                "revision_id, profile_id, mode, content_sha256, player_level, flea_access, created_at, active"
                ") VALUES "
                "('profile-level-zero', 'profile-1', 'pve', 'hash-zero', 0, 0, "
                "'2026-01-01T00:00:01+00:00', 0)"
            )

        connection.execute(
            "INSERT INTO profile_trader_levels "
            "(revision_id, profile_id, mode, trader_id, trader_level) "
            "VALUES ('profile-pve', 'profile-1', 'pve', 'trader-1', 3)"
        )
        connection.execute(
            "INSERT INTO profile_task_states "
            "(revision_id, profile_id, mode, task_id, state) "
            "VALUES ('profile-pve', 'profile-1', 'pve', 'task-1', 'completed')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO profile_trader_levels "
                "(revision_id, profile_id, mode, trader_id, trader_level) "
                "VALUES ('profile-pve', 'profile-1', 'pvp', 'trader-2', 1)"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO profile_trader_levels "
                "(revision_id, profile_id, mode, trader_id, trader_level) "
                "VALUES ('profile-pve', 'profile-1', 'pve', 'trader-2', 0)"
            )
        connection.commit()


def test_each_version_commits_separately_and_failed_v2_does_not_advance_head(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "db.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE pre_migration_evidence(value TEXT NOT NULL)")
        connection.execute("INSERT INTO pre_migration_evidence VALUES ('kept')")
    failing_v2 = "CREATE TABLE migration_should_rollback(value TEXT); SELECT * FROM no_such_table;"
    monkeypatch.setattr(database_module, "MIGRATIONS", {1: MIGRATION_001, 2: failing_v2})

    with pytest.raises(sqlite3.OperationalError):
        DatabaseManager(database).initialize()

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)
        assert connection.execute("SELECT version FROM platform_schema_migrations ORDER BY version").fetchall() == [
            (1,)
        ]
        assert connection.execute("SELECT value FROM pre_migration_evidence").fetchone() == ("kept",)
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_schema WHERE type='table' AND name='migration_should_rollback'"
        ).fetchone() == (0,)


def test_migration_backups_keep_only_three_complete_pairs(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    _create_v1_database(database)
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    for index in range(4):
        backup = backup_dir / f"pre-migration-db-v0-2025010{index + 1}T000000Z-deadbeef.sqlite3"
        backup.write_bytes(b"obsolete")
        Path(str(backup) + ".manifest.json").write_text("{}", encoding="utf-8")
        os.utime(backup, (index + 1, index + 1))

    DatabaseManager(database).initialize()

    backups = sorted(backup_dir.glob("pre-migration-db-v*-*.sqlite3"))
    assert len(backups) == 3
    assert all(Path(str(backup) + ".manifest.json").is_file() for backup in backups)
    assert any("-v1-" in backup.name for backup in backups)


def test_newer_schema_fails_without_backup_or_mutation(tmp_path: Path) -> None:
    database = tmp_path / "future.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE future_evidence(value TEXT NOT NULL)")
        connection.execute("INSERT INTO future_evidence VALUES ('unchanged')")
        connection.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    before = sha256_file(database)

    with pytest.raises(AppError) as error:
        DatabaseManager(database).initialize()

    assert error.value.code == "database_too_new"
    assert sha256_file(database) == before
    assert not (tmp_path / "backups").exists()


def test_restore_accepts_v1_backup_and_migrates_candidate_to_v3(tmp_path: Path) -> None:
    backup = tmp_path / "v1.sqlite3"
    _create_v1_database(backup)
    with sqlite3.connect(backup) as connection:
        connection.execute(
            "INSERT INTO platform_settings(key, value_json, revision, updated_at) "
            "VALUES ('v1-evidence', '\"restored\"', 1, '2026-01-01T00:00:00+00:00')"
        )
    _write_manifest(backup, 1)
    manager = DatabaseManager(tmp_path / "current.sqlite3")

    restored = manager.restore(backup, apply=True)

    assert restored["backupSchemaVersion"] == 1
    assert restored["schemaVersion"] == SCHEMA_VERSION
    with manager.read_session() as connection:
        assert int(connection.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        row = connection.execute("SELECT value_json FROM platform_settings WHERE key='v1-evidence'").fetchone()
        assert row is not None
        assert str(row[0]) == '"restored"'
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
