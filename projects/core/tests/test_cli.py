from __future__ import annotations

import argparse
import io
import json
import socket
import urllib.error
import urllib.request
from argparse import Namespace
from collections.abc import Callable
from email.message import Message
from pathlib import Path

import pytest

import tarkov_optimizer_cli.cli as cli
from tarkov_optimizer_cli.cli import run
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_evidence import PublishedFeeEvidence
from tarkov_optimizer_cli.economy_sell import TraderSellOffer
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _run(arguments: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    exit_code = run(arguments, stdout=stdout, stderr=stderr)
    return exit_code, stdout.getvalue(), stderr.getvalue()


def test_about_json_has_no_side_effect(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    code, stdout, stderr = _run(["--format", "json", "--db", str(database), "about"])
    payload = json.loads(stdout)
    assert code == 0
    assert stderr == ""
    assert payload["interface"] == "cli-only"
    assert payload["networkOnStartup"] is False
    assert not database.exists()


def test_global_locale_changes_human_labels_without_changing_json_identity(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    english = _run(["--locale", "en", "--db", str(database), "about"])
    chinese = _run(["--locale", "zh-CN", "--db", str(database), "about"])
    assert english[0] == chinese[0] == 0
    assert "application:" in english[1]
    assert "应用:" in chinese[1]

    en_json = _run(["--format", "json", "--locale", "en", "--db", str(database), "about"])
    zh_json = _run(["--format", "json", "--locale", "zh-CN", "--db", str(database), "about"])
    assert json.loads(en_json[1]) == json.loads(zh_json[1])

    english_help = cli.build_parser(locale="en").format_help()
    chinese_help = cli.build_parser(locale="zh-CN").format_help()
    assert not any("\u4e00" <= char <= "\u9fff" for char in english_help)
    assert any("\u4e00" <= char <= "\u9fff" for char in chinese_help)
    root_commands = next(
        action for action in cli.build_parser(locale="en")._actions if isinstance(action, argparse._SubParsersAction)
    )
    assert set(root_commands.choices) == {
        "about",
        "doctor",
        "db",
        "data",
        "profile",
        "price",
        "market",
        "loadout",
        "result",
    }

    missing = _run(["--locale", "en", "--db", str(database), "data", "reload"])
    assert missing[0] == 3
    assert "run `tarkov db init`" in missing[2]


def test_global_mode_supplies_required_command_mode_and_conflicts_fail_closed() -> None:
    parser = cli.build_parser()
    args = parser.parse_args(["--mode", "pve", "profile", "show", "main"])
    cli._normalize_context_options(args)
    assert args.mode == "pve"

    conflict = parser.parse_args(["--mode", "pve", "profile", "show", "main", "--mode", "pvp"])
    with pytest.raises(AppError) as caught:
        cli._normalize_context_options(conflict)
    assert caught.value.code == "mode_argument_conflict"


def test_doctor_missing_database_has_no_side_effect(tmp_path: Path) -> None:
    database = tmp_path / "not-created" / "db.sqlite3"
    code, stdout, stderr = _run(["--format", "json", "--db", str(database), "doctor"])
    payload = json.loads(stdout)
    assert code == 0
    assert stderr == ""
    assert payload["database"]["exists"] is False
    assert payload["networkChecked"] is False
    assert payload["writesPerformed"] is False
    assert not database.parent.exists()


def test_db_and_import_cli_json_flow(
    tmp_path: Path,
    legacy_source_factory: Callable[[], Path],
) -> None:
    database = tmp_path / "db.sqlite3"
    source = legacy_source_factory()
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "init"])[0] == 0
    dry_code, dry_stdout, _ = _run([*common, "data", "import-legacy", str(source)])
    apply_code, apply_stdout, _ = _run([*common, "data", "import-legacy", str(source), "--apply"])
    reload_code, reload_stdout, _ = _run([*common, "data", "reload"])

    assert dry_code == apply_code == reload_code == 0
    assert json.loads(dry_stdout)["status"] == "dry_run"
    assert json.loads(apply_stdout)["status"] == "applied"
    assert json.loads(reload_stdout)["activeItemCount"] == 2


def test_catalog_search_and_global_disable_enable_cli(
    tmp_path: Path,
    legacy_source_factory: Callable[[], Path],
) -> None:
    database = tmp_path / "db.sqlite3"
    source = legacy_source_factory()
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "init"])[0] == 0
    assert _run([*common, "data", "import-legacy", str(source), "--apply"])[0] == 0

    search_code, search_stdout, _ = _run([*common, "data", "search", "Item A", "--locale", "en"])
    disable_code, disable_stdout, _ = _run([*common, "data", "disable", "fixture-a"])
    repeat_code, repeat_stdout, _ = _run([*common, "data", "disable", "fixture-a"])
    enable_code, enable_stdout, _ = _run([*common, "data", "enable", "fixture-a"])

    assert search_code == disable_code == repeat_code == enable_code == 0
    assert json.loads(search_stdout)["results"][0]["itemId"] == "fixture-a"
    assert json.loads(disable_stdout)["changed"] is True
    assert json.loads(repeat_stdout)["changed"] is False
    assert json.loads(enable_stdout)["disabledItemIds"] == ["fixture-b"]


