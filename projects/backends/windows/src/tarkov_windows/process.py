"""Run one CLI command without a console, retaining cooperative cancellation."""

import os
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import CancelledError
from contextlib import suppress
from threading import Lock, Thread

from tarkov_core.backend import Command, CommandResult


class WindowsCommand:
    def __init__(self) -> None:
        self._lock = Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._cancelled = False

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            if self._process is not None and self._process.stdin is not None:
                with suppress(OSError, ValueError):
                    self._process.stdin.write(b"\x03")
                    self._process.stdin.flush()

    def run(self, request: Command, emit: Callable[[bytes], None]) -> CommandResult:
        with self._lock:
            if self._cancelled:
                raise CancelledError
            self._process = process = subprocess.Popen(
                [sys.executable, "-u", "-m", "tarkov_windows.worker", *request.argv],
                cwd=request.cwd,
                env={**os.environ, "PYTHONUTF8": "1"},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        try:
            with process:
                assert process.stdout is not None and process.stderr is not None
                stderr = process.stderr

                def read_events() -> None:
                    for line in stderr:
                        emit(line)

                reader = Thread(target=read_events, daemon=True)
                reader.start()
                output = process.stdout.read(request.output_limit + 1)
                if len(output) > request.output_limit:
                    while process.stdout.read(1024 * 1024):
                        pass
                code = process.wait()
                reader.join()
                return CommandResult(code, output)
        finally:
            with self._lock:
                self._process = None
