"""Safe explicit export of already-saved immutable application results."""

from __future__ import annotations

import hashlib
import os
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.loadout_presenter import LoadoutResultPresenter
from tarkov_optimizer_cli.result_service import ResultView


class ResultExportFormat(StrEnum):
    JSON = "json"
    MARKDOWN = "markdown"


@dataclass(frozen=True, slots=True)
class ResultExportReceipt:
    result_id: str
    format: ResultExportFormat
    file_name: str
    sha256: str
    byte_count: int

    def to_dict(self) -> dict[str, object]:
        return {
            "resultId": self.result_id,
            "format": self.format,
            "fileName": self.file_name,
            "sha256": self.sha256,
            "byteCount": self.byte_count,
        }


class StagedResultExport:
    """Prepared export that can be published and compensated before DB commit."""

    def __init__(self, temporary: Path, target: Path, receipt: ResultExportReceipt) -> None:
        self._temporary = temporary
        self._target = target
        self._receipt = receipt
        self._published = False

    def publish(self) -> ResultExportReceipt:
        try:
            os.link(self._temporary, self._target)
        except FileExistsError as error:
            raise validation_error("target_exists", "导出目标已经存在；不会覆盖。", file=self._target.name) from error
        except OSError as error:
            raise validation_error("result_export_failed", "结果文件无法安全写入。", file=self._target.name) from error
        self._published = True
        return self._receipt

    def rollback(self) -> None:
        if self._published:
            self._target.unlink(missing_ok=True)
            self._published = False

    def close(self) -> None:
        with suppress(OSError):
            self._temporary.unlink(missing_ok=True)


def stage_result_export(view: ResultView, target: Path, *, output_format: ResultExportFormat) -> StagedResultExport:
    """Render and fsync an export without publishing its final target."""
    if not isinstance(view, ResultView):
        raise validation_error("result_export_view_invalid", "只能导出经过查询服务验证的已保存结果。")
    presentation = LoadoutResultPresenter().present(view)
    text = presentation.json_text if output_format is ResultExportFormat.JSON else presentation.markdown_text
    return stage_output_bytes(view.summary.result_id, text.encode("utf-8"), target, output_format)


def stage_output_bytes(
    identity: str, encoded: bytes, target: Path, output_format: ResultExportFormat
) -> StagedResultExport:
    """Use the same exclusive publication rules for saved and unsaved results."""
    if not isinstance(target, Path):
        raise validation_error("result_export_target_invalid", "导出目标必须是文件路径。")
    if not isinstance(output_format, ResultExportFormat):
        raise validation_error("result_export_format_invalid", "结果导出格式无效。")
    expected_suffix = ".json" if output_format is ResultExportFormat.JSON else ".md"
    if target.suffix.lower() != expected_suffix:
        raise validation_error(
            "result_export_suffix_mismatch",
            f"{output_format.value} 导出目标必须使用 {expected_suffix} 后缀。",
        )
    parent = target.parent
    if not parent.is_dir():
        raise validation_error("result_export_parent_missing", "导出目标的父目录不存在。", file=target.name)
    if target.exists():
        raise validation_error("target_exists", "导出目标已经存在；不会覆盖。", file=target.name)

    temporary: Path | None = None
    try:
        descriptor, raw_temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=parent)
        temporary = Path(raw_temporary)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as error:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise validation_error("result_export_failed", "结果文件无法安全写入。", file=target.name) from error
    if temporary is None:  # pragma: no cover - mkstemp either returns or raises
        raise RuntimeError("export staging did not create a temporary file")
    return StagedResultExport(
        temporary,
        target,
        ResultExportReceipt(
            identity,
            output_format,
            target.name,
            hashlib.sha256(encoded).hexdigest(),
            len(encoded),
        ),
    )


def export_result(view: ResultView, target: Path, *, output_format: ResultExportFormat) -> ResultExportReceipt:
    """Write one complete file without overwriting or exposing a partial target."""
    staged = stage_result_export(view, target, output_format=output_format)
    try:
        return staged.publish()
    finally:
        staged.close()


def verify_result_export(target: Path, receipt: ResultExportReceipt) -> None:
    """Verify an idempotent replay target against its sealed delivery receipt."""
    if not isinstance(target, Path) or not isinstance(receipt, ResultExportReceipt):
        raise validation_error("result_export_receipt_invalid", "导出回执验证输入无效。")
    try:
        if not target.is_file() or target.name != receipt.file_name or target.stat().st_size != receipt.byte_count:
            raise validation_error(
                "loadout_delivery_artifact_conflict",
                "幂等重试的导出文件与已封存回执不一致。",
                file=target.name,
            )
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != receipt.sha256:
            raise validation_error(
                "loadout_delivery_artifact_conflict",
                "幂等重试的导出文件与已封存回执不一致。",
                file=target.name,
            )
    except OSError as error:
        raise validation_error(
            "loadout_delivery_artifact_conflict",
            "幂等重试的导出文件无法验证。",
            file=target.name,
        ) from error


__all__ = [
    "ResultExportFormat",
    "ResultExportReceipt",
    "StagedResultExport",
    "export_result",
    "stage_result_export",
    "verify_result_export",
]