def test_profile_set_show_list_cli(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "init"])[0] == 0
    set_code, set_stdout, set_stderr = _run(
        [
            *common,
            "profile",
            "set",
            "main",
            "--name",
            "Main",
            "--mode",
            "pve",
            "--level",
            "32",
            "--flea-access",
            "--edition",
            "edge-of-darkness",
            "--trader",
            "prapor=3",
            "--incomplete-task",
            "task-a",
        ]
    )
    show_code, show_stdout, _ = _run([*common, "profile", "show", "main", "--mode", "pve"])
    list_code, list_stdout, _ = _run([*common, "profile", "list"])
    assert set_code == show_code == list_code == 0
    assert set_stderr == ""
    assert json.loads(set_stdout)["traderLevels"] == {"prapor": 3}
    assert json.loads(show_stdout)["playerLevel"] == 32
    assert json.loads(show_stdout)["edition"] == "edge-of-darkness"
    assert json.loads(list_stdout)["profiles"][0]["profileId"] == "main"


@pytest.mark.parametrize("trader", ["prapor", "prapor=abc"])
def test_profile_cli_rejects_invalid_trader_argument(tmp_path: Path, trader: str) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "init"])[0] == 0
    code, stdout, stderr = _run(
        [
            *common,
            "profile",
            "set",
            "main",
            "--name",
            "Main",
            "--mode",
            "pve",
            "--level",
            "1",
            "--no-flea-access",
            "--trader",
            trader,
        ]
    )
    assert code == 2
    assert stdout == ""
    assert json.loads(stderr)["error"]["code"] == "trader_level_argument_invalid"


