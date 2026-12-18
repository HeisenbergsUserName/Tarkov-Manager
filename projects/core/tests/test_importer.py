from __future__ import annotations

import ast
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import write_json

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.importer import LegacyImporter
from tarkov_optimizer_cli.settings import SettingsWriteRepository


def _rows(database: Path, table: str) -> int:
    with sqlite3.connect(database) as connection:
        row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def test_dry_run_is_read_only_and_apply_is_idempotent(
    tmp_path: Path,
    legacy_source_factory: Callable[[], Path],
) -> None:
    source = legacy_source_factory()
    database = tmp_path / "db.sqlite3"
    manager = DatabaseManager(database)
    importer = LegacyImporter(manager)

    dry_run = importer.run(source, apply=False)
    assert dry_run["status"] == "dry_run"
    assert dry_run["itemCount"] == 2
    assert dry_run["disabledItemCount"] == 1
    assert dry_run["deferredToM2FileCount"] == 2
    assert dry_run["ignoredOutputFileCount"] == 1
    assert dry_run["m2Eligible"] is False
    assert dry_run["numericContentSha256"] is None
    assert not database.exists()

    manager.initialize()
    applied = importer.run(source, apply=True)
    repeated = importer.run(source, apply=True)

    assert applied["status"] == "applied"
    assert applied["addedItemRows"] == 2
    assert repeated["status"] == "unchanged"
    assert repeated["addedItemRows"] == 0
    assert _rows(database, "catalog_items") == 2
    assert _rows(database, "catalog_revisions") == 1
    assert _rows(database, "platform_import_runs") == 1
    assert _rows(database, "catalog_texts") == 4
    assert _rows(database, "catalog_relationships") == 7
    with sqlite3.connect(database) as connection:
        revision = connection.execute(
            "SELECT source_manifest_hash, content_sha256, numeric_content_sha256, m2_eligible FROM catalog_revisions"
        ).fetchone()
    assert revision is not None
    assert revision[0] == applied["manifestHash"]
    assert revision[1] == applied["contentSha256"]
    assert revision[2:] == (None, 0)


def test_complete_legacy_dimensions_are_explicitly_m2_eligible(tmp_path: Path) -> None:
    item = _minimal_item()
    item["stackMaxSize"] = 5
    source = _minimal_source(tmp_path, item)
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()

    result = LegacyImporter(manager).run(source, apply=True)

    assert result["m2Eligible"] is True
    assert isinstance(result["numericContentSha256"], str)
    with sqlite3.connect(manager.path) as connection:
        row = connection.execute(
            "SELECT source_manifest_hash, content_sha256, numeric_content_sha256, m2_eligible FROM catalog_revisions"
        ).fetchone()
        dimensions = connection.execute("SELECT width, height, stack_max_size FROM catalog_items").fetchone()
    assert row == (
        result["manifestHash"],
        result["contentSha256"],
        result["numericContentSha256"],
        1,
    )
    assert dimensions == (1, 1, 5)


def test_conflicting_duplicate_blocks_without_database_writes(
    tmp_path: Path,
    legacy_source_factory: Callable[[], Path],
) -> None:
    source = legacy_source_factory()
    conflict = json.loads((source / "items/category-root/fixture-a.json").read_text(encoding="utf-8"))
    conflict["basePrice"] = 101
    write_json(source / "items/conflict/fixture-a.json", conflict)
    database = tmp_path / "db.sqlite3"
    manager = DatabaseManager(database)
    manager.initialize()

    with pytest.raises(AppError) as error:
        LegacyImporter(manager).run(source, apply=True)

    assert error.value.code == "duplicate_item_conflict"
    assert _rows(database, "catalog_items") == 0
    assert _rows(database, "platform_import_runs") == 0


@pytest.mark.parametrize(
    ("mutation", "error_code"),
    [
        (lambda value: value.update(basePrice=1.5), "item_integer_invalid"),
        (lambda value: value["properties"].update(allowedAmmo=["missing"]), "catalog_orphan_reference"),
    ],
)
def test_invalid_item_or_orphan_is_rejected(
    tmp_path: Path,
    legacy_source_factory: Callable[[], Path],
    mutation: Callable[[dict[str, object]], object],
    error_code: str,
) -> None:
    source = legacy_source_factory()
    item_file = source / "items/category-root/fixture-b.json"
    item = json.loads(item_file.read_text(encoding="utf-8"))
    mutation(item)
    write_json(item_file, item)

    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).run(source, apply=False)
    assert error.value.code == error_code


