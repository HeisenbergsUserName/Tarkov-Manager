"""Immutable Market result persistence and explicit, no-overwrite exports."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from tarkov_optimizer_cli.database import DatabaseManager, utc_now
from tarkov_optimizer_cli.errors import data_error, validation_error
from tarkov_optimizer_cli.market_contracts import MarketAnalysis
from tarkov_optimizer_cli.result_repository import PlatformResultDraft, ResultRepository

_REQUIRED_TABLES = frozenset({"market_analyses", "market_analysis_contexts", "platform_results"})


class MarketExportFormat(StrEnum):
    JSON = "json"
    MARKDOWN = "markdown"


@dataclass(frozen=True, slots=True)
class MarketSaveReceipt:
    result_id: str
    analysis_id: str
    replayed: bool

    def to_dict(self) -> dict[str, object]:
        return {"resultId": self.result_id, "analysisId": self.analysis_id, "replayed": self.replayed}


@dataclass(frozen=True, slots=True)
class MarketExportReceipt:
    analysis_id: str
    format: MarketExportFormat
    file_name: str
    sha256: str
    byte_count: int

    def to_dict(self) -> dict[str, object]:
        return {
            "analysisId": self.analysis_id,
            "format": self.format.value,
            "fileName": self.file_name,
            "sha256": self.sha256,
            "byteCount": self.byte_count,
        }


@dataclass(frozen=True, slots=True)
class MarketDeliveryReceipt:
    save: MarketSaveReceipt | None
    exports: tuple[MarketExportReceipt, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "save": None if self.save is None else self.save.to_dict(),
            "exports": [row.to_dict() for row in self.exports],
        }


class MarketResultRepository:
    def __init__(self, database: DatabaseManager) -> None:
        self._database = database

    def save(
        self, analysis: MarketAnalysis, *, idempotency_key: str, created_at: str | None = None
    ) -> MarketSaveReceipt:
        timestamp = created_at or utc_now()
        with self._database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                receipt = self._save(connection, analysis, idempotency_key=idempotency_key, created_at=timestamp)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            return receipt

    def get(self, result_id: str) -> Mapping[str, object] | None:
        checked = _hash(result_id, "result_id")
        with self._database.read_session() as connection:
            _require_tables(connection)
            row = connection.execute(
                "SELECT result_id,analysis_id,payload_json,payload_sha256 FROM market_analyses WHERE result_id=?",
                (checked,),
            ).fetchone()
            if row is None:
                return None
            index = connection.execute(
                "SELECT module,payload_json FROM platform_results WHERE result_id=?",
                (checked,),
            ).fetchone()
        payload = _decode_payload(row["payload_json"], row["payload_sha256"])
        if payload.get("analysisId") != row["analysis_id"] or row["analysis_id"] != checked:
            raise data_error("market_result_corrupt", "Market result identity 不一致。")
        if (
            index is None
            or index["module"] != "market"
            or index["payload_json"] != _canonical({"domainResultId": checked, "kind": "market"})
        ):
            raise data_error("market_result_index_mismatch", "Market result 与通用索引不一致。")
        return cast(Mapping[str, object], payload)

    @staticmethod
    def _save(
        connection: sqlite3.Connection,
        analysis: MarketAnalysis,
        *,
        idempotency_key: str,
        created_at: str,
    ) -> MarketSaveReceipt:
        _require_tables(connection)
        key = _stable(idempotency_key, "idempotency_key")
        timestamp = _stable(created_at, "created_at")
        payload = analysis.to_dict()
        payload_json = _canonical(payload)
        payload_sha = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        result_id = analysis.identity
        existing_key = connection.execute(
            "SELECT result_id,payload_sha256 FROM market_analyses WHERE idempotency_key=?",
            (key,),
        ).fetchone()
        if existing_key is not None:
            if existing_key["result_id"] != result_id or existing_key["payload_sha256"] != payload_sha:
                raise validation_error("market_idempotency_conflict", "Market 保存键已绑定到不同分析。")
            return MarketSaveReceipt(result_id, result_id, True)
        existing_result = connection.execute(
            "SELECT payload_sha256 FROM market_analyses WHERE result_id=?",
            (result_id,),
        ).fetchone()
        if existing_result is not None:
            if existing_result["payload_sha256"] != payload_sha:
                raise data_error("market_result_identity_collision", "Market result identity 发生内容冲突。")
            return MarketSaveReceipt(result_id, result_id, True)
        request_json = _canonical(payload["request"])
        connection.execute(
            "INSERT INTO market_analyses(result_id,analysis_kind,analysis_schema_version,analysis_id,"
            "idempotency_key,request_json,payload_json,payload_sha256,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                result_id,
                analysis.kind,
                analysis.schema_version,
                result_id,
                key,
                request_json,
                payload_json,
                payload_sha,
                timestamp,
            ),
        )
        for ordinal, context in enumerate(analysis.contexts):
            connection.execute(
                "INSERT INTO market_analysis_contexts(result_id,ordinal,mode,catalog_revision_id,"
                "economy_generation_id,profile_revision_id,context_identity) VALUES (?,?,?,?,?,?,?)",
                (
                    result_id,
                    ordinal,
                    context.mode,
                    context.catalog_revision,
                    context.economy_generation,
                    context.profile_revision,
                    context.identity,
                ),
            )
        ResultRepository.publish(
            connection,
            PlatformResultDraft(
                result_id,
                "market",
                analysis.schema_version,
                None,
                {"domainResultId": result_id, "kind": "market"},
                timestamp,
            ),
        )
        return MarketSaveReceipt(result_id, result_id, False)


class _StagedMarketExport:
    def __init__(self, temporary: Path, target: Path, receipt: MarketExportReceipt) -> None:
        self.temporary = temporary
        self.target = target
        self.receipt = receipt
        self.published = False

    def publish(self) -> MarketExportReceipt:
        try:
            os.link(self.temporary, self.target)
        except FileExistsError as error:
            raise validation_error("target_exists", "导出目标已经存在；不会覆盖。", file=self.target.name) from error
        except OSError as error:
            raise validation_error(
                "market_export_failed", "Market 结果无法安全导出。", file=self.target.name
            ) from error
        self.published = True
        return self.receipt

    def rollback(self) -> None:
        if self.published:
            self.target.unlink(missing_ok=True)
            self.published = False

    def close(self) -> None:
        with suppress(OSError):
            self.temporary.unlink(missing_ok=True)


class MarketResultFacade:
    """Coordinate optional save and exports without exposing partial delivery."""

    def __init__(self, database: DatabaseManager) -> None:
        self._database = database

    def deliver(
        self,
        analysis: MarketAnalysis,
        *,
        idempotency_key: str | None = None,
        exports: tuple[tuple[MarketExportFormat, Path], ...] = (),
        created_at: str | None = None,
    ) -> MarketDeliveryReceipt:
        if idempotency_key is None and not exports:
            return MarketDeliveryReceipt(None, ())
        staged = tuple(
            _stage_export(analysis, target, output_format=output_format) for output_format, target in exports
        )
        receipts: list[MarketExportReceipt] = []
        save: MarketSaveReceipt | None = None
        try:
            if idempotency_key is None:
                receipts.extend(row.publish() for row in staged)
            else:
                with self._database.write_session() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    try:
                        save = MarketResultRepository._save(
                            connection,
                            analysis,
                            idempotency_key=idempotency_key,
                            created_at=created_at or utc_now(),
                        )
                        receipts.extend(row.publish() for row in staged)
                        connection.commit()
                    except BaseException:
                        connection.rollback()
                        raise
            return MarketDeliveryReceipt(save, tuple(receipts))
        except BaseException:
            for row in reversed(staged):
                row.rollback()
            raise
        finally:
            for row in staged:
                row.close()


def export_market_analysis(
    analysis: MarketAnalysis,
    target: Path,
    *,
    output_format: MarketExportFormat,
) -> MarketExportReceipt:
    staged = _stage_export(analysis, target, output_format=output_format)
    try:
        return staged.publish()
    finally:
        staged.close()


def _stage_export(
    analysis: MarketAnalysis,
    target: Path,
    *,
    output_format: MarketExportFormat,
) -> _StagedMarketExport:
    if not isinstance(analysis, MarketAnalysis):
        raise validation_error("market_export_analysis_invalid", "只能导出冻结 MarketAnalysis。")
    if not isinstance(target, Path) or not isinstance(output_format, MarketExportFormat):
        raise validation_error("market_export_request_invalid", "Market 导出请求无效。")
    expected = ".json" if output_format is MarketExportFormat.JSON else ".md"
    if target.suffix.lower() != expected:
        raise validation_error("market_export_suffix_mismatch", f"导出目标必须使用 {expected} 后缀。")
    if not target.parent.is_dir():
        raise validation_error("market_export_parent_missing", "导出父目录不存在。", file=target.name)
    if target.exists():
        raise validation_error("target_exists", "导出目标已经存在；不会覆盖。", file=target.name)
    text = _json_text(analysis) if output_format is MarketExportFormat.JSON else _markdown_text(analysis)
    encoded = text.encode("utf-8")
    temporary: Path | None = None
    try:
        descriptor, raw = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        temporary = Path(raw)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as error:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise validation_error("market_export_failed", "Market 结果无法安全导出。", file=target.name) from error
    return _StagedMarketExport(
        temporary,
        target,
        MarketExportReceipt(
            analysis.identity,
            output_format,
            target.name,
            hashlib.sha256(encoded).hexdigest(),
            len(encoded),
        ),
    )


def _json_text(analysis: MarketAnalysis) -> str:
    return json.dumps(analysis.to_dict(), ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def _markdown_text(analysis: MarketAnalysis) -> str:
    payload = analysis.to_dict()
    result = cast(dict[str, object], payload["result"])
    lines = [
        f"# {analysis.kind}",
        "",
        f"- Analysis ID: `{analysis.identity}`",
        f"- Status: `{analysis.status}`",
        f"- Rows: `{result.get('rowCount', 0)}`",
        "",
        "## Frozen result",
        "",
        "```json",
        json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2),
        "```",
        "",
    ]
    return "\n".join(lines)


def _decode_payload(value: object, expected_sha: object) -> dict[str, object]:
    if not isinstance(value, str) or not isinstance(expected_sha, str):
        raise data_error("market_result_corrupt", "Market result payload 已损坏。")
    if hashlib.sha256(value.encode("utf-8")).hexdigest() != expected_sha:
        raise data_error("market_result_corrupt", "Market result seal 不匹配。")
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as error:
        raise data_error("market_result_corrupt", "Market result payload 无法解析。") from error
    if not isinstance(decoded, dict) or _canonical(decoded) != value:
        raise data_error("market_result_corrupt", "Market result payload 不是规范 object。")
    return cast(dict[str, object], decoded)


def _require_tables(connection: sqlite3.Connection) -> None:
    existing = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?,?)",
            tuple(sorted(_REQUIRED_TABLES)),
        )
    }
    missing = sorted(_REQUIRED_TABLES - existing)
    if missing:
        raise data_error("market_schema_incomplete", "Market 模块 migration fragment 尚未注册。", missingTables=missing)


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: object, field: str) -> str:
    checked = _stable(value, field)
    if len(checked) != 64 or any(character not in "0123456789abcdef" for character in checked):
        raise validation_error("market_result_id_invalid", f"{field} 必须是小写 SHA-256。")
    return checked


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise validation_error("market_result_text_invalid", f"{field} 必须是非空且无首尾空格的文本。")
    return value


__all__ = [
    "MarketDeliveryReceipt",
    "MarketExportFormat",
    "MarketExportReceipt",
    "MarketResultFacade",
    "MarketResultRepository",
    "MarketSaveReceipt",
    "export_market_analysis",
]
