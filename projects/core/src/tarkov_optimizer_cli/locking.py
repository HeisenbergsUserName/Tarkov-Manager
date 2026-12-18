"""Cross-process maintenance and writer locks for short-lived CLI processes."""

from __future__ import annotations

import errno
import json
import os
import time
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Literal

from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError

if os.name == "nt":  # pragma: no cover - the opposite branch is platform-specific
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LockFileEx.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_Overlapped),
    ]
    _kernel32.LockFileEx.restype = wintypes.BOOL
    _kernel32.UnlockFileEx.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_Overlapped),
    ]
    _kernel32.UnlockFileEx.restype = wintypes.BOOL
else:  # pragma: no cover - exercised only on POSIX
    import fcntl


LockKind = Literal["maintenance_shared", "maintenance_exclusive", "writer"]


class ByteRangeLock:
    """Lock one byte in a shared lock file.

    Byte 0 is the shared/exclusive maintenance lock and byte 1 is the writer lock.
    """

    def __init__(self, path: Path, kind: LockKind, timeout: float = 5.0) -> None:
        self.path = path
        self.kind = kind
        self.timeout = timeout
        self._file: BinaryIO | None = None
        self._owner_path: Path | None = None
        self._overlapped: _Overlapped | None = None

    @property
    def _offset(self) -> int:
        return 1 if self.kind == "writer" else 0

    @property
    def _shared(self) -> bool:
        return self.kind == "maintenance_shared"

    def __enter__(self) -> ByteRangeLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        handle.seek(0, os.SEEK_END)
        if handle.tell() < 2:
            handle.write(b"\0" * (2 - handle.tell()))
            handle.flush()
        self._file = handle
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self._try_lock()
                break
            except OSError as error:
                if not _is_lock_contention(error) or time.monotonic() >= deadline:
                    handle.close()
                    self._file = None
                    if _is_lock_contention(error):
                        raise AppError(
                            "database_busy",
                            "数据库正在被另一个命令使用。",
                            EXIT_CONFLICT,
                            {"resource": self.kind, "timeoutSeconds": self.timeout},
                        ) from error
                    raise
                time.sleep(0.05)
        try:
            if not self._shared:
                self._write_owner_metadata()
        except Exception:
            # __exit__ is not called when __enter__ fails.  Release the byte
            # range explicitly so a metadata I/O failure cannot strand a lock
            # for the lifetime of this process.
            try:
                self._unlock()
            finally:
                handle.close()
                self._file = None
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc, traceback
        handle = self._file
        if handle is None:
            return
        try:
            if self._owner_path is not None:
                self._owner_path.unlink(missing_ok=True)
            self._unlock()
        finally:
            handle.close()
            self._file = None

    def _try_lock(self) -> None:
        assert self._file is not None
        self._file.seek(self._offset)
        if os.name == "nt":
            overlapped = _Overlapped(Offset=self._offset)
            flags = 0x00000001  # LOCKFILE_FAIL_IMMEDIATELY
            if not self._shared:
                flags |= 0x00000002  # LOCKFILE_EXCLUSIVE_LOCK
            handle = wintypes.HANDLE(msvcrt.get_osfhandle(self._file.fileno()))
            if not _kernel32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
                raise ctypes.WinError(ctypes.get_last_error())
            self._overlapped = overlapped
        else:  # pragma: no cover - exercised only on POSIX
            mode = fcntl.LOCK_SH if self._shared else fcntl.LOCK_EX  # type: ignore[attr-defined]
            fcntl.lockf(  # type: ignore[attr-defined]
                self._file.fileno(),
                mode | fcntl.LOCK_NB,  # type: ignore[attr-defined]
                1,
                self._offset,
            )

    def _unlock(self) -> None:
        assert self._file is not None
        self._file.seek(self._offset)
        if os.name == "nt":
            assert self._overlapped is not None
            handle = wintypes.HANDLE(msvcrt.get_osfhandle(self._file.fileno()))
            if not _kernel32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(self._overlapped)):
                raise ctypes.WinError(ctypes.get_last_error())
            self._overlapped = None
        else:  # pragma: no cover - exercised only on POSIX
            fcntl.lockf(  # type: ignore[attr-defined]
                self._file.fileno(),
                fcntl.LOCK_UN,  # type: ignore[attr-defined]
                1,
                self._offset,
            )

    def _write_owner_metadata(self) -> None:
        suffix = "maintenance" if self.kind == "maintenance_exclusive" else "writer"
        owner_path = self.path.with_name(self.path.name + f".{suffix}.owner.json")
        temp_path = owner_path.with_name(owner_path.name + f".{uuid.uuid4().hex}.tmp")
        payload = {
            "pid": os.getpid(),
            "startedMonotonic": time.monotonic(),
            "nonce": uuid.uuid4().hex,
            "kind": self.kind,
        }
        temp_path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        os.replace(temp_path, owner_path)
        self._owner_path = owner_path


class DatabaseLocks:
    def __init__(self, path: Path, timeout: float = 5.0) -> None:
        self.path = path
        self.timeout = timeout

    @contextmanager
    def session(self, *, write: bool = False, restore: bool = False) -> Iterator[None]:
        if write and restore:
            raise ValueError("restore already has exclusive maintenance access")
        maintenance_kind: LockKind = "maintenance_exclusive" if restore else "maintenance_shared"
        with ExitStack() as stack:
            stack.enter_context(ByteRangeLock(self.path, maintenance_kind, self.timeout))
            if write:
                stack.enter_context(ByteRangeLock(self.path, "writer", self.timeout))
            yield


def _is_lock_contention(error: OSError) -> bool:
    winerror = getattr(error, "winerror", None)
    return error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK} or winerror in {33, 36, 158}