def test_explicit_local_catalog_and_economy_refresh_cli(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    fixture_path = Path(__file__).parents[3] / "docs" / "development" / "golden" / "m2-catalog-economy-minimal.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    catalog_input = tmp_path / "catalog.json"
    economy_input = tmp_path / "economy.json"
    catalog_input.write_text(json.dumps(fixture["catalog"]), encoding="utf-8")
    economy_payload = {
        **fixture["economy"][0],
        "sourceFetchedAt": "2026-09-28T00:00:00Z",
        "fees": [
            {
                "feeId": "fixture-fee",
                "itemId": "fixture-part",
                "count": 1,
                "requireAll": False,
                "basePriceRUB": 100,
                "sellPriceRUB": 200,
                "feeRUB": 11,
                "missingReason": None,
                "formulaVersion": 1,
            }
        ],
        "traderSellOffers": [
            {
                "offerId": "therapist-fixture",
                "itemId": "fixture-part",
                "traderId": "therapist",
                "priceRUB": 150,
                "originalPrice": 150,
                "currency": "RUB",
                "legal": True,
                "missingReason": None,
                "unavailableReason": None,
            },
            {
                "offerId": "ragman-fixture",
                "itemId": "fixture-part",
                "traderId": "ragman",
                "priceRUB": 175,
                "originalPrice": 175,
                "currency": "RUB",
                "legal": True,
                "missingReason": None,
                "unavailableReason": None,
            },
            {
                "offerId": "blocked-fixture",
                "itemId": "fixture-part",
                "traderId": "blocked",
                "priceRUB": 500,
                "originalPrice": 500,
                "currency": "RUB",
                "legal": False,
                "missingReason": None,
                "unavailableReason": "buy_prohibited",
            },
        ],
    }
    economy_payload["quotes"][0].update(lastLowPriceRUB=200, avg24hPriceRUB=100)
    economy_input.write_text(json.dumps(economy_payload), encoding="utf-8")

    assert _run([*common, "db", "init"])[0] == 0
    catalog_code, catalog_stdout, _ = _run([*common, "data", "refresh", "catalog", "--input", str(catalog_input)])
    economy_code, economy_stdout, _ = _run(
        [*common, "data", "refresh", "economy", "--mode", "pve", "--input", str(economy_input)]
    )
    reload_code, reload_stdout, _ = _run([*common, "data", "reload"])
    route_code, route_stdout, _ = _run([*common, "price", "route", "fixture-part", "--mode", "pve", "--quantity", "1"])
    cached_code, cached_stdout, _ = _run(
        [*common, "price", "route", "fixture-part", "--mode", "pve", "--quantity", "1"]
    )
    last_low_code, last_low_stdout, _ = _run(
        [
            *common,
            "price",
            "route",
            "fixture-part",
            "--mode",
            "pve",
            "--quantity",
            "1",
            "--price-mode",
            "last_low",
        ]
    )

    assert catalog_code == economy_code == reload_code == route_code == cached_code == last_low_code == 0
    assert json.loads(catalog_stdout)["networkRequested"] is False
    assert json.loads(economy_stdout)["generationId"] == "eco-pve-001"
    assert json.loads(reload_stdout)["activeEconomyGenerations"] == {"pve": "eco-pve-001"}
    route = json.loads(route_stdout)
    assert route["best"]["routeType"] == "flea"
    assert route["best"]["costRUB"] == 100
    assert route["context"]["economyGeneration"] == "eco-pve-001"
    assert route["optimality"] == "proven"
    assert route["cache"]["hit"] is False
    unknown_code, unknown_stdout, unknown_stderr = _run(
        [*common, "price", "route", "missing-item", "--mode", "pve", "--quantity", "1"]
    )
    assert unknown_code == 3
    assert unknown_stdout == ""
    assert json.loads(unknown_stderr)["error"]["code"] == "catalog_item_unknown"
    cached_route = json.loads(cached_stdout)
    assert cached_route["cache"] == {"hit": True, "key": route["cache"]["key"]}
    assert cached_route["best"] == route["best"]
    last_low_route = json.loads(last_low_stdout)
    assert last_low_route["context"]["parameters"]["priceMode"] == "last_low"
    assert last_low_route["cache"]["key"] != route["cache"]["key"]

    assert _run([*common, "data", "disable", "fixture-part"])[0] == 0
    disabled_code, disabled_stdout, _ = _run(
        [*common, "price", "route", "fixture-part", "--mode", "pve", "--quantity", "1"]
    )
    disabled_route = json.loads(disabled_stdout)
    assert disabled_code == 0
    assert disabled_route["best"]["costRUB"] is None
    assert disabled_route["best"]["missingReasons"] == ["globally_disabled"]
    assert disabled_route["context"]["parameters"]["disabledItemsRevision"] == 1
    assert disabled_route["cache"]["hit"] is False

    assert _run([*common, "data", "enable", "fixture-part"])[0] == 0
    enabled_code, enabled_stdout, _ = _run(
        [*common, "price", "route", "fixture-part", "--mode", "pve", "--quantity", "1"]
    )
    enabled_route = json.loads(enabled_stdout)
    assert enabled_code == 0
    assert enabled_route["best"]["costRUB"] == 100
    assert enabled_route["context"]["parameters"]["disabledItemsRevision"] == 2
    assert enabled_route["cache"]["hit"] is False
    assert enabled_route["cache"]["key"] not in {route["cache"]["key"], disabled_route["cache"]["key"]}

    sell_code, sell_stdout, sell_stderr = _run(
        [
            *common,
            "price",
            "sell",
            "fixture-part",
            "--mode",
            "pve",
            "--quantity",
            "1",
            "--base-price",
            "100",
            "--flea-sell-price",
            "200",
            "--trader-sell",
            "therapist=150",
        ]
    )
    sell = json.loads(sell_stdout)
    assert sell_code == 0
    assert sell_stderr == ""
    assert sell["sellEvidenceBasis"] == "published_generation_with_explicit_overrides"
    assert sell["explicitOverrides"] == ["basePriceRUB", "fleaSellPriceRUB", "traderSellOffers"]
    assert sell["acquisition"]["costRUB"] == 100
    assert sell["flea"]["available"] is True
    assert sell["flea"]["profit_rub"] == 89
    assert sell["trader"]["selected_offer"]["trader_id"] == "therapist"
    assert sell["trader"]["profit_rub"] == 50

    default_sell_code, default_sell_stdout, default_sell_stderr = _run(
        [*common, "price", "sell", "fixture-part", "--mode", "pve", "--quantity", "1"]
    )
    default_sell = json.loads(default_sell_stdout)
    assert default_sell_code == 0
    assert default_sell_stderr == ""
    assert default_sell["sellEvidenceBasis"] == "published_generation"
    assert default_sell["explicitOverrides"] == []
    assert default_sell["flea"]["fee_rub"] == 11
    assert default_sell["salePriceBasis"] == "last_low"
    assert default_sell["flea"]["gross_rub"] == 200
    code, output, _ = _run(
        [
            *common,
            "price",
            "sell",
            "fixture-part",
            "--mode",
            "pve",
            "--quantity",
            "1",
            "--sale-price-basis",
            "robust_history",
        ]
    )
    historical = json.loads(output)
    assert code == 0 and historical["saleHistory"]["basisUsable"] is False
    assert historical["flea"]["fee_rub"] is None and historical["flea"]["net_rub"] is None
    assert historical["trader"]["profit_rub"] == 75
    assert default_sell["flea"]["profit_rub"] == 89
    assert default_sell["trader"]["selected_offer"]["offer_id"] == "ragman-fixture"
    assert default_sell["trader"]["profit_rub"] == 75
    assert default_sell["feeEvidenceComparison"]["differenceRate"] == "0"
    assert default_sell["contextIdentity"] != sell["contextIdentity"]


def test_explicit_https_catalog_refresh_is_the_only_network_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "db.sqlite3"
    fixture_path = Path(__file__).parents[3] / "docs" / "development" / "golden" / "m2-catalog-economy-minimal.json"
    catalog = json.loads(fixture_path.read_text(encoding="utf-8"))["catalog"]
    requested: list[str] = []

    def fake_fetch(url: str, *, maximum_bytes: int = 64 * 1024 * 1024) -> object:
        assert maximum_bytes == 64 * 1024 * 1024
        requested.append(url)
        return catalog

    monkeypatch.setattr(cli, "_fetch_json_url", fake_fetch)
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "init"])[0] == 0
    code, stdout, stderr = _run(
        [*common, "data", "refresh", "catalog", "--source-url", "https://data.example.test/catalog.json"]
    )
    assert code == 0 and stderr == ""
    assert requested == ["https://data.example.test/catalog.json"]
    assert json.loads(stdout)["networkRequested"] is True


