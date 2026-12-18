"""Public read-only Linux host. Only server-owned routes can dispatch computation."""

import asyncio
import base64
import gzip
import hashlib
import hmac
import json
import os
import re
import secrets
import zlib
from contextlib import AsyncExitStack, asynccontextmanager, closing, suppress
from pathlib import Path

from aiohttp import web
from tarkov_core.arguments import LOCALES, MODES
from tarkov_core.backend import StreamingBackend, WorkerFailure
from tarkov_core.catalog_api import CatalogViews
from tarkov_core.choices import preset_slots
from tarkov_linux.warm_client import MAX_JOBS, WarmPool
from tarkov_optimizer_cli.errors import AppError

from .admission import MAX_WAITING, Admission
from .assets import BATCH, ICON, IMMUTABLE, IconIndex, assets
from .history import DB_NAME, Archive, iso
from .policy import FIELDS, arguments, bootstrap
from .public_model import CatalogChanged, PublicDatabase, check_database, generation

ROOT = Path(__file__).resolve().parents[2]
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'none'",
}
LIMIT = 12 * 1024**2


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def packed(request, content, mime, *, compressed=False):
    accepts = "gzip" in request.headers.get("Accept-Encoding", "").lower()
    headers = {**HEADERS, "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    if compressed and not accepts:
        content = gzip.decompress(content)
    elif accepts and (compressed or (len(content) > 800 and not mime.startswith("image/"))):
        if not compressed:
            content = gzip.compress(content, compresslevel=3, mtime=0)
        headers["Content-Encoding"] = "gzip"
    headers["ETag"] = '"' + hashlib.sha256(content).hexdigest()[:32] + '"'
    if headers["ETag"] in request.headers.get("If-None-Match", "").split(", "):
        return web.Response(status=304, headers=headers)
    return web.Response(body=content, headers=headers, content_type=mime)


def response(data, status=200):
    return web.Response(body=encode(data), headers=HEADERS, status=status, content_type="application/json")


def error(status, code, message):
    return response({"error": {"code": code, "message": message}}, status)


class Release(CatalogViews):
    def __init__(self, folder):
        self.folder = folder
        self.db = folder / "catalog.db"
        self.stamp = generation(self.db)
        check_database(self.db, self.stamp)
        self.info = json.loads((folder / "manifest.json").read_bytes())
        self.choices = {lang: (folder / f"choices-{lang}.json.gz").read_bytes() for lang in LOCALES}
        self.key = secrets.token_bytes(32)
        self.pool: StreamingBackend = WarmPool(ROOT, "tarkov_server.worker", folder)

    def catalog_manager(self):
        return PublicDatabase(self.db)

    def seal(self, obj, scope):
        token = base64.b64encode(zlib.compress(encode(obj), level=3)).decode("ascii")
        return [token, hmac.digest(self.key, scope + token.encode(), "sha256").hex()]

    def verify(self, obj, scope):
        if (
            not isinstance(obj, list)
            or len(obj) != 2
            or not all(isinstance(v, str) and v.isascii() for v in obj)
        ):
            raise ValueError("Invalid preview")
        token, mac = obj
        if not hmac.compare_digest(mac, hmac.digest(self.key, scope + token.encode(), "sha256").hex()):
            raise ValueError("Stale preview")
        return json.loads(zlib.decompress(base64.b64decode(token)))

    def status(self):
        return {
            "exists": True,
            "activeItemCount": self.info["count"],
            "activeEconomyGenerations": self.info["generations"],
            "activeCatalogRevision": self.info["revision"],
            "updatedAt": iso(self.info["received"]),
            "upstream": self.info["upstream"],
        }


class LiveProgress:
    """One private progress stream per running job."""

    def __init__(self, token, ticket):
        self.token = token
        self.ticket = ticket
        self.latest = None
        self.sequence = 0

    def publish(self, step):
        self.sequence += 1
        self.latest = {**step, "sequence": self.sequence}
        return self.latest


def progress_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("Invalid progress token")
    return value


class Site:
    def __init__(self, state, icons, host, frontend=ROOT / "frontend"):
        self.state = state.resolve()
        self.icons = IconIndex(icons.resolve())
        self.progress = {}
        self.jobs = Admission()
        self.host = host
        # Private candidates use a loopback SSH tunnel. Public traffic terminates TLS at ingress.
        self.origin = ("http://" if host.startswith("127.0.0.1:") else "https://") + host
        self.static = assets(frontend)
        self.schemas = {
            lang: encode({**bootstrap(lang), "iconVersion": self.icons.version}) for lang in LOCALES
        }
        self.live = None
        self.stack = None

    async def refresh(self, app):
        folder = (self.state / "current").resolve(strict=True)
        if folder.parent != self.state or not re.fullmatch(r"gen-\d{13}", folder.name):
            raise ValueError("Invalid public release path")
        if self.live and self.live.folder == folder:
            return
        async with AsyncExitStack() as stack:
            lease = stack.enter_context((folder / "manifest.json").open("rb"))
            if os.name == "posix":
                import fcntl

                fcntl.flock(lease, fcntl.LOCK_SH)
            release = await asyncio.to_thread(Release, folder)
            await stack.enter_async_context(asynccontextmanager(release.pool.lifecycle)(app))
            # A queued request keeps its validated release through promotion.
            while self.jobs.running:
                await self.jobs.idle.wait()
            old = self.stack
            self.live, self.stack = release, stack.pop_all()
            if old:
                await old.aclose()

    async def watch(self, app):
        while True:
            await asyncio.sleep(10)
            try:
                await self.refresh(app)
            except Exception as exc:
                print("Public data switch deferred:", type(exc).__name__, flush=True)
                await asyncio.sleep(50)

    async def lifecycle(self, app):
        await self.refresh(app)
        watcher = asyncio.create_task(self.watch(app))
        try:
            yield
        finally:
            watcher.cancel()
            with suppress(asyncio.CancelledError):
                await watcher
            await self.stack.aclose()

    def lookup(self, release, path, q, locale):
        if path == "/api/catalog/roots":
            return {"items": release.catalog_roots(locale)}
        if path == "/api/catalog/presets":
            return {"presets": release.presets(q.get("root", ""), locale)}
        if path == "/api/catalog/items":
            return release.item_labels(q.getall("id", []), locale, q.get("revision"))
        mode = q.get("mode", "pve")
        if mode not in MODES:
            raise ValueError()
        if path == "/api/catalog/preset-slots":
            return {"slots": preset_slots(release.catalog_manager(), q.get("root", ""), mode)}
        if path == "/api/market/history":
            key = q.get("item", "")
            days = int(q.get("days", "30"))
            if not ICON.fullmatch(key) or not 1 <= days <= 30:
                raise ValueError()
            with closing(Archive(self.state / DB_NAME, release.info["received"])) as archive:
                return archive.detail(mode, key, days)
        raise KeyError()

    async def get(self, request, release):
        path = request.path
        locale = request.query.get("locale", "zh-CN")
        if locale not in LOCALES:
            raise ValueError()
        if path in self.static:
            reply = packed(request, *self.static[path])
            if re.fullmatch(r"/app-[0-9a-f]{24}\.(js|css)", path):
                reply.headers["Cache-Control"] = IMMUTABLE
            return reply
        if path.startswith(BATCH):
            return self.icons.batch(path, HEADERS)
        if path == "/api/bootstrap":
            return packed(request, self.schemas[locale], "application/json")
        if path == "/api/choices":
            return packed(request, release.choices[locale], "application/json", compressed=True)
        if path == "/api/status":
            return response(release.status())
        if path == "/health":
            return response(
                {
                    "ready": release.pool.ready,
                    "busy": bool(self.jobs.running),
                    "active": len(self.jobs.running),
                    "capacity": MAX_JOBS,
                    "waiting": len(self.jobs.waiting),
                    "queueCapacity": MAX_WAITING,
                    "received": release.info["received"],
                },
                200 if release.pool.ready else 503,
            )
        if path.startswith("/api/icons/") and path.endswith(".webp"):
            key = path[len("/api/icons/") : -5]
            if not ICON.fullmatch(key):
                raise KeyError()
            return packed(request, self.icons.files[key], "image/webp")
        if path not in {
            "/api/catalog/roots",
            "/api/catalog/presets",
            "/api/catalog/items",
            "/api/catalog/preset-slots",
            "/api/market/history",
        }:
            raise KeyError()
        data = await asyncio.to_thread(self.lookup, release, path, request.query, locale)
        return response(data)

    async def handle(self, request):
        if request.host != self.host or len(request.headers.getall("Host", [])) != 1:
            return error(400, "bad_host", "无效的站点地址。")
        release = self.live
        try:
            if generation(release.db) != release.stamp:
                raise CatalogChanged()
            if request.method in ("GET", "HEAD"):
                return await self.get(request, release)
            route = request.raw_path
            command = route.removeprefix("/api/run/")
            preview = route in {"/api/variants", "/api/variants/select"}
            poll = route in ("/api/progress", "/api/queue/cancel")
            if request.method != "POST" or not (
                poll
                or preview
                or (route.startswith("/api/run/") and command in FIELDS and command != "db/status")
            ):
                raise KeyError()
            if (
                request.headers.getall("Origin", []) != [self.origin]
                or request.content_type != "application/json"
                or request.headers.get("Content-Encoding")
                or request.headers.get("X-Requested-With") != "XMLHttpRequest"
            ):
                return error(403, "request_refused", "请从本站页面提交请求。")
            limit = 128 if poll else LIMIT if preview else 65536
            if request.content_length is None or request.content_length > limit:
                return error(413, "too_large", "请求过大。")
            async with asyncio.timeout(10):
                data = json.loads(await request.read())
            if not isinstance(data, dict):
                raise ValueError()
            if poll:
                if set(data) != {"progressId"}:
                    raise ValueError()
                token = progress_id(data["progressId"])
                live = self.progress.get(token)
                if route == "/api/queue/cancel":
                    return response({"cancelled": live is not None and self.jobs.cancel(live.ticket)})
                if live is not None:
                    return response({"progress": live.latest, "queue": self.jobs.snapshot(live.ticket)})
                return response({"progress": None})
            token = progress_id(data.pop("progressId")) if "progressId" in data else None
            if preview:
                if not isinstance(data, dict) or data.keys() - {"seed", "choice"}:
                    raise ValueError()
                if ("choice" in data) != (route == "/api/variants/select"):
                    raise ValueError()
                seed = release.verify(data.get("seed"), b"result:")
                tag = data["seed"][1].encode()
                choice = release.verify(data["choice"], tag) if "choice" in data else None
                payload = {"seed": seed, "choice": choice}
            else:
                arguments(release.db, command, data)
                payload = {"command": command, "body": data}
                tag = None
            raw = encode(payload)
            if len(raw) > LIMIT:
                raise ValueError()
            # Admission and reservation are synchronous on the one event loop.
            if release is not self.live or not release.pool.ready:
                return error(503, "refresh", "服务器正在更新数据。")
            if token and token in self.progress:
                return error(409, "duplicate_progress", "任务标识重复。")
            ticket = self.jobs.admit(
                "variants" if preview else command, (seed["body"] if preview else data).get("args", {})
            )
            if ticket is None:
                return error(503, "capacity_full", "当前服务器负载已满，请稍后再试")
            tracking = LiveProgress(token, ticket) if token else None
            if tracking:
                self.progress[tracking.token] = tracking
            completed = False
            try:
                reply, completed = await stream(request, release, raw, tag, tracking, self.jobs, ticket)
                return reply
            finally:
                if tracking:
                    del self.progress[tracking.token]
                self.jobs.release(ticket, completed)
        except KeyError:
            return error(404, "unavailable", "此操作不可用。")
        except (TypeError, ValueError, OverflowError, RecursionError, AppError, TimeoutError):
            return error(400, "invalid", "请求参数无效或数据已更新，请重新计算。")
        except CatalogChanged:
            return error(503, "refresh", "服务器正在更新数据。")


async def stream(request, release, raw, tag, tracking, jobs, ticket):
    compressed = "gzip" in request.headers.get("Accept-Encoding", "")
    compressor = zlib.compressobj(level=3, wbits=31) if compressed else None
    reply = web.StreamResponse(
        headers={
            **HEADERS,
            "Content-Type": "application/x-ndjson; charset=utf-8",
            "Cache-Control": "no-store, no-transform",
            **({"Content-Encoding": "gzip"} if compressed else {}),
        }
    )
    await reply.prepare(request)

    async def write(data):
        chunk = encode(data) + b"\n"
        if compressor:
            chunk = compressor.compress(chunk) + compressor.flush(zlib.Z_SYNC_FLUSH)
        await reply.write(chunk)

    final = None
    completed = False

    async def receive(line):
        nonlocal final
        obj = json.loads(line)
        if "progress" in obj and final is None:
            if tracking is not None:
                obj["progress"] = tracking.publish(obj["progress"])
            await write(obj)
        elif final is None:
            final = obj
        else:
            raise WorkerFailure("Unexpected trailing response")

    if ticket.started is None:
        while ticket.started is None and not ticket.cancelled:
            ticket.changed.clear()
            await write({"queue": jobs.snapshot(ticket)})
            try:
                await asyncio.wait_for(ticket.changed.wait(), 1)
            except TimeoutError:
                pass
        await write({"queue": jobs.snapshot(ticket)})
        if ticket.cancelled:
            await reply.write_eof(compressor.flush() if compressor else b"")
            return reply, False

    try:
        async with asyncio.timeout(115):
            await release.pool.run(raw, receive)
            if final is None or generation(release.db) != release.stamp:
                raise WorkerFailure("Invalid final state")
            if "seed" in final:
                final["seed"] = release.seal(final["seed"], b"result:")
            if "previews" in final:
                final["previews"] = {k: release.seal(value, tag) for k, value in final["previews"].items()}
            await write(final)
            completed = "error" not in final
    except (WorkerFailure, ValueError, TimeoutError, CatalogChanged, OSError) as exc:
        code = "timeout" if isinstance(exc, TimeoutError) else "worker_failed"
        await write({"error": {"code": code, "message": "计算超时或进程中断，请稍后重试。"}})
    if compressor:
        await reply.write_eof(compressor.flush())
    return reply, completed


def make_app(site):
    app = web.Application(client_max_size=LIMIT, handler_args={"auto_decompress": False})
    app.router.add_route("*", "/{tail:.*}", site.handle)
    app.cleanup_ctx.append(site.lifecycle)
    return app


def main():
    site = Site(Path(os.environ["PUBLIC_STATE"]), Path(os.environ["PUBLIC_ICONS"]), os.environ["PUBLIC_HOST"])
    web.run_app(
        make_app(site),
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "18766")),
        access_log=None,
        handler_cancellation=True,
        shutdown_timeout=120,
    )


if __name__ == "__main__":
    main()
