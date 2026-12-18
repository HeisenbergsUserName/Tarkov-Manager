"""Bounded, session-scoped custody of browser-uploaded files."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path
from threading import RLock
from typing import Protocol, TypeVar
from uuid import uuid4

MAX_UPLOAD = 64 * 1024 * 1024
MAX_UPLOADS = 8
_T = TypeVar("_T")
_FILE_NAME = re.compile(r"[^a-zA-Z0-9_.-]")


class ByteStream(Protocol):
    def read(self, size: int, /) -> bytes: ...


class UploadStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._available: dict[str, Path] = {}
        self._lock = RLock()

    def receive(self, stream: ByteStream, length: int, name: str, manifest_for: str | None) -> dict[str, str]:
        if not 0 < length <= MAX_UPLOAD:
            raise ValueError("Upload size is out of range")
        clean_name = _FILE_NAME.sub("_", name.replace("\\", "/").rsplit("/", 1)[-1])[-100:].lstrip(".")
        if not clean_name:
            clean_name = "upload"
        with self._lock:
            if manifest_for is None:
                if len(self._available) >= MAX_UPLOADS:
                    raise ValueError("Too many unused uploads")
                upload_id = uuid4().hex
                target = self.directory / upload_id / ("data-" + clean_name)
                target.parent.mkdir()
            else:
                upload_id = manifest_for
                main_file = self._available.get(upload_id)
                if main_file is None or not name.endswith(".manifest.json") or length > 128 * 1024:
                    raise ValueError("Invalid backup manifest upload")
                target = main_file.with_name(main_file.name + ".manifest.json")
                if target.exists():
                    raise ValueError("Backup manifest has already been uploaded")
            try:
                with target.open("xb") as output:
                    remaining = length
                    while remaining > 0:
                        data = stream.read(min(remaining, 64 * 1024))
                        if not data:
                            raise ValueError("Incomplete upload")
                        output.write(data)
                        remaining -= len(data)
            except (OSError, ValueError):
                target.unlink(missing_ok=True)
                if manifest_for is None:
                    target.parent.rmdir()
                raise
            if manifest_for is None:
                self._available[upload_id] = target
            return {"uploadId": upload_id, "name": clean_name}

    def submit(
        self,
        build_argv: Callable[[Callable[[str], str]], list[str]],
        enqueue: Callable[[list[str], Callable[[], None]], _T],
    ) -> _T:
        used: dict[str, Path] = {}
        with self._lock:

            def resolve(upload_id: str) -> str:
                path = self._available.get(upload_id)
                if path is None:
                    raise ValueError("Unknown or already used upload")
                used[upload_id] = path
                return str(path)

            argv = build_argv(resolve)

            def finished() -> None:
                for path in used.values():
                    shutil.rmtree(path.parent)

            result = enqueue(argv, finished)
            for upload_id in used:
                del self._available[upload_id]
            return result
