"""Validate the standalone monitor against a minimal loopback upstream."""

import asyncio
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request

import ingress
import redirect
import report
import usage


class Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "access.sqlite3"

    async def test_challenges_and_redirect(self):
        token = self.path.parent / "test_A-b"
        token.write_bytes(b"proof")
        app = redirect.make_redirect("example.test", self.path.parent)
        async with TestClient(TestServer(app), headers={"Host": "example.test"}) as client:
            response = await client.get("/path?a=b%2Fc", allow_redirects=False)
            self.assertEqual(response.status, 308)
            self.assertEqual(response.headers["Location"], "https://example.test/path?a=b/c")
            self.assertEqual(await (await client.get(redirect.PREFIX + token.name)).read(), b"proof")
            for key in ("404", "test_A-b/sub", ".private"):
                self.assertEqual((await client.get(redirect.PREFIX + key)).status, 404)
            self.assertEqual((await client.post("/api/run")).status, 405)
            self.assertEqual((await client.get("/", headers={"Host": "wrong.test"})).status, 400)

    async def test_proxy_stream_and_metadata_only(self):
        secret = b"PRIVATE-SENTINEL"

        async def upstream(request):
            self.assertEqual(await request.read(), secret)
            self.assertEqual(request.headers["Host"], "example.test")
            self.assertNotIn("Cookie", request.headers)
            resp = web.StreamResponse(
                headers={"Cache-Control": "no-store", "Content-Type": "application/x-ndjson"}
            )
            await resp.prepare(request)
            await resp.write(b'{"progress":true}\n')
            await resp.write(secret)
            await resp.write_eof()
            return resp

        app = web.Application()
        app.router.add_post("/run", upstream)
        async with TestServer(app) as src:
            proxy = ingress.make_app("example.test", src.port, self.path, {"/run": "market"})
            with patch.object(usage, "ip_address", return_value=usage.ip_address("192.0.2.1")):
                async with TestClient(TestServer(proxy), headers={"Host": "example.test"}) as client:
                    response = await client.post(
                        "/run?q=PRIVATE-SENTINEL",
                        data=secret,
                        headers={"Cookie": secret.decode(), "X-Forwarded-For": "192.0.2.33"},
                    )
                    self.assertEqual(await response.read(), b'{"progress":true}\n' + secret)
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertEqual((await client.get("/run", headers={"Host": "unknown.test"})).status, 400)
                    self.assertEqual(
                        (await client.post("/run", data=b"x", headers={"Content-Encoding": "gzip"})).status,
                        400,
                    )
                    self.assertEqual((await client.post("/other", data=secret)).status, 404)
        with closing(sqlite3.connect(self.path)) as db:
            stats = report.summarize(db, 24, None, 10, 0)
            self.assertEqual(stats["requests"], 4)
            self.assertEqual(stats["ips"], 1)
            self.assertEqual(stats["actions"]["market"]["ok"], 1)
            self.assertEqual(stats["visitors"][0]["ip"], "192.0.2.1")
            self.assertEqual(
                [r[1] for r in db.execute("pragma table_info(access)")],
                ["ts", "ip", "action", "status", "outcome", "ms"],
            )
        for f in self.path.parent.iterdir():
            self.assertNotIn(secret, f.read_bytes())

    async def test_retention_and_restart(self):
        store = usage.Usage(self.path)
        store.write([(1, "192.0.2.1", "home", 200, "ok", 0)], 0, True)
        second = usage.Usage(self.path)
        second.write([], 0, True)
        for _ in range(8193):
            second.record("192.0.2.3", "private", 404, "private", time.monotonic())
        await second.flush()
        with closing(sqlite3.connect(self.path)) as db:
            data = report.summarize(db, 24, None, 10, 0)
            self.assertEqual(data["dropped_total"], 1)
            self.assertEqual(data["actions"], {"other": {"error": 8192}})
            self.assertTrue(usage.ACTIONS <= set(report.LABELS))

    async def test_interface_deltas_and_counter_reset(self):
        store = usage.Usage(self.path)
        with patch.object(
            store, "counters", side_effect=[{"eth0": (500, 900)}, {"eth0": (800, 1100)}, {"eth0": (2, 1)}]
        ):
            for _ in range(3):
                store.next_sample = 0
                store.write([], 0, True)
        with closing(sqlite3.connect(self.path)) as db:
            net = report.summarize(db, 1, None, 0, 0)["network"]
            self.assertEqual(
                net, [{"interface": "eth0", "samples": 2, "received_bytes": 300, "sent_bytes": 200}]
            )

    async def test_loopback_and_cancel(self):
        store = usage.Usage(self.path)

        async def abort(req):
            req[usage.ACTION] = "solve"
            req[usage.STREAMING] = True
            raise asyncio.CancelledError

        for peer in ("127.0.0.1", "192.0.2.44"):
            req = make_mocked_request("POST", "/run")
            req.transport.get_extra_info.side_effect = None
            req.transport.get_extra_info.return_value = (peer, 12345)
            with self.assertRaises(asyncio.CancelledError):
                await store.capture(req, abort)
        self.assertEqual(len(store.pending), 1)
        self.assertEqual(store.pending[0][1:5], ("192.0.2.44", "solve", 200, "disconnected"))
