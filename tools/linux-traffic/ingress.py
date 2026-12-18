"""Independent HTTP reverse proxy with bounded, metadata-only traffic counters."""

import argparse
import asyncio
import json
import os
import ssl
from pathlib import Path

import aiohttp
from aiohttp import web
from yarl import URL

from usage import ACTION, OUTCOME, STREAMING, Usage

ROOT = Path(__file__).resolve().parent
LIMIT = 12 * 1024**2
REQUEST_HEADERS = ("Accept", "Accept-Encoding", "Content-Type", "If-None-Match", "Origin", "X-Requested-With")
RESPONSE_HEADERS = (
    "Content-Type",
    "Content-Encoding",
    "Content-Security-Policy",
    "Referrer-Policy",
    "X-Content-Type-Options",
    "Vary",
    "ETag",
    "Cache-Control",
    "Retry-After",
)


class Ingress:
    def __init__(self, host, upstream, routes):
        self.host = host
        self.origin = f"http://127.0.0.1:{upstream}"
        self.routes = routes
        self.pending = 0
        self.buffered = 0

    async def lifecycle(self, app):
        # A request may wait for a slot before its own 115-second compute budget starts.
        timeout = aiohttp.ClientTimeout(total=260, connect=5, sock_read=130)
        async with aiohttp.ClientSession(
            timeout=timeout,
            auto_decompress=False,
            cookie_jar=aiohttp.DummyCookieJar(),
            trust_env=False,
            skip_auto_headers={"Accept-Encoding", "User-Agent"},
        ) as session:
            self.session = session
            yield

    def classify(self, request):
        if request.method == "HEAD":
            return "asset"
        path = request.path
        if path in self.routes:
            return self.routes[path]
        if path.startswith(("/js/", "/api/icons/", "/head-art/")) or path.endswith(".css"):
            return "asset"
        return "other"

    async def proxy(self, request):
        if (
            request.host not in {self.host, self.host + ":443"}
            or len(request.headers.getall("Host", [])) != 1
        ):
            raise web.HTTPBadRequest()
        raw = request.raw_path
        if request.method not in {"GET", "HEAD", "POST"} or not raw.startswith("/") or raw.startswith("//"):
            raise web.HTTPNotFound()
        if request.headers.get("Content-Encoding") or request.headers.get("Transfer-Encoding"):
            raise web.HTTPBadRequest()
        if (request.content_length or 0) > LIMIT or request.method != "POST" and request.body_exists:
            raise web.HTTPBadRequest()
        size = request.content_length or 0
        if self.pending >= 64 or size + self.buffered > 32 * 1024**2:
            raise web.HTTPServiceUnavailable()
        request[ACTION] = self.classify(request)
        self.pending += 1
        self.buffered += size
        try:
            async with asyncio.timeout(12):
                data = await request.read() if request.method == "POST" else None
            headers = {k: request.headers[k] for k in REQUEST_HEADERS if k in request.headers}
            headers["Host"] = self.host
            async with self.session.request(
                request.method,
                URL(self.origin + raw, encoded=True),
                data=data,
                headers=headers,
                allow_redirects=False,
            ) as upstream:
                status = upstream.status
                response = web.StreamResponse(
                    status=status,
                    headers={k: upstream.headers[k] for k in RESPONSE_HEADERS if k in upstream.headers},
                )
                request[OUTCOME] = (
                    "ok"
                    if status < 400
                    else "busy"
                    if status == 503
                    else "rejected"
                    if status < 500
                    else "error"
                )
                await response.prepare(request)
                request[STREAMING] = True
                async for block in upstream.content.iter_chunked(64 * 1024):
                    await response.write(block)
                await response.write_eof()
                return response
        except TimeoutError as exc:
            request[OUTCOME] = "timeout"
            raise web.HTTPGatewayTimeout() from exc
        except aiohttp.ClientError as exc:
            request[OUTCOME] = "error"
            raise web.HTTPBadGateway() from exc
        finally:
            self.pending -= 1
            self.buffered -= size


def make_app(host, port, path, routes):
    monitor = Usage(path)
    proxy = Ingress(host, port, routes)
    app = web.Application(
        client_max_size=LIMIT, handler_args={"auto_decompress": False}, middlewares=[monitor.capture]
    )
    app.router.add_route("*", "/{tail:.*}", proxy.proxy)
    app.cleanup_ctx.extend([monitor.lifecycle, proxy.lifecycle])
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--upstream", type=int, required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--routes", type=Path, default=ROOT / "routes.json")
    args = parser.parse_args()
    if args.port == args.upstream:
        parser.error("upstream cannot be the listening port")
    app = make_app(args.host, args.upstream, args.database, json.loads(args.routes.read_bytes()))
    credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(credentials / "fullchain.pem", credentials / "privkey.pem")
    web.run_app(
        app,
        host=args.bind,
        port=args.port,
        ssl_context=tls,
        access_log=None,
        handler_cancellation=True,
        shutdown_timeout=120,
    )


if __name__ == "__main__":
    main()