@pytest.mark.parametrize(
    "source_url",
    (
        "http://data.example.test/catalog.json",
        "https://user:secret@data.example.test/catalog.json",
        "https:///catalog.json",
    ),
)
def test_refresh_rejects_non_https_credentials_and_missing_host_before_network(source_url: str) -> None:
    with pytest.raises(AppError) as caught:
        cli._refresh_payload(Namespace(input_file=None, source_url=source_url))
    assert caught.value.code == "refresh_source_url_invalid"


class _NetworkResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.body = body
        self.headers = headers or {}
        self.read_limits: list[int] = []

    def __enter__(self) -> _NetworkResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self, limit: int) -> bytes:
        self.read_limits.append(limit)
        return self.body[:limit]


class _NetworkOpener:
    def __init__(self, outcome: _NetworkResponse | BaseException) -> None:
        self.outcome = outcome
        self.requests: list[str] = []

    def open(self, request: object, *, timeout: int) -> _NetworkResponse:
        assert timeout == 30
        self.requests.append(request.full_url)  # type: ignore[attr-defined]
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def test_refresh_rejects_redirect_without_requesting_the_target(monkeypatch: pytest.MonkeyPatch) -> None:
    source = "https://data.example.test/catalog.json"
    target = "https://redirect.example.test/target.json"
    headers = Message()
    headers["Location"] = target
    redirect = urllib.error.HTTPError(source, 302, "redirect", headers, None)
    opener = _NetworkOpener(redirect)

    def build_opener(handler: object) -> _NetworkOpener:
        assert handler is cli._RejectRedirects
        return opener

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    with pytest.raises(AppError) as caught:
        cli._fetch_json_url(source, maximum_bytes=16)
    assert caught.value.code == "refresh_redirect_rejected"
    assert opener.requests == [source]


