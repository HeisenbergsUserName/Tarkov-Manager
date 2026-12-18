"""Wire-level tests for streaming, temporary progress and cached icon batches."""

import asyncio
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tarkov_server import assets, server  # noqa: E402


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.images = {}
        for i in range(12):
            k = f"{i:024x}"
            b = b"RIFF0000WEBP" + bytes([i]) * (i + 1)
            self.images[k] = b
            (self.path / (k + ".webp")).write_bytes(b)
        (self.path / "unexpected.webp").write_bytes(b"bad")
        db = self.path / "empty.db"
        db.touch()
        db.chmod(0o444)
        self.addCleanup(db.chmod, 0o600)
        site = server.Site(
            self.path, self.path, "unit.test", Path("../webui/src/tarkov_optimizer_webui/frontend").resolve()
        )
        self.site = site
        self.pool = SimpleNamespace(ready=True, run=AsyncMock())
        site.live = SimpleNamespace(db=db, stamp=server.generation(db), pool=self.pool)
        app = web.Application(handler_args={"auto_decompress": False})
        app.router.add_route("*", "/{tail:.*}", site.handle)
        self.client = TestClient(
            TestServer(app),
            headers={
                "Host": "unit.test",
                "Origin": "https://unit.test",
                "X-Requested-With": "XMLHttpRequest",
            },
        )
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_aggregate_assets_keep_order_and_invalidate(self):
        html = await (await self.client.get("/")).text()
        self.assertIn('as="fetch" href="/api/choices?locale=zh-CN"', html)
        paths = re.findall(r"(/app-[0-9a-f]{24}\.(?:js|css))", html)
        self.assertEqual(len(paths), 2)
        for path in paths:
            reply = await self.client.get(path)
            self.assertIn("immutable", reply.headers["Cache-Control"])
            payload = await reply.read()
            self.assertIn(server.hashlib.sha256(payload).hexdigest()[:24], path)
            if path.endswith(".js"):
                self.assertLess(
                    payload.index(b"App.ui.iconSource ="), payload.index(b"function presetDialog(")
                )
        self.assertNotIn("immutable", (await self.client.get("/")).headers["Cache-Control"])

    async def test_batch_preserves_webp_and_invalidates_stale_versions(self):
        stamp = (await (await self.client.get("/api/bootstrap")).json())["iconVersion"]
        prefix = assets.BATCH + stamp + "/"
        keys = list(self.images)[:10]
        result = await self.client.get(prefix + ",".join(keys))
        self.assertEqual(result.status, 200)
        self.assertIn("immutable", result.headers["Cache-Control"])
        data = await result.read()
        for k in keys:
            length = int.from_bytes(data[:4], "big")
            single = await (await self.client.get("/api/icons/" + k + ".webp")).read()
            self.assertEqual(data[4 : 4 + length], single)
            self.assertEqual(single, self.images[k])
            data = data[4 + length :]
        self.assertEqual(data, b"")
        (self.path / (keys[0] + ".webp")).write_bytes(self.images[keys[0]] + b"new")
        self.site.icons = assets.IconIndex(self.path)
        self.assertNotEqual(self.site.icons.version, stamp)
        self.assertEqual((await self.client.get(prefix + keys[0])).status, 404)

    async def test_batch_rejects_unbounded_or_unknown_keys(self):
        prefix = assets.BATCH + self.site.icons.version + "/"
        keys = list(self.images)
        for bad in (keys, "unexpected", "bad/key", [keys[0], keys[0]], keys[1::-1], ["a" * 24]):
            url = prefix + (",".join(bad) if isinstance(bad, list) else bad)
            self.assertEqual((await self.client.get(url)).status, 404)
        self.pool.run.assert_not_called()

    async def test_live_status_while_stream_is_open_and_erased_at_completion(self):
        token = "a" * 32
        resume = asyncio.Event()

        async def fake(raw, emit):
            self.assertNotIn(token.encode(), raw)
            await emit(b'{"progress":{"phaseCode":"model"}}')
            await asyncio.wait_for(resume.wait(), 6)
            await emit(b'{"progress":{"phaseCode":"solve"}}')
            await emit(b'{"result":{"test":true}}')

        self.pool.run = fake

        async def poll(t):
            reply = await self.client.post("/api/progress", json={"progressId": t})
            self.assertIn("no-store", reply.headers["Cache-Control"])
            return (await reply.json())["progress"]

        args = {"mode": "pve", "root_item_id": "sample"}
        reply = await self.client.post("/api/run/loadout/optimize", json={"args": args, "progressId": token})
        self.assertIn("no-transform", reply.headers["Cache-Control"])
        first = json.loads(await asyncio.wait_for(reply.content.readline(), 2))
        self.assertEqual(first["progress"], {"phaseCode": "model", "sequence": 1})
        self.assertIsNone(await poll("b" * 32))
        self.assertEqual(await poll(token), first["progress"])
        resume.set()
        self.assertEqual(json.loads(await reply.content.readline())["progress"]["sequence"], 2)
        self.assertTrue(json.loads(await reply.content.readline())["result"]["test"])
        await reply.read()
        self.assertIsNone(await poll(token))
        self.assertFalse(self.site.progress)

    async def test_five_running_fifo_cancellation_and_progress_isolation(self):
        args = {"mode": "pve", "root_item_id": "sample"}
        gates = [asyncio.Event() for _ in range(8)]
        admitted = []
        path = "/api/run/loadout/optimize"

        async def fake(raw, emit):
            i = len(admitted)
            admitted.append(json.loads(raw)["body"]["args"]["root_item_id"])
            await emit(json.dumps({"progress": {"step": i}}).encode())
            await asyncio.wait_for(gates[i].wait(), 8)
            await emit(b'{"result":{}}')

        self.pool.run = fake

        async def run(i):
            return await self.client.post(
                path, json={"progressId": str(i) * 32, "args": dict(args, root_item_id=str(i))}
            )

        async def cancel(i):
            reply = await self.client.post("/api/queue/cancel", json={"progressId": str(i) * 32})
            return (await reply.json())["cancelled"]

        async def queued(i, position):
            reply = await asyncio.wait_for(run(i), 2)
            replies.append(reply)
            msg = json.loads(await reply.content.readline())["queue"]
            self.assertEqual((msg["position"], msg["state"]), (position, "waiting"))
            self.assertGreater(msg["eta"], 0)
            return reply

        async def promoted(reply):
            while True:
                event = json.loads(await asyncio.wait_for(reply.content.readline(), 2))
                if event.get("queue", {}).get("state") == "running":
                    return

        async def poll(i):
            reply = await self.client.post("/api/progress", json={"progressId": str(i) * 32})
            return (await reply.json())["progress"]

        replies = []
        try:
            replies.append(await run(0))
            self.assertEqual((await run(0)).status, 409)
            for i in range(1, 5):
                replies.append(await run(i))
            for i, reply in enumerate(replies):
                self.assertEqual(reply.status, 200)
                step = json.loads(await reply.content.readline())["progress"]
                self.assertEqual(step, {"step": i, "sequence": 1})
                self.assertEqual(await poll(i), step)
            first = await queued(5, 1)
            second = await queued(6, 2)
            third = await queued(7, 3)
            rejected = await asyncio.wait_for(run(8), 2)
            self.assertEqual(rejected.status, 503)
            self.assertEqual(
                (await rejected.json())["error"],
                {"code": "capacity_full", "message": "当前服务器负载已满，请稍后再试"},
            )
            self.assertIsNone(await poll(5))
            self.assertEqual(len(admitted), 5)
            self.assertFalse(await cancel(0))
            self.assertTrue(await cancel(6))
            self.assertFalse(await cancel(6))
            self.assertEqual(json.loads(await second.content.readline())["queue"]["state"], "cancelled")
            last = await queued(9, 3)
            gates[2].set()
            await replies[2].read()
            self.assertIsNone(await poll(2))
            await promoted(first)
            self.assertFalse(await cancel(5))
            self.assertEqual(len(self.site.jobs.running), 5)
            gates[3].set()
            await promoted(third)
            gates[4].set()
            await promoted(last)
            await asyncio.wait_for(last.content.readline(), 2)
            self.assertEqual(admitted, list("01234579"))
            self.assertEqual((await poll(0))["step"], 0)
        finally:
            for gate in gates:
                gate.set()
            for reply in replies:
                await reply.read()
        self.assertFalse(self.site.jobs.running)
        self.assertFalse(self.site.jobs.waiting)
        self.assertTrue(self.site.jobs.idle.is_set())
        self.assertFalse(self.site.progress)
        self.pool.ready = False
        self.assertEqual((await (await run(6)).json())["error"]["code"], "refresh")

    async def test_lookup_never_executes_and_errors_release_progress(self):
        for body in ({}, {"progressId": "x"}, {"progressId": "1" * 32, "extra": True}):
            reply = await self.client.post("/api/progress", json=body)
            self.assertEqual(reply.status, 400)
        self.pool.run.assert_not_called()
        self.pool.run.side_effect = server.WorkerFailure()
        reply = await self.client.post(
            "/api/run/loadout/preset", json={"progressId": "1" * 32, "args": {"mode": "pvp"}}
        )
        self.assertEqual(json.loads(await reply.read())["error"]["code"], "worker_failed")
        self.assertFalse(self.site.progress)
        self.assertTrue(self.site.jobs.idle.is_set())
