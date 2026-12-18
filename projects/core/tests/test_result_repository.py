from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION
from tarkov_optimizer_cli.result_repository import PlatformResultDraft, ResultRepository


def _manager(path: Path) -> DatabaseManager:
    manager = DatabaseManager(path)
    manager.initialize()
    return manager


def _draft(result_id: str = "a" * 64) -> PlatformResultDraft:
    return PlatformResultDraft(result_id, "fixture", SCHEMA_VERSION, None, {"kind": "fixture"}, "2026-01-01")


def test_publish_get_and_list_use_one_frozen_platform_index(tmp_path: Path) -> None:
    manager = _manager(tmp_path / "db.sqlite3")
    repository = ResultRepository(manager)
    with manager.write_session() as connection:
        connection.execute("BEGIN IMMEDIATE")
        repository.publish(connection, _draft())
        repository.publish(connection, replace(_draft("b" * 64), created_at="2026-01-02"))
        connection.commit()

    stored = repository.get("a" * 64)

    assert stored is not None
    assert dict(stored.payload) == {"kind": "fixture"}
    assert [row.result_id for row in repository.list()] == ["b" * 64, "a" * 64]
    assert [row.module for row in repository.list(module="fixture", limit=1)] == ["fixture"]
    with pytest.raises(TypeError):
        stored.payload["kind"] = "changed"  # type: ignore[index]


def test_publish_participates_in_caller_rollback(tmp_path: Path) -> None:
    manager = _manager(tmp_path / "db.sqlite3")
    repository = ResultRepository(manager)
    with pytest.raises(RuntimeError), manager.write_session() as connection:
        connection.execute("BEGIN IMMEDIATE")
        repository.publish(connection, _draft())
        connection.rollback()
        raise RuntimeError("injected")

    assert repository.get("a" * 64) is None


@pytest.mark.parametrize(
    ("draft", "code"),
    [
        (replace(_draft(), result_id="bad"), "platform_result_hash_invalid"),
        (replace(_draft(), parent_result_id="a" * 64), "platform_result_parent_invalid"),
        (replace(_draft(), schema_version=0), "platform_result_schema_invalid"),
        (replace(_draft(), module=" "), "platform_result_text_invalid"),
        (replace(_draft(), payload={"bad": object()}), "platform_result_payload_invalid"),
    ],
)
def test_invalid_platform_index_is_rejected_before_sql(tmp_path: Path, draft: PlatformResultDraft, code: str) -> None:
    manager = _manager(tmp_path / f"{code}.sqlite3")
    with manager.write_session() as connection, pytest.raises(AppError) as error:
        ResultRepository.publish(connection, draft)
    assert error.value.code == code


def test_reader_rejects_corrupt_payload_and_limit(tmp_path: Path) -> None:
    manager = _manager(tmp_path / "db.sqlite3")
    repository = ResultRepository(manager)
    with manager.write_session() as connection:
        connection.execute("DROP TRIGGER platform_results_immutable_update")
        repository.publish(connection, _draft())
        connection.execute("UPDATE platform_results SET payload_json='[]'")
        connection.commit()

    with pytest.raises(AppError) as corrupt:
        repository.get("a" * 64)
    assert corrupt.value.code == "platform_result_corrupt"
    with pytest.raises(AppError) as invalid_limit:
        repository.list(limit=0)
    assert invalid_limit.value.code == "result_limit_invalid"


def test_duplicate_publish_is_not_silently_overwritten(tmp_path: Path) -> None:
    manager = _manager(tmp_path / "db.sqlite3")
    with manager.write_session() as connection:
        ResultRepository.publish(connection, _draft())
        with pytest.raises(sqlite3.IntegrityError):
            ResultRepository.publish(connection, _draft())