@pytest.mark.parametrize(
    ("response", "maximum_bytes", "error_code", "expected_read_limits"),
    (
        (_NetworkResponse(b"{}", {"Content-Length": "5"}), 4, "refresh_response_too_large", []),
        (_NetworkResponse(b"12345"), 4, "refresh_response_too_large", [5]),
        (_NetworkResponse(b"\xff"), 4, "refresh_response_invalid_json", [5]),
    ),
)
def test_refresh_bounds_response_and_requires_utf8_json(
    monkeypatch: pytest.MonkeyPatch,
    response: _NetworkResponse,
    maximum_bytes: int,
    error_code: str,
    expected_read_limits: list[int],
) -> None:
    opener = _NetworkOpener(response)
    monkeypatch.setattr(urllib.request, "build_opener", lambda _handler: opener)
    with pytest.raises(AppError) as caught:
        cli._fetch_json_url("https://data.example.test/catalog.json", maximum_bytes=maximum_bytes)
    assert caught.value.code == error_code
    assert response.read_limits == expected_read_limits


@pytest.mark.parametrize(
    ("arguments", "error_code"),
    [
        (["--trader-sell", "therapist"], "trader_sell_argument_invalid"),
        (
            ["--trader-sell", "therapist=100", "--trader-sell", "therapist=200"],
            "trader_sell_duplicate",
        ),
        (["--base-price", "-1"], "sell_argument_invalid"),
    ],
)
def test_price_sell_rejects_invalid_explicit_inputs(
    tmp_path: Path,
    arguments: list[str],
    error_code: str,
) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    if error_code == "sell_argument_invalid":
        fixture_path = Path(__file__).parents[3] / "docs" / "development" / "golden" / "m2-catalog-economy-minimal.json"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        catalog_input = tmp_path / "catalog.json"
        economy_input = tmp_path / "economy.json"
        catalog_input.write_text(json.dumps(fixture["catalog"]), encoding="utf-8")
        economy_input.write_text(
            json.dumps({**fixture["economy"][0], "sourceFetchedAt": "2026-09-28T00:00:00Z"}),
            encoding="utf-8",
        )
        assert _run([*common, "db", "init"])[0] == 0
        assert _run([*common, "data", "refresh", "catalog", "--input", str(catalog_input)])[0] == 0
        assert _run([*common, "data", "refresh", "economy", "--mode", "pve", "--input", str(economy_input)])[0] == 0
    code, stdout, stderr = _run([*common, "price", "sell", "fixture-part", "--mode", "pve", *arguments])
    assert code == 2
    assert stdout == ""
    assert json.loads(stderr)["error"]["code"] == error_code


