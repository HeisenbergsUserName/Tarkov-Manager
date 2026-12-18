from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.locking import ByteRangeLock, DatabaseLocks


def test_cross_process_reader_blocks_restore_but_not_another_reader(tmp_path: Path) -> None:
    lock_path = tmp_path / "database.lock"
    script = (
        "import sys, time; "
        "from pathlib import Path; "
        "from tarkov_optimizer_cli.locking import DatabaseLocks; "
        "\nwith DatabaseLocks(Path(sys.argv[1])).session():"
        "\n print('locked', flush=True); time.sleep(5)"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(lock_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline().strip() == "locked"
        with DatabaseLocks(lock_path, timeout=0.1).session():
            pass
        with pytest.raises(AppError) as busy, DatabaseLocks(lock_path, timeout=0.1).session(restore=True):
            pass
        assert busy.value.code == "database_busy"
        assert busy.value.exit_code == 5
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_owner_metadata_failure_releases_acquired_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock_path = tmp_path / "database.lock"
    lock = ByteRangeLock(lock_path, "writer", timeout=0.1)

    def fail_metadata() -> None:
        raise OSError("metadata failure")

    monkeypatch.setattr(lock, "_write_owner_metadata", fail_metadata)
    with pytest.raises(OSError, match="metadata failure"):
        lock.__enter__()

    with ByteRangeLock(lock_path, "writer", timeout=0.1):
        pass
