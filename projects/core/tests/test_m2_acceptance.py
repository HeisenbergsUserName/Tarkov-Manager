from __future__ import annotations

import io
import json
import socket
import threading
from pathlib import Path
from typing import Any

import pytest

import tarkov_optimizer_cli.economy_publisher as economy_publisher_module
from tarkov_optimizer_cli import cli
from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError


def _run(arguments: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    code = cli.run(arguments, stdout=stdout, stderr=stderr)
    return code, stdout.getvalue(), stderr.getvalue()


def _catalog_payload(revision_id: str, *, name: str = "Acceptance Item") -> dict[str, Any]:
    return {
        "revisionId": revision_id,
        "sourceLabel": "m2-acceptance",
        "items": [
            {
                "itemId": "acceptance-item",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": name}, "zh-CN": {"name": "验收物品"}},
                "aliases": ["acceptance"],
                "slots": [],
            }
        ],
    }


def _economy_payload(revision_id: str, mode: str, generation_id: str, price: int) -> dict[str, Any]:
    return {
        "generationId": generation_id,
        "catalogRevisionId": revision_id,
        "mode": mode,
        "sourceFetchedAt": "2026-09-28T00:00:00Z",
        "quotes": [{"itemId": "acceptance-item", "source": "flea", "unitPriceRUB": price}],
    }


def _write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _publish_catalog(manager: DatabaseManager, revision_id: str) -> None:
    CatalogRevisionPublisher(manager).publish(stage_catalog(_catalog_payload(revision_id)))


def test_concurrent_writer_conflict_has_stable_retryable_exit_semantics(tmp_path: Path) -> None:
    database = tmp_path / "writer.sqlite3"
    holder = DatabaseManager(database)
    holder.initialize()
    ready = threading.Event()
    release = threading.Event()
    holder_errors: list[BaseException] = []

    def hold_writer() -> None:
        try:
            with holder.write_session():
                ready.set()
                if not release.wait(5):
                    raise TimeoutError("test did not release writer lock")
        except BaseException as error:
            holder_errors.append(error)

    thread = threading.Thread(target=hold_writer, daemon=True)
    thread.start()
    assert ready.wait(2)
    contender = DatabaseManager(database, lock_timeout=0.05)
    try:
        with pytest.raises(AppError) as caught, contender.write_session():
            pytest.fail("contending writer unexpectedly acquired the lock")
    finally:
        release.set()
        thread.join(2)

    assert not thread.is_alive()
    assert holder_errors == []
    assert caught.value.code == "database_busy"
    assert caught.value.exit_code == EXIT_CONFLICT
    assert caught.value.as_dict()["error"]["retryable"] is True


def test_reader_snapshot_keeps_old_catalog_while_new_readers_see_new_active(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "snapshot.sqlite3")
    manager.initialize()
    first = stage_catalog(_catalog_payload("catalog-old", name="Old Name"))
    second = stage_catalog(_catalog_payload("catalog-new", name="New Name"))
    publisher = CatalogRevisionPublisher(manager)
    publisher.publish(first)

    with manager.read_session() as old_reader:
        old_reader.execute("BEGIN")
        before = old_reader.execute("SELECT revision_id FROM catalog_revisions WHERE active = 1").fetchone()
        publisher.publish(second)
        during = old_reader.execute("SELECT revision_id FROM catalog_revisions WHERE active = 1").fetchone()
    with manager.read_session() as new_reader:
        after = new_reader.execute("SELECT revision_id FROM catalog_revisions WHERE active = 1").fetchone()

    assert before is not None and str(before[0]) == "catalog-old"
    assert during is not None and str(during[0]) == "catalog-old"
    assert after is not None and str(after[0]) == "catalog-new"


def test_keyboard_interrupt_during_economy_staging_does_not_move_active(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "cancel.sqlite3"
    manager = DatabaseManager(database)
    manager.initialize()
    _publish_catalog(manager, "catalog-cancel")
    publisher = EconomyGenerationPublisher(manager)
    publisher.publish(_economy_payload("catalog-cancel", "pve", "generation-old", 100))
    replacement = _write_json(
        tmp_path / "replacement.json",
        _economy_payload("catalog-cancel", "pve", "generation-cancelled", 101),
    )
    original_insert = economy_publisher_module._insert_generation

    def interrupt_after_insert(connection: Any, generation: Any) -> None:
        original_insert(connection, generation)
        raise KeyboardInterrupt

    monkeypatch.setattr(economy_publisher_module, "_insert_generation", interrupt_after_insert)
    code, stdout, stderr = _run(
        [
            "--format",
            "json",
            "--db",
            str(database),
            "data",
            "refresh",
            "economy",
            "--mode",
            "pve",
            "--input",
            str(replacement),
        ]
    )

    assert code == EXIT_CONFLICT
    assert stdout == ""
    assert json.loads(stderr)["error"]["code"] == "cancelled"
    with manager.read_session() as connection:
        rows = connection.execute(
            "SELECT generation_id, active FROM economy_generations ORDER BY generation_id"
        ).fetchall()
    assert [(str(row[0]), int(row[1])) for row in rows] == [("generation-old", 1)]


def test_cli_errors_redact_local_paths_and_keep_stable_validation_code(tmp_path: Path) -> None:
    database = tmp_path / "redaction.sqlite3"
    missing = tmp_path / "private" / "account-name" / "secret-input.json"
    code, stdout, stderr = _run(
        [
            "--format",
            "json",
            "--db",
            str(database),
            "data",
            "refresh",
            "catalog",
            "--input",
            str(missing),
        ]
    )
    error = json.loads(stderr)["error"]

    assert code == 2
    assert stdout == ""
    assert error["code"] == "refresh_input_unreadable"
    assert error["retryable"] is False
    assert error["details"] == {"file": "secret-input.json"}
    assert str(tmp_path) not in stderr
    assert "account-name" not in stderr


def test_three_mode_cli_flow_is_isolated_and_has_no_implicit_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "three-mode.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    catalog = _write_json(tmp_path / "catalog.json", _catalog_payload("catalog-modes"))
    assert _run([*common, "db", "init"])[0] == 0
    assert _run([*common, "data", "refresh", "catalog", "--input", str(catalog)])[0] == 0
    expected = {"pve": 100, "pvp": 200, "pvps": 300}
    generation_ids: dict[str, str] = {}
    for mode, price in expected.items():
        generation_id = f"generation-{mode}"
        generation_ids[mode] = generation_id
        source = _write_json(
            tmp_path / f"economy-{mode}.json",
            _economy_payload("catalog-modes", mode, generation_id, price),
        )
        assert _run([*common, "data", "refresh", "economy", "--mode", mode, "--input", str(source)])[0] == 0

    def reject_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("CLI attempted implicit network access")

    monkeypatch.setattr(socket, "socket", reject_network)
    monkeypatch.setattr(socket, "create_connection", reject_network)
    observed: dict[str, int] = {}
    for mode in expected:
        code, stdout, stderr = _run(
            [
                *common,
                "price",
                "route",
                "acceptance-item",
                "--quantity",
                "2",
                "--mode",
                mode,
                "--source-policy",
                "flea",
            ]
        )
        assert (code, stderr) == (0, "")
        result = json.loads(stdout)
        assert result["networkRequested"] is False
        assert result["context"]["mode"] == mode
        assert result["context"]["economyGeneration"] == generation_ids[mode]
        observed[mode] = int(result["best"]["costRUB"])

    status_code, status_stdout, status_stderr = _run([*common, "data", "reload"])
    assert (status_code, status_stderr) == (0, "")
    status = json.loads(status_stdout)
    assert status["networkRequested"] is False
    assert status["activeEconomyGenerations"] == generation_ids
    assert observed == {"pve": 200, "pvp": 400, "pvps": 600}