def test_refresh_cli_rejects_mode_mismatch_and_invalid_json(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    invalid = tmp_path / "invalid.json"
    mismatch = tmp_path / "mismatch.json"
    invalid.write_text("{", encoding="utf-8")
    mismatch.write_text(json.dumps({"mode": "pvp"}), encoding="utf-8")
    assert _run([*common, "db", "init"])[0] == 0

    invalid_code, _, invalid_stderr = _run([*common, "data", "refresh", "catalog", "--input", str(invalid)])
    mismatch_code, _, mismatch_stderr = _run(
        [*common, "data", "refresh", "economy", "--mode", "pve", "--input", str(mismatch)]
    )
    assert invalid_code == mismatch_code == 2
    assert json.loads(invalid_stderr)["error"]["code"] == "refresh_input_invalid_json"
    assert json.loads(mismatch_stderr)["error"]["code"] == "mode_argument_mismatch"


def test_price_route_player_basis_requires_profile_selector(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "init"])[0] == 0
    code, stdout, stderr = _run(
        [*common, "price", "route", "fixture-part", "--mode", "pve", "--availability", "player"]
    )
    assert code == 2
    assert stdout == ""
    assert json.loads(stderr)["error"]["code"] == "profile_required"


def test_errors_use_stderr_and_stable_exit_code(tmp_path: Path) -> None:
    code, stdout, stderr = _run(
        ["--format", "json", "--db", str(tmp_path / "db.sqlite3"), "data", "import-legacy", str(tmp_path / "x")]
    )
    payload = json.loads(stderr)
    assert code == 2
    assert stdout == ""
    assert payload["error"]["code"] == "legacy_source_missing"
    assert payload["error"]["retryable"] is False
    assert str(tmp_path) not in stderr


def test_doctor_and_human_status(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    code, stdout, stderr = _run(["--db", str(database), "doctor"])
    assert code == 0
    assert stderr == ""
    assert "networkChecked: no" in stdout
    assert "database:" in stdout
    assert '"searchBackend": "unavailable"' in stdout


def test_doctor_reports_catalog_search_fallback_after_init(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "init"])[0] == 0
    code, stdout, stderr = _run([*common, "doctor"])
    payload = json.loads(stdout)
    assert code == 0
    assert stderr == ""
    assert payload["catalogSearch"]["searchBackend"] == "normalized_scan"
    assert payload["catalogSearch"]["searchFallback"] is True


def test_database_cli_commands_and_missing_backup(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "migrate"])[0] == 0
    status_code, status_stdout, _ = _run([*common, "db", "status"])
    assert status_code == 0
    assert json.loads(status_stdout)["schemaVersion"] == SCHEMA_VERSION
    backup = tmp_path / "backup.sqlite3"
    backup_code, _, _ = _run([*common, "db", "backup", "--output", str(backup)])
    assert backup_code == 0
    restore_code, restore_stdout, _ = _run([*common, "db", "restore", str(backup)])
    assert restore_code == 0
    assert json.loads(restore_stdout)["status"] == "dry_run"
    missing_code, _, missing_stderr = _run([*common, "db", "restore", str(tmp_path / "missing.sqlite3")])
    assert missing_code == 2
    assert json.loads(missing_stderr)["error"]["code"] == "backup_missing"