def test_unknown_disabled_item_and_bad_filename_are_rejected(
    tmp_path: Path,
    legacy_source_factory: Callable[[], Path],
) -> None:
    source = legacy_source_factory()
    write_json(source / "config/disabled_items.json", {"disabled_item_ids": ["missing"]})
    with pytest.raises(AppError) as disabled_error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)
    assert disabled_error.value.code == "disabled_item_orphan"

    write_json(source / "config/disabled_items.json", {"disabled_item_ids": ["fixture-b"]})
    item = json.loads((source / "items/category-root/fixture-b.json").read_text(encoding="utf-8"))
    write_json(source / "items/category-root/wrong-name.json", item)
    with pytest.raises(AppError) as filename_error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)
    assert filename_error.value.code == "item_filename_mismatch"


def test_missing_source_and_missing_items_are_rejected(tmp_path: Path) -> None:
    importer = LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3"))
    with pytest.raises(AppError) as missing:
        importer.inspect(tmp_path / "absent")
    assert missing.value.code == "legacy_source_missing"
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(AppError) as no_items:
        importer.inspect(empty)
    assert no_items.value.code == "legacy_items_missing"


def test_symbolic_link_escape_is_rejected(
    tmp_path: Path,
    legacy_source_factory: Callable[[], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = legacy_source_factory()
    link = source / "items" / "escape"
    link.mkdir()
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == link or original(path))
    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)
    assert error.value.code == "legacy_path_escape"


def _minimal_item(item_id: str = "minimal") -> dict[str, object]:
    return {
        "id": item_id,
        "name": "Minimal",
        "shortName": "M",
        "width": 1,
        "height": 1,
        "basePrice": 1,
        "categories": [{"id": "root", "name": "Root"}],
        "containsItems": [],
        "conflictingItems": [],
        "properties": {"allowedAmmo": [], "slots": []},
    }


def _minimal_source(tmp_path: Path, payload: object) -> Path:
    root = tmp_path / "source"
    write_json(root / "items" / "items.json", payload)
    return root


@pytest.mark.parametrize(
    ("payload", "error_code"),
    [
        ([], "item_shape_invalid"),
        (["not-an-object"], "item_shape_invalid"),
        ({"name": "missing id"}, "item_id_invalid"),
        ({"id": "", "name": "empty id"}, "item_id_invalid"),
    ],
)
def test_item_shape_and_identity_validation(tmp_path: Path, payload: object, error_code: str) -> None:
    source = _minimal_source(tmp_path, payload)
    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)
    assert error.value.code == error_code


def test_invalid_json_and_file_source_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "source"
    item_file = source / "items" / "items.json"
    item_file.parent.mkdir(parents=True)
    item_file.write_text("{", encoding="utf-8")
    importer = LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3"))
    with pytest.raises(AppError) as invalid_json:
        importer.inspect(source)
    assert invalid_json.value.code == "legacy_json_invalid"
    with pytest.raises(AppError) as file_source:
        importer.inspect(item_file)
    assert file_source.value.code == "legacy_source_not_directory"


@pytest.mark.parametrize(
    "disabled_payload",
    [
        [],
        {"wrong": []},
        {"disabled_item_ids": "minimal"},
        {"disabled_item_ids": [""]},
        {"disabled_item_ids": ["minimal", "minimal"]},
    ],
)
def test_disabled_file_shape_validation(tmp_path: Path, disabled_payload: object) -> None:
    source = _minimal_source(tmp_path, _minimal_item())
    write_json(source / "config" / "disabled_items.json", disabled_payload)
    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)
    assert error.value.code in {"disabled_items_invalid", "disabled_items_duplicate"}


@pytest.mark.parametrize(
    "category_value",
    ["not-a-list", ["not-an-object"], [{"id": ""}]],
)
def test_category_shape_validation(tmp_path: Path, category_value: object) -> None:
    item = _minimal_item()
    item["categories"] = category_value
    source = _minimal_source(tmp_path, item)
    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)
    assert error.value.code == "category_shape_invalid"


