"""Isolate a single CLI invocation and deliver cooperative cancellation."""

from __future__ import annotations

import _thread
import json
import os
import sys
from threading import Event, Thread

from tarkov_optimizer_cli.cli import run


def main() -> int:
    finished = Event()

    def watch_cancel() -> None:
        fd = sys.stdin.fileno()
        if sys.platform == "win32":
            # A blocking CRT read locks fd 0 while NumPy's native module checks
            # the standard streams. Only read after the parent has sent a byte.
            import _winapi
            import msvcrt

            handle = msvcrt.get_osfhandle(fd)
            try:
                while not _winapi.PeekNamedPipe(handle, 1)[0]:
                    if finished.wait(0.05):
                        return
            except BrokenPipeError:
                return
        if os.read(fd, 1) == b"\x03" and not finished.is_set():
            _thread.interrupt_main()

    try:
        Thread(target=watch_cancel, daemon=True).start()
        return run(sys.argv[1:], stdout=sys.stdout, stderr=sys.stderr)
    except KeyboardInterrupt:
        print(
            json.dumps({"error": {"code": "cancelled", "message": "操作已取消。", "details": {}, "retryable": False}}),
            file=sys.stderr,
            flush=True,
        )
        return 5
    finally:
        finished.set()


if __name__ == "__main__":
    raise SystemExit(main())
