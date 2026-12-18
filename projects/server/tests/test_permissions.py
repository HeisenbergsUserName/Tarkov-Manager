"""The public adapter is closed to local paths, saved state and administrative actions."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tarkov_core.arguments import command_registry  # noqa: E402

from tarkov_server import policy, server  # noqa: E402


class Permissions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        db = folder / "empty.db"
        db.touch()
        db.chmod(0o444)
        self.addCleanup(db.chmod, 0o600)
        self.pool = Mock()
        site = server.Site(
            folder,
            folder,
            "unit.test",
            frontend=Path("../webui/src/tarkov_optimizer_webui/frontend").resolve(),
        )
        site.live = SimpleNamespace(db=db, stamp=server.generation(db), pool=self.pool)
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", site.handle)
        self.client = TestClient(
            TestServer(app),
            headers={"Host": "unit.test", "Origin": "https://unit.test", "X-Requested-With": "XMLHttpRequest"},
        )
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_private_controls_stay_in_the_shared_templates(self):
        body = await (await self.client.get("/")).text()
        for fragment in (
            'data-runtime="server"',
            'data-route="results"',
            'data-route="data"',
            'id="btn-shutdown-server"',
        ):
            self.assertIn(fragment, body)
        commands = (await (await self.client.get("/api/bootstrap")).json())["commands"]
        self.assertEqual(set(commands), set(policy.FIELDS))
        for name, schema in commands.items():
            self.assertEqual({f["name"] for f in schema["fields"] if not f["private"]}, policy.FIELDS[name])
        self.assertIn(
            "profile_id", {f["name"] for f in commands["loadout/optimize"]["fields"] if f["private"]}
        )

    async def test_analysis_defaults_are_server_owned(self):
        from tarkov_optimizer_cli.cli import build_parser
        from tarkov_optimizer_cli.loadout_sensitivity_command import plan_sensitivity_command

        command = "loadout/sensitivity"
        for locale in ("zh-CN", "en"):
            spec = policy.bootstrap(locale)["commands"][command]
            fields = {f["name"]: f for f in spec["fields"]}
            for key, value in (("build_mode", "full"), ("axis", "weight")):
                self.assertEqual(fields[key]["default"], value)
                self.assertEqual(fields[key]["choices"], [value])
            for extra in (
                {},
                {"axis": "weight"},
                {"build_mode": "full"},
                {"build_mode": "full", "axis": "weight"},
            ):
                body = {"args": {"root_item_id": "box", "mode": "pve", **extra}, "locale": locale}
                argv = policy.arguments(Path("unused.db"), command, body)
                parsed = build_parser().parse_args(argv)
                self.assertEqual((parsed.build_mode, parsed.axis), ("full", "weight"))
                plan = plan_sensitivity_command(parsed)
                self.assertTrue(plan.request.analysis.recoil_weight_enabled)
                self.assertFalse(plan.request.analysis.budget_enabled)
        self.assertIn("budget_max_rub", policy.FIELDS["loadout/optimize"])
        self.assertIn("preset_id", policy.FIELDS["loadout/preset"])

    async def test_experimental_analysis_never_reaches_worker(self):
        for blocked in (
            {"axis": "budget"},
            {"axis": "both"},
            {"axis": None},
            {"build_mode": "incremental"},
            {"build_mode": "incremental", "axis": "weight", "preset_id": "preset"},
            {"preset_id": "preset"},
            {"budget_max_rub": 0},
            {"budget_boundary_count": 2},
            {"locked_path": ["example"]},
            {"locked_subtree_path": ["example"]},
            {"flea_resale_item_limit": 1},
            {"intelligence_center_level": 1},
            {"hideout_management_level": 1},
        ):
            args = {"mode": "pve", "root_item_id": "box", **blocked}
            response = await self.client.post("/api/run/loadout/sensitivity", json={"args": args})
            self.assertEqual(response.status, 400, blocked)
            await response.read()
            with self.assertRaises(ValueError):
                policy.arguments(Path("unused.db"), "loadout/sensitivity", {"args": args})
        self.pool.run.assert_not_called()

    async def test_no_request_can_invoke_desktop_routes(self):
        blocked = set(command_registry()) - policy.FIELDS.keys()
        actions = [f"run/{k}" for k in blocked | {"loadout/save", "loadout/export", "db/status"}]
        for action in [
            *actions,
            "jobs",
            "jobs/id/output",
            "uploads",
            "loadout/item-state",
            "shutdown",
            "solve",
        ]:
            response = await self.client.post("/api/" + action, json={"args": {}})
            self.assertEqual(response.status, 404, action)
            await response.read()
        self.pool.run.assert_not_called()

    async def test_unknown_and_write_fields_are_rejected_before_fork(self):
        for key in policy.FIELDS.keys() - {"db/status"}:
            for field in policy.PRIVATE_FIELDS | {
                "save_key",
                "db",
                "save",
                "input_file",
                "output",
                "manual_tree_file",
                "source_url",
                "uploadId",
            }:
                response = await self.client.post(
                    "/api/run/" + key, json={"args": {"mode": "pve", field: "denied"}}
                )
                self.assertEqual(response.status, 400, (key, field))
                await response.read()
        self.pool.run.assert_not_called()

    async def test_same_origin_and_no_filesystem_access(self):
        response = await self.client.post(
            "/api/run/data/search", headers={"Origin": "http://unit.test"}, json={"args": {}}
        )
        self.assertEqual(response.status, 403)
        for field in ["Origin", "X-Requested-With"]:
            response = await self.client.post(
                "/api/run/data/search", headers={field: "other"}, json={"args": {"query": "sample"}}
            )
            self.assertEqual(response.status, 403)
        for path in (
            "/catalog.db",
            "/history.sqlite3",
            "/src/tarkov_server/worker.py",
            "/api/shutdown",
            "/api/icons/readme.webp",
        ):
            self.assertEqual((await self.client.get(path)).status, 404)
        self.pool.run.assert_not_called()
