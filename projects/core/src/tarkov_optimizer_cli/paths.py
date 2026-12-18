"""Application-owned paths. Legacy paths are never implicit runtime inputs."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# The Windows WebUI and headless CLI own the same existing local store.
# The Linux host always supplies its explicit, read-only release path.
DEFAULT_VAR_DIR = PROJECT_ROOT.parent / "cli" / "var"
DEFAULT_DATABASE = DEFAULT_VAR_DIR / "tarkov_optimizer.db"


def resolve_database_path(value: str | None) -> Path:
    if value is None:
        return DEFAULT_DATABASE
    path = Path(value).expanduser()
    return path.resolve(strict=False)


def lock_path(database: Path) -> Path:
    return database.with_name(database.name + ".locks")
