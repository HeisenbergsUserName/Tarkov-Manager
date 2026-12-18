"""Stable application errors and process exit codes."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

EXIT_SUCCESS = 0
EXIT_VALIDATION = 2
EXIT_DATA_UNAVAILABLE = 3
EXIT_EXTERNAL = 4
EXIT_CONFLICT = 5
EXIT_INTERNAL = 10


@dataclass(slots=True)
class AppError(Exception):
    code: str
    message: str
    exit_code: int
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message

    def as_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.exit_code in {EXIT_EXTERNAL, EXIT_CONFLICT},
                "details": _safe_details(self.details),
            }
        }


def _safe_details(value: Any) -> Any:
    """Keep diagnostics useful without exposing absolute local paths."""
    if isinstance(value, Path):
        return value.name
    if isinstance(value, str):
        windows_path = PureWindowsPath(value)
        posix_path = PurePosixPath(value)
        if windows_path.is_absolute():
            return windows_path.name or "<absolute-path>"
        if posix_path.is_absolute():
            return posix_path.name or "<absolute-path>"
        return value
    if isinstance(value, dict):
        return {str(key): _safe_details(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_details(item) for item in value]
    return value


def validation_error(code: str, message: str, **details: Any) -> AppError:
    return AppError(code, message, EXIT_VALIDATION, details)


def data_error(code: str, message: str, **details: Any) -> AppError:
    return AppError(code, message, EXIT_DATA_UNAVAILABLE, details)