def test_result_list_and_missing_show_or_export_cli_are_read_only(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    common = ["--format", "json", "--db", str(database)]
    assert _run([*common, "db", "init"])[0] == 0

    list_code, list_stdout, list_stderr = _run([*common, "result", "list", "--limit", "10"])
    show_code, show_stdout, show_stderr = _run([*common, "result", "show", "0" * 64])
    target = tmp_path / "result.json"
    export_code, export_stdout, export_stderr = _run(
        [
            *common,
            "result",
            "export",
            "0" * 64,
            "--export-format",
            "json",
            "--output",
            str(target),
        ]
    )

    assert list_code == 0
    assert list_stderr == ""
    assert json.loads(list_stdout) == {
        "count": 0,
        "networkRequested": False,
        "results": [],
        "status": "ok",
    }
    assert show_code == 3
    assert show_stdout == ""
    assert json.loads(show_stderr)["error"]["code"] == "result_not_found"
    assert export_code == 3
    assert export_stdout == ""
    assert json.loads(export_stderr)["error"]["code"] == "result_not_found"
    assert not target.exists()


def test_result_export_parser_keeps_display_and_file_formats_separate(tmp_path: Path) -> None:
    args = cli.build_parser().parse_args(
        [
            "--format",
            "human",
            "result",
            "export",
            "a" * 64,
            "--export-format",
            "markdown",
            "--output",
            str(tmp_path / "result.md"),
        ]
    )

    assert args.output_format == "human"
    assert args.export_format == "markdown"


def test_reload_missing_database_and_human_error_details(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    code, stdout, stderr = _run(["--db", str(database), "data", "reload"])
    assert code == 3
    assert stdout == ""
    assert "database_missing" in stderr

    rendered = io.StringIO()
    cli._render_error(AppError("probe", "message", 2, {"field": "x"}), "human", rendered)
    assert '"field": "x"' in rendered.getvalue()


def test_invalid_arguments_use_selected_stream_format_and_stable_exit_code(tmp_path: Path) -> None:
    secret = tmp_path / "private" / "input.json"
    code, stdout, stderr = _run(["--format=json", "about", str(secret)])
    payload = json.loads(stderr)
    assert code == 2
    assert stdout == ""
    assert payload["error"]["code"] == "invalid_arguments"
    assert str(secret) not in stderr


@pytest.mark.parametrize("output_format", ["human", "json"])
def test_error_details_redact_absolute_paths(tmp_path: Path, output_format: str) -> None:
    secret = tmp_path / "private" / "input.json"
    rendered = io.StringIO()
    cli._render_error(
        AppError("probe", "message", 2, {"path": secret, "nested": [str(secret)]}),
        output_format,
        rendered,
    )
    output = rendered.getvalue()
    assert str(tmp_path) not in output
    assert output.count("input.json") == 2


def test_error_details_redact_windows_paths_cross_platform() -> None:
    payload = AppError("probe", "message", 2, {"path": r"C:\Users\private\secret.txt"}).as_dict()
    assert payload["error"]["details"] == {"path": "secret.txt"}


def test_read_only_commands_do_not_attempt_network(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    assert _run(["--db", str(database), "db", "init"])[0] == 0

    def reject_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("read-only CLI command attempted network access")

    monkeypatch.setattr(socket, "socket", reject_network)
    commands = (
        ["--db", str(database), "about"],
        ["--db", str(database), "doctor"],
        ["--db", str(database), "db", "status"],
        ["--db", str(database), "data", "reload"],
        ["--db", str(database), "result", "list"],
    )
    assert [code for code, _, _ in map(_run, commands)] == [0, 0, 0, 0, 0]


def test_render_none_and_main_entrypoint(capsys: pytest.CaptureFixture[str]) -> None:
    rendered = io.StringIO()
    cli._render_result({"missing": None, "count": 1}, "human", rendered)
    assert rendered.getvalue() == "missing: -\ncount: 1\n"
    assert cli.main(["--format", "json", "about"]) == 0
    assert json.loads(capsys.readouterr().out)["application"] == "Tarkov Optimizer CLI"


def test_keyboard_interrupt_and_internal_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(_: Namespace) -> dict[str, object]:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_dispatch", interrupt)
    code, _, stderr = _run(["--format", "json", "about"])
    assert code == 5
    assert json.loads(stderr)["error"]["code"] == "cancelled"

    def explode(_: Namespace) -> dict[str, object]:
        raise RuntimeError("secret path")

    monkeypatch.setattr(cli, "_dispatch", explode)
    code, _, stderr = _run(["--format", "json", "about"])
    assert code == 10
    assert json.loads(stderr)["error"]["details"] == {"exceptionType": "RuntimeError"}


def test_unreachable_dispatch_guards(tmp_path: Path) -> None:
    manager_args = {"db": str(tmp_path / "db.sqlite3"), "output_format": "json"}
    with pytest.raises(AppError, match="未知命令"):
        cli._dispatch(Namespace(command="not-a-command", **manager_args))
    manager = DatabaseManager(tmp_path / "db.sqlite3")
    with pytest.raises(AppError, match="未知数据库命令"):
        cli._dispatch_database(manager, Namespace(db_command="unknown"))
    with pytest.raises(AppError, match="未知数据命令"):
        cli._dispatch_data(manager, Namespace(data_command="unknown"))
    with pytest.raises(AppError, match="未知 profile 命令"):
        cli._dispatch_profile(manager, Namespace(profile_command="unknown"))
    payload = tmp_path / "payload.json"
    payload.write_text("{}", encoding="utf-8")
    with pytest.raises(AppError, match="未知 refresh"):
        cli._dispatch_refresh(manager, Namespace(refresh_domain="unknown", input_file=payload))
    with pytest.raises(AppError, match="重复"):
        cli._parse_trader_levels(["prapor=1", "prapor=2"])
    with pytest.raises(AppError, match="未知 price 命令"):
        cli._dispatch_price(manager, Namespace(price_command="unknown"))
    with pytest.raises(AppError, match="未知 result 命令"):
        cli._dispatch_result(manager, Namespace(result_command="unknown"))


def test_price_sell_parser_defaults_and_legacy_require_all_alias() -> None:
    parser = cli.build_parser()
    defaults = parser.parse_args(["price", "sell", "item", "--mode", "pve"])
    whole_stack = parser.parse_args(["price", "sell", "item", "--mode", "pve", "--require-all"])
    assert defaults.quantity == 5
    assert defaults.offer_price_mode == "per_item"
    assert defaults.fee_formula_version == 1
    assert whole_stack.offer_price_mode == "whole_stack"


def test_sell_evidence_helpers_are_deterministic_and_fail_closed() -> None:
    first = TraderSellOffer("cli:a", "a", 100, 100, "RUB")
    second = TraderSellOffer("cli:b", "b", 200, 200, "RUB")
    assert cli._sell_override_fingerprint(10, 20, (first, second)) == cli._sell_override_fingerprint(
        10, 20, (second, first)
    )
    assert cli._sell_override_fingerprint(10, 20, (first,)) != cli._sell_override_fingerprint(10, 21, (first,))

    fee = PublishedFeeEvidence("fee-a", "item", 1, False, 100, 200, 11, None, 1)
    same = PublishedFeeEvidence("fee-b", "item", 1, False, 100, 200, 11, None, 1)
    conflict = PublishedFeeEvidence("fee-c", "item", 1, False, 100, 201, 12, None, 1)
    assert cli._select_published_fee((), count=1, require_all=False, formula_version=1) is None
    assert cli._select_published_fee((fee, same), count=1, require_all=False, formula_version=1) == fee
    with pytest.raises(AppError, match="冲突"):
        cli._select_published_fee((fee, conflict), count=1, require_all=False, formula_version=1)

    assert cli._fee_evidence_comparison(None, 11) == {
        "comparable": False,
        "reason": "published_fee_evidence_missing",
    }
    missing = PublishedFeeEvidence("missing", "item", 1, False, None, 200, None, "missing", 1)
    assert cli._fee_evidence_comparison(missing, None) == {"comparable": False, "reason": "missing"}
    assert cli._fee_evidence_comparison(fee, 12)["warning"] == "fee_formula_validation_difference"
    zero = PublishedFeeEvidence("zero", "item", 1, False, 100, 200, 0, None, 1)
    assert cli._fee_evidence_comparison(zero, 0)["differenceRate"] is None
