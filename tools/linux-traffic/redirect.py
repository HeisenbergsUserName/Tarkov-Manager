"""Serve HTTP-01 challenges even if the TLS service cannot start."""

import argparse
import re
from pathlib import Path

from aiohttp import web
from yarl import URL

PREFIX = "/.well-known/acme-challenge/"


def make_redirect(host, root):
    async def handle(request):
        if request.host not in {host, host + ":80"} or len(request.headers.getall("Host", [])) != 1:
            raise web.HTTPBadRequest()
        raw = request.raw_path
        if not raw.startswith("/") or raw.startswith("//"):
            raise web.HTTPBadRequest()
        if request.path.startswith(PREFIX):
            token = request.path[len(PREFIX) :]
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", token):
                raise web.HTTPNotFound()
            path = root / token
            if not path.is_file() or path.is_symlink():
                raise web.HTTPNotFound()
            return web.Response(body=path.read_bytes(), headers={"Cache-Control": "no-store"})
        raise web.HTTPPermanentRedirect(location=URL("https://" + host + raw, encoded=True))

    app = web.Application(handler_args={"auto_decompress": False})
    app.router.add_get("/{tail:.*}", handle)
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--webroot", type=Path, required=True)
    args = parser.parse_args()
    web.run_app(
        make_redirect(args.host, args.webroot / PREFIX.strip("/")), host="0.0.0.0", port=80, access_log=None
    )
