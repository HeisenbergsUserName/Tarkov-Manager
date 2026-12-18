"""Manage short-lived CLI processes and expose their structured progress."""

from __future__ import annotations

import json
import sqlite3
from collections import deque
from collections.abc import Callable
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock, RLock
from uuid import uuid4

from tarkov_core.backend import Command, CommandBackend
from tarkov_optimizer_cli.errors import AppError

MAX_OUTPUT = 96 * 1024 * 1024
MAX_RETAINED_OUTPUT = 128 * 1024 * 1024
MAX_JOBS = 32
ACTIVE_STATES = {"queued", "running"}
CANCEL_CODES = {"cancelled", "loadout_cancelled"}


def failure(code: str, message: str, *, retryable: bool = False) -> dict[str, object]:
    return {"code": code, "message": message, "details": {}, "retryable": retryable}


@dataclass(slots=True)
class Job:
    id: str
    command: str
    argv: tuple[str, ...] = ()
    status: str = "queued"
    progress: deque[dict[str, object]] = field(default_factory=lambda: deque(maxlen=64))
    result: dict[str, object] | None = None
    error: dict[str, object] | None = None
    exit_code: int | None = None
    cancel_requested: bool = False
    raw_size: int = 0
    execution: CommandBackend | None = None
    save_policies: Callable[[], dict[str, object]] | None = None
    submission: int = 0
    build_policies: dict[str, object] | None = None

    def public(self) -> dict[str, object]:
        return {
            "id": self.id,
            "command": self.command,
            "status": self.status,
            "progress": list(self.progress),
            "result": self.result,
            "error": self.error,
            "exitCode": self.exit_code,
            "cancelRequested": self.cancel_requested,
            **({"buildPolicies": self.build_policies} if self.build_policies is not None else {}),
        }


def _decode(data: bytes) -> dict[str, object] | None:
    try:
        value = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


class JobManager:
    def __init__(self, cwd: Path, backend: Callable[[], CommandBackend], *, max_workers: int = 3) -> None:
        self.cwd = cwd
        self._backend = backend
        self._lock = RLock()
        self._jobs: dict[str, Job] = {}
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="tarkov-webui")
        self._closed = False
        self._policy_lock = Lock()
        self._submitted = 0
        self._last_policy_submission = 0

    def submit(
        self,
        command: str,
        argv: list[str],
        finished: Callable[[], None],
        *,
        save_policies: Callable[[], dict[str, object]] | None = None,
    ) -> dict[str, object]:
        with self._lock:
            self._trim()
            if self._closed or len(self._jobs) >= MAX_JOBS:
                raise RuntimeError("Job queue is full or shutting down")
            job = Job(uuid4().hex, command, tuple(argv) if command in {"loadout/optimize", "loadout/preset"} else ())
            self._submitted += 1
            job.submission = self._submitted
            job.save_policies = save_policies
            self._jobs[job.id] = job
            self._pool.submit(self._run, job, argv, finished)
            return job.public()

    def get(self, job_id: str) -> dict[str, object]:
        with self._lock:
            return self._jobs[job_id].public()

    def solved_build(self, job_id: str) -> tuple[list[str], dict[str, object]]:
        with self._lock:
            job = self._jobs[job_id]
            if not job.argv or job.status != "succeeded" or job.result is None:
                raise ValueError("没有可比较的已完成方案。")
            return list(job.argv), job.result

    def finished_loadout(self, job_id: str) -> tuple[list[str], dict[str, object]]:
        with self._lock:
            job = self._jobs[job_id]
            if job.status != "succeeded" or job.result is None:
                raise ValueError("只有已完成的配装任务可以保存或导出。")
            if job.command == "result/show":
                summary = job.result.get("summary")
                if not isinstance(summary, dict) or summary.get("module") != "loadout":
                    raise ValueError("仅支持已保存的配装方案。")
            elif not job.command.startswith("loadout/"):
                raise ValueError("请选择配装任务。")
            return list(job.argv), job.result

    def cancel(self, job_id: str) -> dict[str, object]:
        with self._lock:
            job = self._jobs[job_id]
            self._request_cancel(job)
            return job.public()

    def _request_cancel(self, job: Job) -> None:
        if job.cancel_requested or job.status not in ACTIVE_STATES:
            return
        job.cancel_requested = True
        if job.execution is not None:
            job.execution.cancel()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for job in self._jobs.values():
                self._request_cancel(job)
        self._pool.shutdown()

    def _trim(self, *, preserve: str | None = None) -> None:
        retained = sum(row.raw_size for row in self._jobs.values())
        for job_id, row in list(self._jobs.items()):
            if len(self._jobs) < MAX_JOBS and retained <= MAX_RETAINED_OUTPUT:
                break
            if job_id != preserve and row.status not in ACTIVE_STATES:
                del self._jobs[job_id]
                retained -= row.raw_size

    def _record_policies(self, job: Job) -> None:
        save, job.save_policies = job.save_policies, None
        if save is None:
            return
        # A slower earlier submission must not overwrite a newer solve.
        # Keep database I/O outside the lock used for polling and cancellation.
        with self._policy_lock:
            if job.submission <= self._last_policy_submission:
                return
            self._last_policy_submission = job.submission
            try:
                saved = save()
            except (AppError, sqlite3.Error, OSError):
                saved = {"failed": True}
        with self._lock:
            job.build_policies = saved

    def _receive(self, job: Job, line: bytes) -> None:
        data = _decode(line)
        if data is None:
            return
        if (
            job.save_policies
            and data.get("event") == "progress"
            and data.get("phaseCode") == "solve"
            # Preset hydration and validation precede the first solver event.
            and (job.command != "loadout/preset" or data.get("message") == "solver.model")
        ):
            self._record_policies(job)
        with self._lock:
            if data.get("event") == "progress":
                job.progress.append(data)
            elif isinstance(error := data.get("error"), dict):
                job.error = error

    def _run(self, job: Job, argv: list[str], finished: Callable[[], None]) -> None:
        try:
            with self._lock:
                if job.cancel_requested:
                    raise CancelledError
                execution = job.execution = self._backend()
                job.status = "running"
            result = execution.run(Command(self.cwd, tuple(argv), MAX_OUTPUT), lambda line: self._receive(job, line))
            code, raw = result.exit_code, result.output
            with self._lock:
                job.exit_code = code
                job.result = _decode(raw) if len(raw) <= MAX_OUTPUT else None
                if job.result is not None and code == 0:
                    job.raw_size = len(raw)
                    job.status = "succeeded"
                elif job.error is not None and job.error.get("code") in CANCEL_CODES:
                    job.status = "cancelled"
                else:
                    job.status = "failed"
                    if len(raw) > MAX_OUTPUT:
                        job.error = failure("result_too_large", "结果超过本机界面容量。请缩小查询或使用导出。")
                    elif job.error is None:
                        job.error = failure("worker_no_result", "CLI 未返回结构化结果。")
        except CancelledError:
            with self._lock:
                job.error = failure("cancelled", "操作已在开始前取消。")
                job.status = "cancelled"
                job.exit_code = 5
        except OSError:
            with self._lock:
                job.status = "failed"
                job.error = failure("worker_unavailable", "本机 CLI 进程无法运行。")
        finally:
            with self._lock:
                job.execution = None
                self._trim(preserve=job.id)
            finished()
