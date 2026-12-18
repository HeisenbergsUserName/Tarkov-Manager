"""Exercise the real transport, CLI worker and database through their public boundaries."""

from __future__ import annotations

import hashlib
import http.client
import json
import sys
import tempfile
import time
import unittest
from collections.abc import Callable
from concurrent.futures import CancelledError
from functools import partial
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

from tarkov_core.arguments import command_registry
from tarkov_core.backend import Command, CommandResult
from tarkov_core.choices import BUILD_CATEGORIES, public_options
from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.cli import build_parser
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.loadout_output import save_result
from tarkov_optimizer_cli.loadout_validation import IRON_SIGHT_CATEGORY, SIGHT_CATEGORY
from tarkov_windows.process import WindowsCommand

from tarkov_optimizer_webui.jobs import Job, JobManager
from tarkov_optimizer_webui.server import WebServer, main


class LauncherTest(unittest.TestCase):
    def test_browser_is_opt_in_and_uses_bound_port(self) -> None:
        opened = Event()

        def record_open(url: str) -> bool:
            opened.set()
            return True

        with (
            patch("webbrowser.open", side_effect=record_open) as browser,
            patch.object(WebServer, "serve_forever", autospec=True) as serve,
            patch("builtins.print"),
        ):
            self.assertEqual(main(["--port", "0"]), 0)
            browser.assert_not_called()
            serve.side_effect = lambda server: self.assertTrue(opened.wait(3))
            self.assertEqual(main(["--port", "0", "--open-browser"]), 0)
            server = serve.call_args.args[0]
            browser.assert_called_once_with(f"http://127.0.0.1:{server.server_port}/?launcher=1")


