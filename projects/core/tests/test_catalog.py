from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tarkov_optimizer_cli.catalog import CatalogQuery
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import AppError


def _database(tmp_path: Path) -> DatabaseManager:
    manager = DatabaseManager(tmp_path / "catalog.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id, migration_legacy_hash, source_label, created_at, active) "
            "VALUES ('old', 'old-hash', 'fixture', '2026-01-01T00:00:00Z', 0), "
            "('active', 'active-hash', 'fixture', '2026-01-02T00:00:00Z', 1)"
        )
        for item_id in ("alpha", "beta", "gamma"):
            connection.execute(
                "INSERT INTO catalog_items(revision_id, item_id, content_sha256, source_path, raw_json) "
                "VALUES ('active', ?, ?, ?, ?)",
                (item_id, item_id, f"{item_id}.json", json.dumps({"id": item_id})),
            )
        connection.execute(
            "INSERT INTO catalog_items(revision_id, item_id, content_sha256, source_path, raw_json) "
            "VALUES ('old', 'stale', 'stale', 'stale.json', '{}')"
        )
        connection.executemany(
            "INSERT INTO catalog_texts(revision_id, item_id, locale, name, short_name, description) "
            "VALUES ('active', ?, ?, ?, ?, ?)",
            [
                ("alpha", "en", "Alpha Rifle", "AR", "English alpha"),
                ("alpha", "zh-CN", "阿尔法步枪", "阿枪", "中文 alpha"),
                ("beta", "en", "Beta Rifle", "BR", None),
                ("gamma", "und", "Gamma Tool", "GT", None),
            ],
        )
        connection.executemany(
            "INSERT INTO catalog_aliases(revision_id, item_id, locale, alias, normalized_alias) "
            "VALUES ('active', ?, ?, ?, ?)",
            [
                ("alpha", "en", "Shared Alias", "shared alias"),
                ("beta", "en", "Shared Alias", "shared alias"),
                ("gamma", "und", "ＧＡＭＭＡ   TOOL", "gamma tool"),
            ],
        )
        connection.commit()
    return manager


def test_searches_active_revision_by_id_name_short_name_and_alias(tmp_path: Path) -> None:
    query = CatalogQuery(_database(tmp_path))

    assert [row["itemId"] for row in query.search("alpha")["results"]] == ["alpha"]
    assert [row["itemId"] for row in query.search("Beta Rifle")["results"]] == ["beta"]
    assert [row["itemId"] for row in query.search("GT")["results"]] == ["gamma"]
    assert query.search("stale")["results"] == []


def test_ambiguous_alias_preserves_all_results_in_stable_id_order(tmp_path: Path) -> None:
    result = CatalogQuery(_database(tmp_path)).search("shared alias")

    assert [row["itemId"] for row in result["results"]] == ["alpha", "beta"]


def test_locale_changes_presentation_not_identity_or_order(tmp_path: Path) -> None:
    query = CatalogQuery(_database(tmp_path))
    english = query.search("alpha", locale="en")
    chinese = query.search("alpha", locale="zh-CN")

    assert [row["itemId"] for row in english["results"]] == [row["itemId"] for row in chinese["results"]]
    assert english["results"][0]["name"] == "Alpha Rifle"
    assert chinese["results"][0]["name"] == "阿尔法步枪"


def test_search_normalization_and_locale_fallback(tmp_path: Path) -> None:
    result = CatalogQuery(_database(tmp_path)).search("  gamma tool ", locale="zh-CN")

    assert result["results"] == [
        {
            "itemId": "gamma",
            "locale": "und",
            "name": "Gamma Tool",
            "shortName": "GT",
            "description": None,
        }
    ]


@pytest.mark.parametrize("limit", [0, 101, True, 1.5, "2"])
def test_limit_validation(tmp_path: Path, limit: object) -> None:
    with pytest.raises(AppError) as error:
        CatalogQuery(_database(tmp_path)).search("rifle", limit=limit)  # type: ignore[arg-type]
    assert error.value.code == "catalog_limit_invalid"


def test_limit_is_applied_after_stable_ranking(tmp_path: Path) -> None:
    result = CatalogQuery(_database(tmp_path)).search("rifle", limit=1)
    assert [row["itemId"] for row in result["results"]] == ["alpha"]


def test_invalid_query_and_locale_are_rejected(tmp_path: Path) -> None:
    query = CatalogQuery(_database(tmp_path))
    with pytest.raises(AppError) as empty_query:
        query.search("  ")
    with pytest.raises(AppError) as empty_locale:
        query.search("alpha", locale="")
    assert empty_query.value.code == "catalog_query_invalid"
    assert empty_locale.value.code == "catalog_locale_invalid"


def test_missing_active_revision_is_data_unavailable(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "empty.sqlite3")
    manager.initialize()
    with pytest.raises(AppError) as error:
        CatalogQuery(manager).search("anything")
    assert error.value.code == "catalog_unavailable"


def test_capability_reports_explicit_read_only_fallback(tmp_path: Path) -> None:
    manager = _database(tmp_path)
    before = hashlib.sha256(manager.path.read_bytes()).hexdigest()

    capability = CatalogQuery(manager).capabilities()
    result = CatalogQuery(manager).search("shared")

    assert capability["searchBackend"] == "normalized_scan"
    assert capability["searchFallback"] is True
    assert capability["ftsIndexAvailable"] is False
    assert isinstance(capability["fts5Available"], bool)
    assert result["searchBackend"] == "normalized_scan"
    assert hashlib.sha256(manager.path.read_bytes()).hexdigest() == before