def test_category_identity_conflict_is_rejected(tmp_path: Path) -> None:
    first = _minimal_item("first")
    second = _minimal_item("second")
    second["categories"] = [{"id": "root", "name": "Different"}]
    source = _minimal_source(tmp_path, [first, second])
    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)
    assert error.value.code == "category_identity_conflict"


def test_array_payload_without_optional_files_applies(tmp_path: Path) -> None:
    first = _minimal_item("first")
    second = _minimal_item("second")
    second["properties"] = None
    second["categories"] = None
    source = _minimal_source(tmp_path, [first, second])
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()

    result = LegacyImporter(manager).run(source, apply=True)

    assert result["itemCount"] == 2
    assert result["disabledItemCount"] == 0
    assert result["deferredToM2FileCount"] == 0
    assert result["ignoredOutputFileCount"] == 0


def test_legacy_item_can_use_only_localized_name_and_non_list_slots_are_ignored(tmp_path: Path) -> None:
    item = _minimal_item()
    item.pop("name")
    item.pop("shortName")
    item["localizations"] = {"en": {"name": "Localized", "shortName": "Loc"}}
    item["properties"] = {"allowedAmmo": [], "slots": "not-an-array"}
    source = _minimal_source(tmp_path, item)
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()

    LegacyImporter(manager).run(source, apply=True)

    with sqlite3.connect(manager.path) as connection:
        texts = connection.execute("SELECT locale, name, short_name FROM catalog_texts").fetchall()
        aliases = connection.execute("SELECT alias, normalized_alias FROM catalog_aliases ORDER BY alias").fetchall()
        slot_count = connection.execute("SELECT COUNT(*) FROM catalog_slots").fetchone()
    assert texts == [("en", "Localized", "Loc")]
    assert aliases == [("Loc", "loc"), ("Localized", "localized")]
    assert slot_count == (0,)


def test_invalid_localization_rolls_back_apply(tmp_path: Path) -> None:
    item = _minimal_item()
    item["localizations"] = {"en": {"name": ""}, 3: {"name": "ignored"}, "skip": "not-object"}
    source = _minimal_source(tmp_path, item)
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()

    with pytest.raises(AppError) as error:
        LegacyImporter(manager).run(source, apply=True)

    assert error.value.code == "localization_name_invalid"
    assert _rows(manager.path, "catalog_items") == 0
    assert _rows(manager.path, "catalog_revisions") == 0
    assert _rows(manager.path, "platform_import_runs") == 0
    assert _rows(manager.path, "platform_settings") == 0


def test_failed_reimport_preserves_previously_active_revision(tmp_path: Path) -> None:
    source = _minimal_source(tmp_path, _minimal_item())
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()
    first = LegacyImporter(manager).run(source, apply=True)
    invalid = _minimal_item()
    invalid["localizations"] = {"en": {"name": ""}}
    write_json(source / "items" / "items.json", invalid)

    with pytest.raises(AppError) as error:
        LegacyImporter(manager).run(source, apply=True)

    assert error.value.code == "localization_name_invalid"
    with sqlite3.connect(manager.path) as connection:
        revisions = connection.execute(
            "SELECT revision_id, active FROM catalog_revisions ORDER BY revision_id"
        ).fetchall()
        setting_revision = connection.execute(
            "SELECT revision FROM platform_settings WHERE key = 'disabled_item_ids'"
        ).fetchone()
    assert revisions == [(first["revisionId"], 1)]
    assert setting_revision == (1,)
    assert _rows(manager.path, "platform_import_runs") == 1


