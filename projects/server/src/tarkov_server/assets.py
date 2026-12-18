"""Public, content-versioned frontend resources and bounded batches of original WebP bytes."""

import hashlib
import mimetypes
import re

from aiohttp import web

ICON = re.compile(r"[0-9a-f]{24}|customdogtags12345678910")
BATCH = "/api/icons/batch/"
MAX_ICONS = 10
IMMUTABLE = "public, max-age=31536000, immutable"


class IconIndex:
    def __init__(self, folder):
        self.files = {}
        stamp = hashlib.sha256()
        for path in sorted(folder.glob("*.webp")):
            key = path.stem
            if (
                not ICON.fullmatch(key)
                or path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > 512000
            ):
                continue
            data = path.read_bytes()
            if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
                continue
            self.files[key] = data
            stamp.update(key.encode("ascii") + b"\0" + hashlib.sha256(data).digest())
        self.version = stamp.hexdigest()[:24]

    def batch(self, path, headers):
        version, divider, names = path.removeprefix(BATCH).partition("/")
        keys = names.split(",")
        if (
            not divider
            or version != self.version
            or len(keys) > MAX_ICONS
            or keys != sorted(set(keys))
            or not all(key in self.files for key in keys)
        ):
            raise KeyError()
        # No re-encoding or user-specific response state. Each payload is length-prefixed.
        body = bytearray()
        for key in keys:
            image = self.files[key]
            body.extend(len(image).to_bytes(4, "big"))
            body.extend(image)
        return web.Response(
            body=bytes(body),
            content_type="application/octet-stream",
            headers={**headers, "Cache-Control": IMMUTABLE},
        )


def assets(frontend):
    result = {}
    for path in frontend.rglob("*"):
        if path.suffix not in {".html", ".js", ".css", ".png"} or path.is_symlink() or not path.is_file():
            continue
        name = "/" + path.relative_to(frontend).as_posix()
        result[name] = (path.read_bytes(), mimetypes.guess_type(name)[0] or "application/octet-stream")
    html = result["/index.html"][0].decode("utf8")
    html = html.replace('<html lang="zh-CN">', '<html lang="zh-CN" data-runtime="server">')
    if 'data-runtime="server"' not in html:
        raise RuntimeError("Missing public mode selector")

    def bundle(pattern, ext, template, separator):
        nonlocal html
        matches = list(re.finditer(pattern, html))
        if not matches:
            raise RuntimeError("Missing frontend assets")
        content = separator.join(result["/" + m[1]][0] for m in matches)
        tag = hashlib.sha256(content).hexdigest()[:24]
        path = f"/app-{tag}.{ext}"
        result[path] = (content, "text/javascript" if ext == "js" else "text/css")
        html = re.sub(
            pattern, lambda m: template.format(path) if m.start() == matches[0].start() else "", html
        )

    # The desktop files are independent IIFEs. Preserve their document order and
    # keep stylesheets at the web root so relative artwork URLs still resolve.
    bundle(
        r'<script defer src="(js/[^"]+\.js)"></script>', "js", '<script defer src="{}"></script>', b"\n;\n"
    )
    bundle(r'<link rel="stylesheet" href="([^"/]+\.css)">', "css", '<link rel="stylesheet" href="{}">', b"\n")
    html = html.replace(
        "</head>",
        '<link rel="preload" as="fetch" href="/api/bootstrap" crossorigin>\n'
        '<link rel="preload" as="fetch" href="/api/choices?locale=zh-CN" crossorigin>\n</head>',
    )
    result["/"] = result["/index.html"] = (html.encode("utf8"), "text/html")
    return result
