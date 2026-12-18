from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

import tarkov_optimizer_cli.cli as cli
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.loadout_repository import LoadoutResultRepository
from tarkov_optimizer_cli.market_contracts import MarketAnalysis
from tarkov_optimizer_cli.market_results import MarketResultRepository
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION
from tarkov_optimizer_cli.result_repository import ResultRepository
from tarkov_optimizer_cli.result_service import ResultQueryService


def _run(arguments: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    code = cli.run(arguments, stdout=stdout, stderr=stderr)
    return code, stdout.getvalue(), stderr.getvalue()


def _seed_shared_facts(manager: DatabaseManager) -> None:
    with manager.write_session() as connection, connection:
        connection.execute(
            "INSERT INTO catalog_revisions("
            "revision_id,migration_legacy_hash,source_manifest_hash,content_sha256,numeric_content_sha256,"
            "m2_eligible,source_label,created_at,active"
            ") VALUES ('cat-m7','legacy',NULL,'content','numeric',1,'m7-test','2026-10-05T00:00:00+00:00',1)"
        )
        connection.execute(
            "INSERT INTO economy_generations("
            "generation_id,catalog_revision_id,mode,content_sha256,source_fetched_at,source_label,published_at,active"
            ") VALUES ('eco-m7','cat-m7','pve','economy','2026-10-05T00:00:00+00:00',"
            "'m7-test','2026-10-05T00:00:00+00:00',1)"
        )


def test_fresh_install_registers_active_schema_only(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "fresh.sqlite3")

    first = manager.initialize()
    second = manager.initialize()

    assert first["schemaBefore"] == 0
    assert first["schemaVersion"] == SCHEMA_VERSION == 17
    assert first["changed"] is True
    assert second["schemaBefore"] == second["schemaVersion"] == SCHEMA_VERSION
    assert second["changed"] is False
    with manager.read_session() as connection:
        assert [
            tuple(row) for row in connection.execute("SELECT version FROM platform_schema_migrations ORDER BY version")
        ] == [(version,) for version in range(1, SCHEMA_VERSION + 1)]
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        assert {"market_analyses", "market_analysis_contexts", "loadout_results"} <= tables
        assert not any(name.startswith(("ritual_", "scanner_")) for name in tables)
        assert [tuple(row) for row in connection.execute("PRAGMA integrity_check").fetchall()] == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize(
    ("arguments", "command"),
    [
        (["market", "radar", "--mode", "pve"], "market"),
        (["market", "price-gap", "--mode", "pve"], "market"),
    ],
)
def test_all_market_routes_are_registered_at_the_root(arguments: list[str], command: str) -> None:
    parsed = cli.build_parser().parse_args(arguments)
    assert parsed.command == command


def test_unrelated_commands_are_lazy_and_root_error_contracts_are_stable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "commands.sqlite3"
    DatabaseManager(database).initialize()

    def unexpected(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("unrelated module runtime was constructed")

    monkeypatch.setattr(cli, "create_loadout_runtime", unexpected)
    code, stdout, stderr = _run(["--format", "json", "--db", str(database), "about"])
    assert code == 0
    assert json.loads(stdout)["networkOnStartup"] is False
    assert stderr == ""
    monkeypatch.undo()

    market_code, market_stdout, market_stderr = _run(
        ["--format", "json", "--db", str(database), "market", "radar", "--mode", "pve"]
    )
    assert market_code == 3
    assert market_stdout == ""
    assert json.loads(market_stderr)["error"]["code"] == "economy_generation_missing"


def test_market_results_route_show_list_and_export_without_recomputation(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "results.sqlite3")
    manager.initialize()
    _seed_shared_facts(manager)
    context = ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "cat-m7",
        "eco-m7",
        None,
        "market-intelligence-v2",
        (("priceMode", "avg24h"),),
    )
    analysis = MarketAnalysis(
        "market_radar",
        "complete",
        {"mode": "pve"},
        (context,),
        {"mode": "pve", "rows": [], "rowCount": 0},
    )
    market_repository = MarketResultRepository(manager)
    market_repository.save(analysis, idempotency_key="m7-market", created_at="2026-10-05T01:00:00+00:00")

    service = ResultQueryService(
        ResultRepository(manager),
        LoadoutResultRepository(manager),
        markets=market_repository,
    )
    summaries = service.list()
    assert {(row.result_id, row.module) for row in summaries} == {
        (analysis.identity, "market"),
    }
    assert service.show(analysis.identity).result["analysisId"] == analysis.identity

    common = ["--format", "json", "--db", str(manager.path)]
    list_code, list_stdout, list_stderr = _run([*common, "result", "list", "--module", "market"])
    assert list_code == 0
    assert list_stderr == ""
    assert json.loads(list_stdout)["results"][0]["resultId"] == analysis.identity
    show_code, show_stdout, show_stderr = _run([*common, "result", "show", analysis.identity])
    assert show_code == 0
    assert show_stderr == ""
    assert json.loads(show_stdout)["result"]["analysisId"] == analysis.identity
    target = tmp_path / "market-result.json"
    export_code, export_stdout, export_stderr = _run(
        [*common, "result", "export", analysis.identity, "--export-format", "json", "--output", str(target)]
    )
    assert export_code == 0
    assert export_stderr == ""
    assert json.loads(export_stdout)["export"]["byteCount"] == target.stat().st_size
    assert json.loads(target.read_text(encoding="utf-8"))["result"]["analysisId"] == analysis.identity


def test_future_desktop_and_network_capabilities_remain_absent() -> None:
    parser_help = cli.build_parser().format_help().lower()
    assert "http" not in parser_help
    assert "overlay" not in parser_help
    assert "capture" not in parser_help
    assert "hotkey" not in parser_help