class ContractTest(unittest.TestCase):
    def test_cancel_before_spawn_never_starts_a_worker(self) -> None:
        execution = WindowsCommand()
        execution.cancel()
        with patch("subprocess.Popen") as spawn, self.assertRaises(CancelledError):
            execution.run(Command(Path.cwd(), (), 64), lambda _: None)
        spawn.assert_not_called()

    def test_job_manager_uses_injected_execution_backend(self) -> None:
        finished = Event()
        requests: list[Command] = []

        class Backend:
            def run(self, request: Command, emit: Callable[[bytes], None]) -> CommandResult:
                requests.append(request)
                emit(b'{"event":"progress","phaseCode":"test"}')
                return CommandResult(0, b'{"ok":true}')

            def cancel(self) -> None:
                raise AssertionError("completed job was cancelled")

        jobs = JobManager(Path.cwd(), Backend)
        self.addCleanup(jobs.close)
        job = jobs.submit("fixture", ["example"], finished.set)
        self.assertTrue(finished.wait(5))
        state = jobs.get(str(job["id"]))
        self.assertEqual(requests[0].argv, ("example",))
        self.assertEqual(state["status"], "succeeded")
        self.assertEqual(state["result"], {"ok": True})
        self.assertEqual(state["progress"], [{"event": "progress", "phaseCode": "test"}])

    def test_build_preferences_follow_submission_order_and_do_not_interrupt_progress(self) -> None:
        jobs = JobManager(Path.cwd(), WindowsCommand)
        self.addCleanup(jobs.close)
        event = b'{"event":"progress","phaseCode":"solve","message":"solver.model"}\n'
        saves: list[int] = []

        def save(order: int) -> dict[str, object]:
            saves.append(order)
            if order == 3:
                raise OSError("simulated unavailable settings store")
            return {"revision": order}

        for order in (2, 1, 3):
            job = Job(str(order), "loadout/preset", submission=order, save_policies=partial(save, order))
            jobs._receive(job, event)
            jobs._receive(job, event)
            self.assertEqual(len(job.progress), 2)
            if order == 3:
                self.assertEqual(job.public()["buildPolicies"], {"failed": True})
        self.assertEqual(saves, [2, 3])

    def test_schema_covers_public_commands_and_only_exposes_canonical_flags(self) -> None:
        commands = command_registry()
        self.assertEqual(len(commands), 30)
        self.assertEqual({key for key in commands if key.startswith("market/")}, {"market/radar", "market/price-gap"})
        for key in ("market/radar", "market/price-gap"):
            self.assertFalse({"availability", "highest_price_mode", "lowest_price_mode"} & commands[key].fields.keys())
            self.assertFalse({"min_profit_rub", "min_profit_rate"} & commands[key].fields.keys())
        self.assertEqual(
            commands["market/radar"].fields["sort_by"].choices, ("price", "offer_count", "confidence", "item_id")
        )
        for key in ("market/radar", "market/price-gap", "price/sell", "loadout/preset", "loadout/sensitivity"):
            fields = commands[key].fields
            self.assertFalse({"intelligence_center_3", "intel3", "intelligence_center_level_3"} & fields.keys())
            for name, total in (("intelligence_center_level", 4), ("hideout_management_level", 52)):
                self.assertEqual(fields[name].choices, tuple(range(total)))
                self.assertEqual(fields[name].default, 0)
        for key in ("market/radar", "market/price-gap", "price/route", "price/sell"):
            depth = commands[key].fields["max_depth"]
            self.assertEqual(depth.choices, (0, 1, 2, 3))
            self.assertEqual(depth.default, 1)
        basis = commands["market/radar"].fields["basis"]
        self.assertEqual(basis.default, "last_low")
        self.assertEqual(basis.choices, ("last_low", "robust_history", "acquisition_cost"))
        self.assertEqual(commands.keys(), command_registry("en").keys())
        self.assertEqual(commands["price/sell"].fields["offer_price_mode"].flags, ("--offer-price-mode",))
        self.assertEqual(commands["data/refresh/catalog"].mutex[0]["required"], True)
        self.assertTrue(commands["db/restore"].fields["backup"].upload)
        self.assertFalse(commands["db/backup"].fields["output"].upload)

    def test_positional_text_and_named_values_are_not_interpreted_as_flags(self) -> None:
        commands = command_registry()
        argv = commands["data/search"].argv(Path("sample.db"), {"query": "--db", "limit": 1}, "en", str)
        self.assertEqual(argv[-2:], ["--", "--db"])
        parsed = build_parser().parse_args(argv)
        self.assertEqual(str(parsed.db), "sample.db")
        self.assertEqual(parsed.query, "--db")
        profile = commands["profile/set"].argv(
            Path("sample.db"),
            {"profile_id": "demo", "name": "--apply", "flea_access": False, "trader": ["a=1", "b=2"]},
            "en",
            str,
        )
        self.assertIn("--name=--apply", profile)
        self.assertIn("--no-flea-access", profile)
        self.assertIn("--trader=a=1", profile)
        self.assertIn("--trader=b=2", profile)
        with self.assertRaises(ValueError):
            commands["db/init"].argv(Path("sample.db"), {"db": "other.db"}, "en", str)

    def test_each_public_command_and_mutually_exclusive_alternative_roundtrips(self) -> None:
        parser = build_parser()
        for name, command in command_registry().items():
            with self.subTest(command=name):
                args: dict[str, object] = {}
                for key, field in command.fields.items():
                    if field.choices:
                        value: object = field.choices[0]
                    elif field.type == "boolean":
                        value = not field.store_false
                    elif field.type in {"integer", "number"}:
                        value = 1
                    else:
                        value = "sample"
                    args[key] = [value] if field.multiple else value
                variants = [args]
                for mutex in command.mutex:
                    members = mutex["fields"]
                    assert isinstance(members, list)
                    variants = [
                        {key: value for key, value in existing.items() if key not in members or key == keep}
                        for existing in variants
                        for keep in members
                    ]
                for variant in variants:
                    raw = command.argv(Path("bridge.sqlite3"), variant, "en", str)
                    parsed = parser.parse_args(raw)
                    self.assertEqual(str(parsed.db), "bridge.sqlite3")
                    for name_part, value in variant.items():
                        actual = getattr(parsed, name_part)
                        if command.fields[name_part].type == "path":
                            actual = str(actual)
                        if command.fields[name_part].type == "number":
                            actual = float(actual)
                        self.assertEqual(actual, value)


class ServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.db = root / "shared.db"
        frontend = root / "test-assets"
        frontend.mkdir()
        (frontend / "index.html").write_text("<title>HTTP test asset</title>", encoding="utf-8")
        (root / "keep.txt").write_text("not a public asset", encoding="utf-8")
        self.server = WebServer(0, self.db, frontend)
        self.thread = Thread(target=self.server.serve_forever)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.directory.cleanup()

    def request(
        self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None
    ) -> tuple[int, bytes, dict[str, str]]:
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def post(self, path: str, data: object) -> tuple[int, bytes, dict[str, str]]:
        return self.request(
            "POST",
            path,
            json.dumps(data).encode(),
            {
                "Content-Type": "application/json",
                "Origin": self.server.origin,
                "X-CSRF-Token": self.server.token,
            },
        )

    def submit(self, command: str, args: dict[str, object] | None = None) -> str:
        code, value, _ = self.post("/api/jobs", {"command": command, "args": args or {}})
        self.assertEqual(code, 202, value)
        return str(json.loads(value)["id"])

    def finish(self, job_id: str) -> dict[str, Any]:
        until = time.monotonic() + 20
        while time.monotonic() < until:
            code, value, _ = self.request("GET", "/api/jobs/" + job_id)
            self.assertEqual(code, 200, value)
            state = json.loads(value)
            if state["status"] not in ("queued", "running"):
                return dict(state)
            time.sleep(0.04)
        self.fail("Worker did not reach a terminal state")

    def test_local_icon_urls_are_read_only_and_cannot_escape_the_cache(self) -> None:
        directory = self.db.parent.resolve() / "icons"
        directory.mkdir()
        (directory / "sample.webp").write_bytes(b"example icon")
        with patch("tarkov_optimizer_webui.server.ICON_DIRECTORY", directory):
            status, body, headers = self.request("GET", "/api/icons/sample.webp")
            self.assertEqual((status, body, headers["Content-Type"]), (200, b"example icon", "image/webp"))
            for bad in ("../keep.txt", "%2e%2e%2fkeep.txt", "sample.png", "absent.webp"):
                self.assertEqual(self.request("GET", "/api/icons/" + bad)[0], 404)

    def test_shutdown_stops_the_server_loop(self) -> None:
        self.assertEqual(self.post("/api/shutdown", {})[0], 202)
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def test_loopback_host_origin_csrf_and_static_boundaries(self) -> None:
        code, body, headers = self.request("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"HTTP test asset", body)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(self.request("GET", "/%2e%2e/keep.txt")[0], 404)
        self.assertEqual(self.request("GET", "/api/bootstrap", headers={"Host": "external.invalid"})[0], 403)
        self.assertEqual(self.request("POST", "/api/jobs", b"{}", {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(
            self.request(
                "POST",
                "/api/jobs",
                b"{}",
                {
                    "Content-Type": "application/json",
                    "Origin": "https://example.invalid",
                    "X-CSRF-Token": self.server.token,
                },
            )[0],
            403,
        )
        self.assertFalse(self.db.exists())

    def test_an_occupied_port_does_not_stop_the_existing_service(self) -> None:
        with self.assertRaises(OSError):
            WebServer(self.server.server_port, self.db, self.server.frontend)
        self.assertEqual(self.request("GET", "/")[0], 200)

    def test_shared_database_and_no_implicit_initialization(self) -> None:
        state = self.finish(self.submit("db/status"))
        self.assertFalse(state["result"]["exists"])
        self.assertFalse(self.db.exists())
        initialized = self.finish(self.submit("db/init"))
        self.assertEqual(initialized["status"], "succeeded", initialized)
        native = DatabaseManager(self.db).status()
        via_web = self.finish(self.submit("db/status"))["result"]
        self.assertEqual(via_web["schemaVersion"], native["schemaVersion"])
        self.assertEqual(via_web["activeEconomyGenerations"], native["activeEconomyGenerations"])

    def test_root_picker_uses_active_catalog_names_without_prices(self) -> None:
        endpoint = "/api/catalog/roots"
        self.assertEqual(json.loads(self.request("GET", endpoint)[1])["items"], [])
        self.assertFalse(self.db.exists())
        manager = DatabaseManager(self.db)
        manager.initialize()
        for revision in ("old", "current"):
            items = [
                {
                    "itemId": kind + revision,
                    "types": ["gun" if kind == "slotless" else kind],
                    "slots": (
                        []
                        if kind == "slotless"
                        else [
                            {"slotId": kind + "-slot", "required": False, "allowedItemIds": [], "excludedItemIds": []}
                        ]
                    ),
                    "width": 1,
                    "height": 1,
                    "stackMaxSize": 1,
                    "texts": {
                        "en": {"name": "Blue Example", "shortName": "EX"},
                        "zh-CN": {"name": "蓝色示例", "shortName": "示例"},
                    },
                }
                for kind in ("gun", "mods", "weapon", "slotless")
            ]
            CatalogRevisionPublisher(manager).publish(stage_catalog({"revisionId": revision, "items": items}))
        roots = json.loads(self.request("GET", endpoint)[1])["items"]
        self.assertEqual([item["itemId"] for item in roots], ["guncurrent", "weaponcurrent"])
        desktop = json.loads(self.request("GET", "/api/choices")[1])
        self.assertTrue({"headAudio", "headProtection"} <= desktop.keys())
        with patch("tarkov_core.choices.SettingsService", side_effect=AssertionError("private settings")):
            shared = public_options(self.db, "zh-CN", icons_dir=self.db.parent)
        self.assertEqual(set(shared), {"items", "categories", "revision"})
        self.assertFalse({"headAudio", "headProtection"} & shared.keys())
        self.assertEqual(shared["items"], desktop["items"])
        choices = desktop["items"]
        self.assertEqual([i["id"] for i in choices if i["buildRoot"]], [r["itemId"] for r in roots])
        self.assertIn("slotlesscurrent", {i["id"] for i in choices})
        self.assertEqual(roots[0]["name"], "蓝色示例")
        self.assertEqual(roots[0]["labels"], ["Blue Example", "EX", "蓝色示例", "示例"])
        self.assertEqual(json.loads(self.request("GET", endpoint + "?locale=en")[1])["items"][0]["shortName"], "EX")

    def test_loadout_only_switch_requires_a_real_catalog_item_and_boolean(self) -> None:
        endpoint = "/api/loadout/item-state"
        self.assertEqual(self.post(endpoint, {"itemId": "x", "disabled": True})[0], 400)
        self.assertFalse(self.db.exists())
        manager = DatabaseManager(self.db)
        manager.initialize()
        item = {
            "itemId": "x",
            "types": ["mods"],
            "width": 1,
            "height": 1,
            "stackMaxSize": 1,
            "texts": {"en": {"name": "Example", "shortName": "Ex"}},
        }
        CatalogRevisionPublisher(manager).publish(stage_catalog({"revisionId": "demo", "items": [item]}))
        self.assertEqual(self.post(endpoint, {"itemId": "x", "disabled": "true"})[0], 400)
        self.assertEqual(self.post(endpoint, {"itemId": "unknown", "disabled": True})[0], 409)
        for disabled in (True, False):
            code, data, _ = self.post(endpoint, {"itemId": "x", "disabled": disabled})
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(data)["changed"])
            row = json.loads(self.request("GET", "/api/choices")[1])["items"][0]
            self.assertEqual(row["buildDisabled"], disabled)
            self.assertFalse(row["disabled"])
            self.assertNotIn("gameStats", row)

    def test_item_labels_preserve_the_saved_catalog_revision(self) -> None:
        manager = DatabaseManager(self.db)
        manager.initialize()
        for revision, name in (("previous", "Original label"), ("current", "Current label")):
            catalog = {
                "revisionId": revision,
                "items": [
                    {
                        "itemId": "example",
                        "width": 1,
                        "height": 1,
                        "stackMaxSize": 1,
                        "texts": {"en": {"name": name, "shortName": "Example"}},
                    }
                ],
            }
            CatalogRevisionPublisher(manager).publish(stage_catalog(catalog))
        _, default, _ = self.request("GET", "/api/catalog/items?id=example")
        _, frozen, _ = self.request("GET", "/api/catalog/items?id=example&revision=previous")
        _, missing, _ = self.request("GET", "/api/catalog/items?id=example&revision=missing")
        self.assertEqual(json.loads(default)["items"][0]["name"], "Current label")
        self.assertEqual(json.loads(frozen)["items"][0]["name"], "Original label")
        self.assertEqual(json.loads(missing)["items"], [])

    def test_database_backup_and_restore_preview_consume_uploaded_manifest(self) -> None:
        initialized = self.finish(self.submit("db/init"))
        self.assertEqual(initialized["status"], "succeeded", initialized)
        target = self.db.with_name("test-backup.sqlite3")
        backup = self.finish(self.submit("db/backup", {"output": str(target)}))
        self.assertEqual(backup["status"], "succeeded", backup)
        headers = {
            "Content-Type": "application/octet-stream",
            "Origin": self.server.origin,
            "X-CSRF-Token": self.server.token,
        }
        code, data, _ = self.request("POST", "/api/uploads?name=test-backup.sqlite3", target.read_bytes(), headers)
        self.assertEqual(code, 201)
        upload = json.loads(data)
        manifest = target.with_name(target.name + ".manifest.json")
        code, _, _ = self.request(
            "POST",
            "/api/uploads?name=test-backup.sqlite3.manifest.json&manifestFor=" + upload["uploadId"],
            manifest.read_bytes(),
            headers,
        )
        self.assertEqual(code, 201)
        restore = self.finish(self.submit("db/restore", {"backup": {"uploadId": upload["uploadId"]}}))
        self.assertEqual(restore["status"], "succeeded", restore)
        self.assertEqual(restore["result"]["status"], "dry_run")
        self.assertFalse(restore["result"]["wouldWrite"])
        self.assertFalse((self.server.uploads.directory / upload["uploadId"]).exists())

    @staticmethod
    def publish_solver_data(path: Path, *, optics: bool = False) -> None:
        manager = DatabaseManager(path)
        manager.initialize()
        base = {"width": 1, "height": 1, "stackMaxSize": 1, "scaledAttributes": {}}
        payload = {
            "revisionId": "solver-test",
            "categories": [
                {"categoryId": cat}
                for cat in (
                    BUILD_CATEGORIES["magazine"],
                    BUILD_CATEGORIES["silencer"],
                    SIGHT_CATEGORY,
                    IRON_SIGHT_CATEGORY,
                )
            ],
            "presetsComplete": True,
            "presets": [
                {
                    "presetId": "box-default",
                    "baseItemId": "box",
                    "isDefault": True,
                    "contents": [{"itemId": "box", "quantity": 1}, {"itemId": "token", "quantity": 1}],
                }
            ],
            "categoryConflictsComplete": True,
            "slotConflictsComplete": True,
            "loadoutAttributesComplete": True,
            "attributeScale": 1000,
            "items": [
                dict(
                    base,
                    itemId="box",
                    types=["gun"],
                    texts={"en": {"name": "Box"}},
                    slots=[
                        {
                            "slotId": "content",
                            "required": True,
                            "allowedItemIds": ["token", "alternate"],
                            "excludedItemIds": [],
                        }
                    ],
                ),
                dict(base, itemId="box-default", texts={"en": {"name": "Default"}}),
                dict(
                    base,
                    itemId="token",
                    texts={"en": {"name": "Token"}},
                    categoryIds=[BUILD_CATEGORIES["magazine"]]
                    + ([SIGHT_CATEGORY, IRON_SIGHT_CATEGORY] if optics else []),
                ),
                dict(
                    base,
                    itemId="alternate",
                    texts={"en": {"name": "Alternative"}},
                    categoryIds=[BUILD_CATEGORIES["silencer"]] + ([SIGHT_CATEGORY] if optics else []),
                ),
            ],
        }
        CatalogRevisionPublisher(manager).publish(stage_catalog(payload))
        EconomyGenerationPublisher(manager).publish(
            {
                "generationId": "prices",
                "catalogRevisionId": "solver-test",
                "mode": "pve",
                "sourceFetchedAt": "2026-12-14T00:00:00Z",
                "quotes": [
                    {"itemId": "box", "source": "flea", "unitPriceRUB": 500},
                    {"itemId": "token", "source": "flea", "unitPriceRUB": 100},
                    {"itemId": "alternate", "source": "flea", "unitPriceRUB": 120},
                    {"itemId": "box-default", "source": "flea", "unitPriceRUB": 150},
                ],
            }
        )

    def test_optic_policy_distinguishes_iron_in_all_three_forms(self) -> None:
        self.publish_solver_data(self.db, optics=True)
        base = {"mode": "pve", "root_item_id": "box", "allow_sights": True}
        category = [BUILD_CATEGORIES["sights"]]
        blocked = self.finish(self.submit("loadout/optimize", dict(base, excluded_category_ids=[IRON_SIGHT_CATEGORY])))
        self.assertEqual(blocked["status"], "succeeded", blocked["error"])
        self.assertEqual({i["itemId"] for i in blocked["result"]["domain"]["tree"]["items"]}, {"box", "alternate"})
        required = self.finish(self.submit("loadout/optimize", dict(base, required_category_ids=category)))
        self.assertEqual(required["status"], "succeeded", required["error"])
        self.assertEqual(required["buildPolicies"]["values"]["sights"], "require")
        self.assertEqual({i["itemId"] for i in required["result"]["domain"]["tree"]["items"]}, {"box", "alternate"})
        preset = self.finish(
            self.submit("loadout/preset", dict(base, preset_id="box-default", exclude_category=category))
        )
        self.assertEqual(preset["status"], "succeeded", preset["error"])
        self.assertEqual(preset["buildPolicies"]["values"]["sights"], "exclude")
        self.assertEqual({i["itemId"] for i in preset["result"]["domain"]["tree"]["items"]}, {"box", "token"})
        no_iron = dict(base, preset_id="box-default", exclude_category=[IRON_SIGHT_CATEGORY])
        upgraded = self.finish(self.submit("loadout/preset", no_iron))
        self.assertEqual(upgraded["status"], "succeeded", upgraded["error"])
        self.assertEqual({i["itemId"] for i in upgraded["result"]["domain"]["tree"]["items"]}, {"box", "alternate"})
        args = dict(
            base, axis="weight", build_mode="full", required_category=category, excluded_category=[IRON_SIGHT_CATEGORY]
        )
        analysis = self.finish(self.submit("loadout/sensitivity", args))
        self.assertEqual(analysis["status"], "succeeded", analysis["error"])
        points = analysis["result"]["domain"]["points"]
        self.assertTrue(points)
        for point in points:
            self.assertEqual({i["itemId"] for i in point["pointPayload"]["tree"]["items"]}, {"box", "alternate"})

    def test_performance_weight_axis_revalidates_and_preserves_save_when_priced(self) -> None:
        self.publish_solver_data(self.db)
        args = {
            "mode": "pve",
            "root_item_id": "box",
            "build_mode": "full",
            "axis": "weight",
            "budget_max_rub": 1,
            "current_log_position": "3.9",
            "recoil_weight_milli": 4798,
            "required_item": ["token"],
        }
        job = self.finish(self.submit("loadout/sensitivity", args))
        self.assertEqual(job["status"], "succeeded", job["error"])
        domain = job["result"]["domain"]
        self.assertIsNone(domain["budgetSensitivity"])
        report = domain["recoilWeightSensitivity"]
        self.assertTrue(report["boundariesProven"])
        self.assertEqual(report["evaluatedPointCount"], 3)
        self.assertEqual(report["inferredPointCount"], 198)
        self.assertEqual(len(domain["solverRuns"]), 3)
        self.assertEqual([p["slider"] for p in domain["points"]], [i / 10 for i in range(-100, 101)])
        current = [p for p in domain["points"] if "current" in p["roles"]]
        self.assertEqual([(p["slider"], p["pointIndex"]) for p in current], [(3.9, 139)])
        for row in domain["points"]:
            self.assertTrue(row["proven"] and row["independentlyRevalidated"])
            self.assertEqual(row["costRUB"], 100)
            self.assertTrue(row["selectable"])
        output = f"/api/jobs/{job['id']}/output"
        self.assertEqual(self.post(output, {"action": "markdown"})[0], 200)
        status, raw, _ = self.post(output, {"action": "save", "point": "recoil_weight:139"})
        self.assertEqual(status, 200, raw)

    def test_performance_weight_axis_allows_unavailable_items_without_false_cost(self) -> None:
        self.publish_solver_data(self.db)
        EconomyGenerationPublisher(DatabaseManager(self.db)).publish(
            {
                "generationId": "without-price",
                "catalogRevisionId": "solver-test",
                "mode": "pve",
                "sourceFetchedAt": "2026-12-15T00:00:00Z",
                "quotes": [
                    {
                        "itemId": "token",
                        "source": "flea",
                        "noFlea": True,
                        "unitPriceRUB": None,
                        "missingReason": "flea_prohibited",
                    }
                ],
            }
        )
        for mode in ("full", "incremental"):
            args = {
                "mode": "pve",
                "root_item_id": "box",
                "build_mode": mode,
                "axis": "weight",
                "required_item": ["token"],
            }
            if mode == "incremental":
                args.update(preset_id="box-default")
            job = self.finish(self.submit("loadout/sensitivity", args))
            self.assertEqual(job["status"], "succeeded", job["error"])
            domain = job["result"]["domain"]
            self.assertTrue(domain["recoilWeightSensitivity"]["boundariesProven"])
            self.assertEqual(len(domain["points"]), 201)
            for row in domain["points"]:
                self.assertTrue(row["proven"] and row["independentlyRevalidated"])
                self.assertIsNone(row["costRUB"])
                self.assertIsNone(row["procurementProofComplete"])
                self.assertFalse(row["selectable"])
                self.assertIn("token", [x["itemId"] for x in row["pointPayload"]["tree"]["items"]])
            self.assertEqual(self.post(f"/api/jobs/{job['id']}/output", {"action": "markdown"})[0], 200)

    def test_build_defaults_track_actual_solves_across_all_three_forms(self) -> None:
        self.publish_solver_data(self.db)

        def preferences() -> dict[str, Any]:
            return dict(json.loads(self.request("GET", "/api/choices")[1])["buildPolicies"])

        auto = dict.fromkeys(BUILD_CATEGORIES, "auto")
        self.assertEqual(preferences(), {"revision": 0, "values": auto})
        args = {"mode": "pve", "root_item_id": "box"}
        wrong = self.finish(self.submit("loadout/optimize", dict(args, root_item_id="token")))
        self.assertEqual(wrong["status"], "failed")
        invalid = self.finish(self.submit("loadout/preset", dict(args, preset_id="missing")))
        self.assertEqual(invalid["status"], "failed")
        self.assertEqual(preferences()["revision"], 0)
        optimized = self.finish(
            self.submit(
                "loadout/optimize",
                dict(
                    args,
                    allow_sights=False,
                    required_category_ids=[BUILD_CATEGORIES["magazine"]],
                    excluded_category_ids=[BUILD_CATEGORIES["silencer"]],
                    required_item_ids=["token"],
                ),
            )
        )
        self.assertEqual(optimized["status"], "succeeded", optimized["error"])
        first = {"sights": "exclude", "silencer": "exclude", "magazine": "require"}
        self.assertEqual(optimized["buildPolicies"], {"revision": 1, "values": first})
        self.assertEqual(preferences(), optimized["buildPolicies"])
        preset = self.finish(self.submit("loadout/preset", dict(args, preset_id="box-default")))
        self.assertEqual(preset["status"], "succeeded", preset["error"])
        self.assertEqual(preferences(), {"revision": 2, "values": auto})
        analysis = self.finish(
            self.submit(
                "loadout/sensitivity",
                dict(
                    args,
                    build_mode="full",
                    axis="budget",
                    budget_boundary_count=1,
                    excluded_category=[BUILD_CATEGORIES["silencer"]],
                ),
            )
        )
        self.assertEqual(analysis["status"], "succeeded", analysis["error"])
        self.assertEqual(preferences(), {"revision": 3, "values": dict(auto, silencer="exclude")})
        output = f"/api/jobs/{analysis['id']}/output"
        self.assertEqual(self.post(output, {"action": "save"})[0], 400)
        self.assertEqual(self.post(output, {"action": "markdown"})[0], 200)
        # Simulate an existing CLI analysis. The WebUI should leave it intact and
        # list only actual builds, including individual selected analysis points.
        save_result(DatabaseManager(self.db), analysis["result"])
        self.assertEqual(json.loads(self.request("GET", "/api/choices")[1])["saved"], [])
        self.assertEqual(self.finish(self.submit("result/list"))["result"]["count"], 0)
        with DatabaseManager(self.db).read_session() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM loadout_sensitivity_runs").fetchone()[0], 1)
        selected = next(p for p in analysis["result"]["domain"]["points"] if p["selectable"])
        point = f"{selected['axis']}:{selected['pointIndex']}"
        code, raw, _ = self.post(output, {"action": "save", "point": point})
        self.assertEqual(code, 200, raw)
        record_id = json.loads(raw)["persistence"]["resultId"]
        saved = json.loads(self.request("GET", "/api/choices")[1])["saved"]
        self.assertEqual([(r["id"], r["module"]) for r in saved], [(record_id, "loadout")])
        record = self.finish(self.submit("result/show", {"result_id": record_id}))
        self.assertEqual(self.post(f"/api/jobs/{record['id']}/output", {"action": "markdown"})[0], 200)
        invalid_filter = self.finish(
            self.submit("loadout/optimize", dict(args, required_category_ids=[BUILD_CATEGORIES["sights"]]))
        )
        self.assertEqual(invalid_filter["error"]["code"], "loadout_filter_out_of_scope")
        self.assertEqual(preferences()["revision"], 3)
        # Both categories exist, but cannot occupy the single slot together.
        incompatible = [BUILD_CATEGORIES[key] for key in ("magazine", "silencer")]
        infeasible = self.finish(self.submit("loadout/optimize", dict(args, required_category_ids=incompatible)))
        self.assertEqual(infeasible["result"]["status"], "INFEASIBLE")
        self.assertEqual(preferences(), {"revision": 4, "values": dict(auto, magazine="require", silencer="require")})

    def test_worker_loads_native_solver_with_cancel_pipe_open(self) -> None:
        self.publish_solver_data(self.db)
        outcome = self.finish(
            self.submit(
                "loadout/optimize",
                {
                    "root_item_id": "box",
                    "mode": "pve",
                },
            )
        )
        self.assertEqual(outcome["status"], "succeeded", outcome["error"])
        result = outcome["result"]
        self.assertEqual(result["status"], "OPTIMAL")
        self.assertEqual(result["domain"]["tree"]["actualCostRUB"], 600)
        codes = [d["code"] for d in result["diagnostics"]]
        self.assertIn("engine_cp_sat", codes)
        url = f"/api/jobs/{outcome['id']}/equivalents"
        code, raw, _ = self.post(url, {})
        self.assertEqual(code, 200, raw)
        variants = json.loads(raw)
        options = variants["panels"][0]["options"]
        self.assertEqual([p["cost"] for p in options], [600, 620])
        self.assertEqual(set(variants["views"]), {options[1]["key"]})
        preview = variants["views"][options[1]["key"]]
        self.assertEqual(preview["tree"]["actualCostRUB"], 620)
        self.assertEqual([n["itemId"] for n in preview["storage"]["nodes"]][1:], ["alternate"])
        self.assertNotIn("solution", preview)
        self.assertEqual(self.post(url, {"selection": "not-issued"})[0], 400)
        code, raw, _ = self.post(url, {"selection": options[1]["key"]})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["view"]["tree"]["actualCostRUB"], 620)
        self.assertEqual(json.loads(raw)["view"], preview)
        endpoint = f"/api/jobs/{outcome['id']}/output"
        selection = options[1]["key"]
        self.assertEqual(self.post(endpoint, {"action": "save", "selection": "wrong"})[0], 400)
        self.assertEqual(self.post(endpoint, {"action": "save", "domain": {}})[0], 400)
        code, raw, _ = self.post(endpoint, {"action": "json", "selection": selection})
        self.assertEqual(code, 200, raw)
        exported = json.loads(raw)
        self.assertEqual(exported["status"], "FEASIBLE")
        self.assertEqual(exported["domain"]["storage"]["actualCostRUB"], 620)
        self.assertEqual(exported["domain"]["solution"]["selectedItemIds"], ["alternate"])
        code, raw, _ = self.post(endpoint, {"action": "markdown", "selection": selection})
        self.assertEqual(code, 200, raw)
        self.assertIn("Alternative", raw.decode())
        self.assertEqual(json.loads(self.request("GET", "/api/choices")[1])["saved"], [])
        body = {"action": "save", "selection": selection}
        code, raw, _ = self.post(endpoint, body)
        self.assertEqual(code, 200, raw)
        result_id = json.loads(raw)["persistence"]["resultId"]
        self.assertEqual(json.loads(self.post(endpoint, body)[1])["persistence"]["resultId"], result_id)
        self.assertEqual(len(json.loads(self.request("GET", "/api/choices")[1])["saved"]), 1)
        shown = self.finish(self.submit("result/show", {"result_id": result_id}))
        self.assertEqual(shown["result"]["result"]["payload"]["domain"], exported["domain"])
        self.assertEqual(self.post(endpoint, {"action": "save"})[0], 200)
        self.assertEqual(len(json.loads(self.request("GET", "/api/choices")[1])["saved"]), 2)
        self.assertEqual(self.finish(outcome["id"])["result"], result)
        self.assertEqual(json.loads(self.request("GET", "/api/choices")[1])["buildPolicies"]["revision"], 1)
        self.assertEqual(self.post("/api/loadout/item-state", {"itemId": "alternate", "disabled": True})[0], 200)
        self.assertEqual(self.post(url, {})[0], 400)
        self.assertNotEqual(self.post(endpoint, body)[0], 200)

    def test_saved_build_details_and_safe_path_output(self) -> None:
        self.publish_solver_data(self.db)
        self.assertNotIn("save_key", command_registry()["market/radar"].fields)
        original = self.finish(self.submit("loadout/optimize", {"root_item_id": "box", "mode": "pve"}))
        _, raw, _ = self.post(f"/api/jobs/{original['id']}/output", {"action": "save"})
        saved_id = json.loads(raw)["persistence"]["resultId"]
        record = self.finish(self.submit("result/show", {"result_id": saved_id}))
        url = f"/api/jobs/{record['id']}/output"
        self.assertEqual(self.post(url, {"action": "save"})[0], 400)
        for fmt, suffix in (("json", ".json"), ("markdown", ".md")):
            for brief in (True, False):
                data = {"action": fmt, "brief": brief}
                code, raw, _ = self.post(url, data)
                self.assertEqual(code, 200, raw)
                if fmt == "json":
                    doc = json.loads(raw)
                    if brief:
                        self.assertEqual(set(doc["result"]["payload"]["domain"]), {"tree", "storage"})
                        self.assertNotIn("request", doc["result"])
                    else:
                        self.assertEqual(doc, record["result"])
                else:
                    self.assertIn("Box", raw.decode())
                    self.assertEqual("₽" in raw.decode(), not brief)
                target = self.db.parent / f"saved-{brief}{suffix}"
                self.assertEqual(self.post(url, {**data, "target": str(target), "sha256": "stale"})[0], 400)
                self.assertFalse(target.exists())
                request = {**data, "target": str(target), "sha256": hashlib.sha256(raw).hexdigest()}
                self.assertEqual(self.post(url, request)[0], 200)
                self.assertEqual(target.read_bytes(), raw)
                self.assertNotEqual(self.post(url, request)[0], 200)

    def test_running_job_cancellation_uses_cli_rollback_path(self) -> None:
        with DatabaseManager(self.db).locks.session(write=True):
            job_id = self.submit("db/init")
            until = time.monotonic() + 5
            while time.monotonic() < until:
                _, data, _ = self.request("GET", "/api/jobs/" + job_id)
                if json.loads(data)["status"] == "running":
                    break
                time.sleep(0.02)
            self.assertEqual(self.post(f"/api/jobs/{job_id}/cancel", {})[0], 200)
            cancelled = self.finish(job_id)
            self.assertEqual(cancelled["status"], "cancelled", cancelled)
            self.assertEqual(cancelled["error"]["code"], "cancelled")
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main(argv=sys.argv)
