"""Single-threaded Linux fork parent. Never read the request or the response here."""

import ctypes
import gc
import json
import os
import select
import signal
import socket
import sys
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .warm_client import MAX_JOBS

MAX_SECONDS = 115
MAX_INPUT = 12 * 1024**2
PR_SET_PDEATHSIG = 1


def bind_lifetime(owner):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) or os.getppid() != owner:
        os._exit(72)


def single_thread():
    if len(os.listdir("/proc/self/task")) != 1:
        raise RuntimeError("fork parent must be single-threaded")


def child(owner, channel, bank, process):
    bind_lifetime(owner)
    signal.alarm(MAX_SECONDS + 2)
    gc.enable()
    os.dup2(channel.fileno(), 1)
    with channel.makefile("rb") as incoming:
        raw = incoming.read(MAX_INPUT + 1)
    if not raw or len(raw) > MAX_INPUT:
        raise ValueError("invalid frame")
    process(json.loads(raw), bank)
    sys.stdout.flush()


@dataclass
class Job:
    pid: int
    descriptor: int
    lease: socket.socket
    deadline: float

    def close_handles(self):
        os.close(self.descriptor)
        self.lease.close()

    def finish(self, exited):
        try:
            if not exited:
                with suppress(ProcessLookupError):
                    os.kill(self.pid, signal.SIGKILL)
            _, status = os.waitpid(self.pid, 0)
            with suppress(OSError):
                self.lease.sendall(b"Y" if exited and status == 0 else b"E" if exited else b"T")
        finally:
            self.close_handles()


def start_job(control, channel, lease, bank, process, timeout, running):
    single_thread()
    owner = os.getpid()
    pid = os.fork()
    if not pid:
        try:
            control.close()
            lease.close()
            # Children must never retain another job's watchdog or delay its EOF.
            for sibling in running.values():
                sibling.close_handles()
            child(owner, channel, bank, process)
        finally:
            # Do not run inherited cleanup/atexit hooks in a request process.
            os._exit(0 if sys.exc_info()[0] is None else 1)
    try:
        return Job(pid, os.pidfd_open(pid), lease, time.monotonic() + timeout)
    except OSError:
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        raise


def main(control, database, preheat, process, timeout=MAX_SECONDS):
    gc.disable()
    bank = preheat()
    gc.collect()
    gc.freeze()
    single_thread()
    if any(
        Path("/proc/self/fd", s).is_symlink() and os.path.realpath("/proc/self/fd/" + s) == str(database)
        for s in os.listdir("/proc/self/fd")
    ):
        raise RuntimeError("open database handle in warm parent")
    control.sendall(b"R")
    running = {}
    try:
        while True:
            watch = [control]
            for job in running.values():
                watch.extend((job.descriptor, job.lease))
            delay = None
            if running:
                delay = max(0, min(j.deadline for j in running.values()) - time.monotonic())
            ready, _, _ = select.select(watch, [], [], delay)
            for job in list(running.values()):
                exited = job.descriptor in ready
                if exited or job.lease in ready or time.monotonic() >= job.deadline:
                    del running[job.pid]
                    job.finish(exited)
            if control not in ready:
                continue
            msg, fds, _, _ = socket.recv_fds(control, 1, 2)
            if not msg:
                return
            if msg != b"F" or len(fds) != 2:
                for fd in fds:
                    os.close(fd)
                raise RuntimeError("invalid control frame")
            with socket.socket(fileno=fds[0]) as channel:
                lease = socket.socket(fileno=fds[1])
                try:
                    if len(running) >= MAX_JOBS:
                        lease.close()
                        continue
                    job = start_job(control, channel, lease, bank, process, timeout, running)
                    running[job.pid] = job
                except OSError:
                    lease.close()
    finally:
        for job in running.values():
            job.finish(False)


def serve(database, preheat, process):
    bind_lifetime(int(sys.argv[3]))
    with socket.socket(fileno=int(sys.argv[2])) as control:
        main(control, database, preheat, process)
