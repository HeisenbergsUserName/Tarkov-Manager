"""Loopback HTTP server for the local CLI interface."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import socket
import tempfile
import webbrowser
from collections.abc import Mapping, Sequence
from contextlib import suppress
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from tarkov_core.arguments import LOCALES, MODES, command_registry
from tarkov_core.catalog_api import CatalogViews
from tarkov_core.choices import BUILD_COMMANDS, desktop_options, preset_slots, submitted_policies
from tarkov_core.head_choices import head_choices
from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_sell import flea_fee_discount
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_output import render_result, save_result
from tarkov_optimizer_cli.loadout_ports import LoadoutPortError
from tarkov_optimizer_cli.paths import DEFAULT_DATABASE
from tarkov_optimizer_cli.result_export import ResultExportFormat, stage_output_bytes
from tarkov_optimizer_cli.settings import SettingsService
from tarkov_windows.process import WindowsCommand

from .head_audio import audio_options
from .head_protection import protection_options
from .jobs import JobManager, failure
from .uploads import MAX_UPLOAD, UploadStore

MAX_JSON = 1024 * 1024
ICON_DIRECTORY = Path(__file__).resolve().parents[2] / "var" / "item-icons"
DEFAULT_FRONTEND = Path(__file__).with_name("frontend")
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


def desktop_head_options(
    revision: str, digest: str, visible: list[CatalogItemDTO]
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    head = head_choices(visible)
    return head, {
        "headAudio": audio_options(revision, digest),
        "headProtection": protection_options(revision, digest, set(head)),
    }


class WebServer(ThreadingHTTPServer, CatalogViews):
    allow_reuse_address = os.name != "nt"

    def __init__(self, port: int, db: Path, frontend: Path) -> None:
        self.db = db.resolve()
        self.frontend = frontend.resolve()
        self.token = secrets.token_urlsafe(32)
        self.registry = {locale: command_registry(locale) for locale in LOCALES}
        super().__init__(("127.0.0.1", port), Request, bind_and_activate=False)
        self._temporary = tempfile.TemporaryDirectory(prefix="tarkov-webui-")
        self.uploads = UploadStore(Path(self._temporary.name))
        self.jobs = JobManager(Path.cwd(), WindowsCommand)
        self.variant_lock = Lock()
        self.variants: dict[str, object] = {}
        try:
            self.server_bind()
            self.server_activate()
        except OSError:
            self.server_close()
            raise
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def server_close(self) -> None:
        super().server_close()
        self.jobs.close()
        self._temporary.cleanup()

    def bootstrap(self, locale: str) -> dict[str, object]:
        return {
            "apiVersion": 1,
            "csrfToken": self.token,
            "modes": MODES,
            "defaultMode": "pve",
            "locales": LOCALES,
            "feeDiscountPercent": [
                [float(100 * flea_fee_discount(center, skill)) for skill in range(52)] for center in range(4)
            ],
            "commands": {key: command.public() for key, command in self.registry[locale].items()},
        }


class Request(BaseHTTPRequestHandler):
    server: WebServer
    server_version = "TarkovWebUI"
    sys_version = ""
    timeout = 15

    def log_message(self, format: str, *args: object) -> None:
        # Do not persist browsing history, paths, or uploaded names.
        return

    def _send(self, code: HTTPStatus, content: bytes, mime: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "private, max-age=3600" if mime == "image/webp" else "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _json(self, code: HTTPStatus, data: Mapping[str, object]) -> None:
        self._send(
            code, json.dumps(data, ensure_ascii=False, allow_nan=False).encode(), "application/json; charset=utf-8"
        )

    def _reject(self, code: HTTPStatus, name: str, message: str) -> None:
        self._json(code, {"error": failure(name, message)})

    def _host_ok(self) -> bool:
        if self.headers.get_all("Host") == [self.server.host]:
            return True
        self._reject(HTTPStatus.FORBIDDEN, "invalid_host", "请通过服务显示的本机地址打开 WebUI。")
        return False

    def _authorized(self) -> bool:
        origin = self.headers.get_all("Origin")
        tokens = self.headers.get_all("X-CSRF-Token") or []
        if (
            origin == [self.server.origin]
            and len(tokens) == 1
            and hmac.compare_digest(tokens[0].encode(), self.server.token.encode())
        ):
            return True
        self._reject(HTTPStatus.FORBIDDEN, "invalid_origin", "本机页面身份校验失败，请重新载入。")
        return False

    def _get_length(self, mime: str, limit: int) -> int:
        headers = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") or len(headers) != 1 or self.headers.get_content_type() != mime:
            raise ValueError("请求的内容格式无效。")
        length = int(headers[0])
        if not 0 < length <= limit:
            raise ValueError("请求大小超出允许范围。")
        return length

    def _json_body(self) -> dict[str, object]:
        length = self._get_length("application/json", MAX_JSON)
        value = json.loads(self.rfile.read(length))
        if not isinstance(value, dict):
            raise ValueError("需要 JSON 对象。")
        return value

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._host_ok():
            return
        try:
            target = urlsplit(self.path)
            query = parse_qs(target.query)
            locale = query.get("locale", ["zh-CN"])[0]
            if locale not in LOCALES:
                self._reject(HTTPStatus.BAD_REQUEST, "unsupported_locale", "不支持该语言。")
                return
            if target.path == "/api/bootstrap":
                self._json(HTTPStatus.OK, self.server.bootstrap(locale))
            elif match := re.fullmatch(r"/api/icons/([a-zA-Z0-9_-]{1,80}\.webp)", target.path):
                icon = ICON_DIRECTORY / match[1]
                if not icon.is_file() or icon.resolve().parent != ICON_DIRECTORY:
                    raise KeyError(target.path)
                self._send(HTTPStatus.OK, icon.read_bytes(), "image/webp")
            elif target.path == "/api/choices":
                data = desktop_options(
                    self.server.db, locale, icons_dir=ICON_DIRECTORY, head_options=desktop_head_options
                )
                self._json(HTTPStatus.OK, data)
            elif target.path == "/api/catalog/preset-slots":
                self._json(
                    HTTPStatus.OK,
                    {
                        "slots": preset_slots(
                            self.server.catalog_manager(), query.get("root", [""])[0], query.get("mode", ["pve"])[0]
                        )
                    },
                )
            elif target.path == "/api/catalog/roots":
                self._json(HTTPStatus.OK, {"items": self.server.catalog_roots(locale)})
            elif target.path == "/api/catalog/presets":
                self._json(HTTPStatus.OK, {"presets": self.server.presets(query.get("root", [""])[0], locale)})
            elif target.path == "/api/catalog/items":
                revision = query.get("revision", [None])[0]
                self._json(HTTPStatus.OK, self.server.item_labels(query.get("id", []), locale, revision))
            elif target.path.startswith("/api/jobs/"):
                self._json(HTTPStatus.OK, self.server.jobs.get(target.path.removeprefix("/api/jobs/")))
            elif target.path.startswith("/api/"):
                raise KeyError(target.path)
            else:
                self._static(target.path)
        except KeyError:
            self._reject(HTTPStatus.NOT_FOUND, "not_found", "找不到该本机资源。")
        except AppError as error:
            self._json(HTTPStatus.CONFLICT, error.as_dict())
        except ValueError:
            self._reject(HTTPStatus.BAD_REQUEST, "invalid_request", "请求格式无效。")

    def _static(self, request_path: str) -> None:
        relative = unquote(request_path).lstrip("/") or "index.html"
        if "\x00" in relative or "\\" in relative or ":" in relative:
            raise KeyError(relative)
        parts = Path(relative).parts
        if any(part.startswith(".") for part in parts):
            raise KeyError(relative)
        path = (self.server.frontend / relative).resolve()
        if not path.is_relative_to(self.server.frontend) or not path.is_file():
            raise KeyError(relative)
        mime = "text/javascript" if path.suffix == ".js" else mimetypes.guess_type(path.name)[0]
        self._send(HTTPStatus.OK, path.read_bytes(), mime or "application/octet-stream")

    def do_POST(self) -> None:
        if not self._host_ok() or not self._authorized():
            return
        try:
            target = urlsplit(self.path)
            if target.path == "/api/uploads":
                size = self._get_length("application/octet-stream", MAX_UPLOAD)
                query = parse_qs(target.query)
                upload = self.server.uploads.receive(
                    self.rfile, size, query.get("name", ["upload"])[0], query.get("manifestFor", [None])[0]
                )
                self._json(HTTPStatus.CREATED, upload)
                return
            body = self._json_body()
            if target.path == "/api/jobs":
                self._submit(body)
            elif target.path.startswith("/api/jobs/") and target.path.endswith("/output"):
                job_id = target.path.removeprefix("/api/jobs/").removesuffix("/output")
                self._loadout_output(job_id, body)
            elif target.path.startswith("/api/jobs/") and target.path.endswith("/equivalents"):
                job_id = target.path.removeprefix("/api/jobs/").removesuffix("/equivalents")
                selection = body.get("selection", "")
                if not isinstance(selection, str):
                    raise ValueError("请选择有效的替换方案。")
                from tarkov_core.equivalents import compare

                argv, result = self.server.jobs.solved_build(job_id)
                with self.server.variant_lock:
                    response = compare(self.server.db, self.server.variants, job_id, argv, result, selection)
                self._json(HTTPStatus.OK, response)
            elif target.path.startswith("/api/jobs/") and target.path.endswith("/cancel"):
                job_id = target.path.removeprefix("/api/jobs/").removesuffix("/cancel")
                self._json(HTTPStatus.OK, self.server.jobs.cancel(job_id))
            elif target.path == "/api/loadout/item-state":
                key, disabled = body.get("itemId"), body.get("disabled")
                if not isinstance(key, str) or not isinstance(disabled, bool) or not self.server.db.is_file():
                    raise ValueError("请指定有效的物品和禁用状态。")
                service = SettingsService(DatabaseManager(self.server.db))
                self._json(HTTPStatus.OK, service.set_loadout_items((key,), disabled=disabled))
            elif target.path == "/api/shutdown":
                self._json(HTTPStatus.ACCEPTED, {"status": "stopping"})
                Thread(target=self.server.shutdown, daemon=True).start()
            else:
                raise KeyError(target.path)
        except KeyError:
            self._reject(HTTPStatus.NOT_FOUND, "not_found", "找不到该本机命令或任务。")
        except AppError as error:
            self._json(HTTPStatus.CONFLICT, error.as_dict())
        except LoadoutPortError as error:
            self._reject(HTTPStatus.CONFLICT, error.code, "当前结果不完整或已失效，无法保存。")
        except (ValueError, OSError) as error:
            message = str(error) if isinstance(error, ValueError) else "无法读取或写入本机数据。"
            self._reject(HTTPStatus.BAD_REQUEST, "invalid_request", message)
        except RuntimeError:
            self._reject(HTTPStatus.SERVICE_UNAVAILABLE, "job_queue_unavailable", "任务队列繁忙或服务已停止。")

    def _loadout_output(self, job_id: str, body: dict[str, object]) -> None:
        action = body.get("action")
        selection, point = body.get("selection", ""), body.get("point")
        brief = body.get("brief", False)
        target = body.get("target")
        if (
            action not in ("save", "json", "markdown")
            or not isinstance(selection, str)
            or (point is not None and (not isinstance(point, str) or action != "save"))
            or not isinstance(brief, bool)
            or (brief and action == "save")
            or body.keys()
            - {"action", "selection", "point", "savePartial", "allowViolation", "brief", "target", "sha256"}
        ):
            raise ValueError("无效的结果操作。")
        argv, result = self.server.jobs.finished_loadout(job_id)
        saved = result.get("summary")
        if isinstance(saved, dict) and (action == "save" or selection):
            raise ValueError("已保存记录只支持查看或导出。")
        if target is not None and (
            not isinstance(saved, dict) or not isinstance(target, str) or not Path(target).is_absolute()
        ):
            raise ValueError("请为已保存方案指定完整的本机文件路径。")
        if action == "save" and result.get("command") == "sensitivity" and not point:
            raise ValueError("请选择要保存的具体配装方案。")
        db = DatabaseManager(self.server.db)
        if selection:
            if not argv:
                raise ValueError("该任务没有同属性预览。")
            from tarkov_core.equivalents import selected_result

            with self.server.variant_lock:
                result = selected_result(db, self.server.variants, job_id, argv, result, selection)
        if action == "save":
            receipt = save_result(
                db,
                result,
                point=point,
                save_partial=body.get("savePartial") is True,
                allow_violation=body.get("allowViolation") is True,
            )
            self._json(HTTPStatus.OK, receipt)
        else:
            fmt = ResultExportFormat(action)
            data = render_result(db, result, fmt, brief=brief)
            if isinstance(target, str) and isinstance(saved, dict):
                if hashlib.sha256(data).hexdigest() != body.get("sha256"):
                    raise ValueError("详情内容已变化，请重新打开记录后另存。")
                staged = stage_output_bytes(saved["resultId"], data, Path(target), fmt)
                try:
                    export = staged.publish()
                finally:
                    staged.close()
                self._json(HTTPStatus.OK, export.to_dict())
            else:
                self._send(HTTPStatus.OK, data, "application/octet-stream")

    def _submit(self, body: dict[str, object]) -> None:
        key, args, locale = body.get("command"), body.get("args", {}), body.get("locale", "zh-CN")
        if not isinstance(key, str) or not isinstance(args, dict) or locale not in LOCALES:
            raise ValueError("命令、参数或语言无效。")
        assert isinstance(locale, str)
        command = self.server.registry[locale][key]
        if key == "result/list":
            args["module"] = "loadout"
        save = None
        if key in BUILD_COMMANDS:
            args.setdefault("allow_sights", True)
            save = SettingsService(DatabaseManager(self.server.db)).save_build_policies
        job = self.server.uploads.submit(
            lambda resolve: command.argv(self.server.db, args, locale, resolve),
            lambda argv, done: self.server.jobs.submit(
                key,
                argv,
                done,
                save_policies=partial(save, submitted_policies(argv)) if save else None,
            ),
        )
        self._json(HTTPStatus.ACCEPTED, job)


def _open_browser(url: str) -> None:
    with suppress(OSError, webbrowser.Error):
        if webbrowser.open(url):
            return
    print(f"Could not open the default browser. Open {url} manually.", flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start the local Tarkov Optimizer WebUI")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--open-browser", action="store_true", help="Open the local URL in the default browser")
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE, help="Use a non-default SQLite database")
    parser.add_argument("--frontend", type=Path, default=DEFAULT_FRONTEND, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not (args.frontend / "index.html").is_file():
        parser.error("The frontend is missing index.html")
    try:
        server = WebServer(args.port, args.db, args.frontend)
    except OSError as error:
        parser.error(f"Unable to start the local service: {error}")
    with server:
        url = server.origin + "/"
        print(url, flush=True)
        if args.open_browser:
            Thread(target=_open_browser, args=(url + "?launcher=1",), daemon=True).start()
        with suppress(KeyboardInterrupt):
            server.serve_forever()
    return 0