def test_settings_failure_rolls_back_catalog_and_import_audit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _minimal_source(tmp_path, _minimal_item())
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()

    def fail_settings(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("injected-settings-failure")

    monkeypatch.setattr(SettingsWriteRepository, "replace_disabled_item_ids", fail_settings)

    with pytest.raises(RuntimeError, match="injected-settings-failure"):
        LegacyImporter(manager).run(source, apply=True)

    assert _rows(manager.path, "catalog_items") == 0
    assert _rows(manager.path, "catalog_revisions") == 0
    assert _rows(manager.path, "platform_settings") == 0
    assert _rows(manager.path, "platform_import_runs") == 0


def test_malformed_optional_relationship_shapes_do_not_create_false_edges(tmp_path: Path) -> None:
    item = _minimal_item()
    item["containsItems"] = "not-a-list"
    item["properties"] = {
        "allowedAmmo": [None, {}, ""],
        "slots": [None, {}, {"id": ""}, {"id": "slot", "filters": None}],
    }
    source = _minimal_source(tmp_path, item)
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()

    LegacyImporter(manager).run(source, apply=True)

    assert _rows(manager.path, "catalog_relationships") == 0
    assert _rows(manager.path, "catalog_slots") == 1


def test_legacy_contains_items_identity_is_validated_and_projected(tmp_path: Path) -> None:
    child = _minimal_item("child")
    parent = _minimal_item("parent")
    parent["containsItems"] = [{"item": "child", "count": 2, "attributes": {}}]
    source = _minimal_source(tmp_path, [parent, child])
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    manager.initialize()

    LegacyImporter(manager).run(source, apply=True)

    with sqlite3.connect(manager.path) as connection:
        relationship = connection.execute(
            "SELECT source_item_id, relation_type, target_id FROM catalog_relationships"
        ).fetchone()
    assert relationship == ("parent", "contains", "child")


@pytest.mark.parametrize("invalid_count", [1.5, True, "2"])
def test_contains_items_count_must_be_an_integer(tmp_path: Path, invalid_count: object) -> None:
    item = _minimal_item()
    item["containsItems"] = [{"item": "minimal", "count": invalid_count}]
    source = _minimal_source(tmp_path, item)

    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)

    assert error.value.code == "item_integer_invalid"
    assert error.value.details["field"] == "containsItems[0].count"


def test_legacy_contains_items_orphan_is_rejected(tmp_path: Path) -> None:
    item = _minimal_item()
    item["containsItems"] = [{"item": "missing", "count": 1}]
    source = _minimal_source(tmp_path, item)

    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)

    assert error.value.code == "catalog_orphan_reference"
    assert error.value.details["examples"] == [
        {
            "sourceItemId": "minimal",
            "relationType": "contains",
            "targetKind": "item",
            "targetId": "missing",
            "slotId": "",
        }
    ]


def test_orphan_diagnostics_are_bounded(tmp_path: Path) -> None:
    item = _minimal_item()
    item["properties"] = {"allowedAmmo": [f"missing-{index}" for index in range(25)], "slots": []}
    source = _minimal_source(tmp_path, item)

    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)

    assert error.value.code == "catalog_orphan_reference"
    assert len(error.value.details["examples"]) == 20
    assert error.value.details["totalCount"] == 25
    assert error.value.details["countsByRelationType"] == {"allows_ammo": 25}


def test_orphan_diagnostics_count_every_relation_after_example_limit(tmp_path: Path) -> None:
    item = _minimal_item()
    item["containsItems"] = [{"item": "missing-contained", "count": 1}]
    item["conflictingItems"] = ["missing-conflict"]
    item["properties"] = {
        "allowedAmmo": [f"missing-ammo-{index:02d}" for index in range(21)],
        "slots": [
            {
                "id": "slot",
                "filters": {"allowedItems": ["missing-allowed"], "excludedItems": ["missing-excluded"]},
            }
        ],
    }
    source = _minimal_source(tmp_path, item)

    with pytest.raises(AppError) as error:
        LegacyImporter(DatabaseManager(tmp_path / "db.sqlite3")).inspect(source)

    assert error.value.details["totalCount"] == 25
    assert error.value.details["countsByRelationType"] == {
        "allows_ammo": 21,
        "conflicts": 1,
        "contains": 1,
        "slot_allows": 1,
        "slot_excludes": 1,
    }
    assert len(error.value.details["examples"]) == 20
    assert all("source" not in key.casefold() and "path" not in key.casefold() for key in error.value.details)


def test_importer_does_not_own_catalog_or_settings_sql() -> None:
    source_path = Path(__file__).parents[1] / "src" / "tarkov_optimizer_cli" / "importer.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    forbidden: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in {"execute", "executemany", "executescript"} or not node.args:
            continue
        statement = node.args[0]
        if isinstance(statement, ast.Constant) and isinstance(statement.value, str):
            lowered = statement.value.casefold()
            if "catalog_" in lowered or "platform_settings" in lowered:
                forbidden.append(statement.value)
    assert forbidden == []
