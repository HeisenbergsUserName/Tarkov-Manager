"""Async front end to the isolated fork parent. No task registry or argument cache."""

import asyncio
import os
import socket
import sys
from contextlib import suppress
from pathlib import Path

from tarkov_core.backend import WorkerFailure

MAX_JOBS = 5


class WarmPool:
    def __init__(self, root: Path, parent_module: str, generation: Path):
        self.generation = generation
        self.root = root
        self.parent_module = parent_module
        self.control = None
        self.process = None
        self.monitor = None

    @property
    def ready(self):
        return self.control is not None and self.process.returncode is None

    async def _start(self):
        endpoint, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        endpoint.setblocking(False)
        try:
            with peer:
                self.process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-B",
                    "-u",
                    "-m",
                    self.parent_module,
                    str(self.generation),
                    str(peer.fileno()),
                    str(os.getpid()),
                    cwd=self.root,
                    pass_fds=(peer.fileno(),),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                    env={
                        **os.environ,
                        "OPENBLAS_NUM_THREADS": "1",
                        "OMP_NUM_THREADS": "1",
                        "NUMEXPR_NUM_THREADS": "1",
                        "TARKOV_SOLVER_THREADS": "1",
                    },
                )
            async with asyncio.timeout(90):
                if await asyncio.get_running_loop().sock_recv(endpoint, 1) != b"R":
                    raise WorkerFailure("warmup failed")
            self.control = endpoint
        finally:
            if self.control is not endpoint:
                endpoint.close()
                await self._stop()

    async def _stop(self):
        if self.control is not None:
            self.control.close()
            self.control = None
        proc = self.process
        if proc is not None and proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()

    async def _supervise(self):
        while True:
            await self.process.wait()
            await self._stop()
            while True:
                try:
                    await self._start()
                    break
                except (OSError, WorkerFailure, TimeoutError):
                    await asyncio.sleep(3)

    async def lifecycle(self, app):
        await self._start()
        self.monitor = asyncio.create_task(self._supervise())
        try:
            yield
        finally:
            self.monitor.cancel()
            with suppress(asyncio.CancelledError):
                await self.monitor
            await self._stop()

    async def run(self, payload, emit):
        if not self.ready:
            raise WorkerFailure("warming")
        # One fresh stream for the body and a separate, data-free lease.
        # Closing the lease tells the parent to kill and reap this job only.
        proc = self.process
        loop = asyncio.get_running_loop()
        client, worker = socket.socketpair()
        lease, watch = socket.socketpair()
        lease.setblocking(False)
        writer = None
        sent = finished = False
        try:
            with worker, watch:
                socket.send_fds(self.control, [b"F"], [worker.fileno(), watch.fileno()])
                sent = True
            reader, writer = await asyncio.open_connection(sock=client, limit=96 * 1024**2)
            writer.write(payload)
            await writer.drain()
            writer.write_eof()
            async for line in reader:
                await emit(line)
            status = await loop.sock_recv(lease, 1)
            finished = True
            if status == b"T":
                raise TimeoutError
            if status != b"Y":
                raise WorkerFailure("request process exited")
        finally:
            if writer is not None:
                writer.close()
            else:
                client.close()
            with lease:
                if sent and not finished:
                    with suppress(OSError):
                        lease.shutdown(socket.SHUT_WR)
                        try:
                            await asyncio.wait_for(loop.sock_recv(lease, 1), 3)
                        except TimeoutError:
                            # A stuck parent must not outlive its child lease.
                            if proc.returncode is None:
                                proc.kill()
