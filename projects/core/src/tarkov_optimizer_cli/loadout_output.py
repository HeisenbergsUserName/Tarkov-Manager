"""Explicit actions on a finished calculation. No optimization takes place here."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from dataclasses import replace
from functools import cache
from pathlib import Path
from typing import Any

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.errors import AppError, validation_error
from tarkov_optimizer_cli.loadout_display import brief_result, markdown_result
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    DeliveryCandidate,
    FrozenJsonObject,
    LoadoutPortError,
    PersistenceReceipt,
    RevalidationOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_production import (
    _capacity_limits,
    build_tree_from_records,
    selected_complete_route,
    selected_route,
)
from tarkov_optimizer_cli.loadout_repository import LoadoutResultRepository, SensitivityRunDraft
from tarkov_optimizer_cli.loadout_requests import LoadoutCommand, SaveRequest
from tarkov_optimizer_cli.loadout_result_integration import (
    CanonicalLoadoutPersistenceProjector,
    RevalidatedSensitivitySelection,
    SensitivityResultPersistenceAdapter,
    _batches,
    _context,
    _nodes,
)
from tarkov_optimizer_cli.loadout_sensitivity_command import parse_sensitivity_point
from tarkov_optimizer_cli.loadout_sensitivity_service import _point_record
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshot,
    FrozenLoadoutSnapshotGateway,
    SnapshotCapabilityProfile,
)
from tarkov_optimizer_cli.loadout_validation import validate_loadout_tree
from tarkov_optimizer_cli.result_export import ResultExportFormat, stage_output_bytes
from tarkov_optimizer_cli.result_facade import LoadoutResultFacade

type Document = dict[str, Any]


def register_output_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for action, help_text in (("save", "保存已计算的结果"), ("export", "直接导出已计算的结果")):
        parser = commands.add_parser(action, help=help_text, allow_abbrev=False)
        parser.add_argument("--input", required=True, type=Path, help="求解的 JSON 输出，- 表示标准输入")
        if action == "save":
            parser.add_argument("--point", help="单独保存分析点 AXIS:INDEX")
            parser.add_argument("--save-partial", action="store_true")
            parser.add_argument("--allow-violation-save", action="store_true")
            parser.add_argument("--key", help="可选的幂等键")
        else:
            parser.add_argument("--brief", action="store_true", help="仅导出简要结果")
            parser.add_argument("--output", type=Path, required=True)
            parser.add_argument("--export-format", choices=("json", "markdown"))


def fingerprint(doc: Document) -> str:
    payload = {k: v for k, v in doc.items() if k != "resultDigest"}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def has_result(doc: Document) -> bool:
    domain = doc.get("domain") or {}
    if doc.get("command") == "sensitivity" and not domain.get("tree"):
        return any(r.get("approved") and r.get("pointPayload") for r in domain.get("points", []))
    return (
        doc.get("command") in {"optimize", "preset", "substitute", "reprice", "sensitivity"}
        and doc.get("status") in {"OPTIMAL", "FEASIBLE"}
        and bool(domain.get("tree"))
    )


def _candidate(doc: Document) -> DeliveryCandidate:
    frozen = FrozenJsonObject.from_mapping
    return DeliveryCandidate(
        LoadoutCommand(doc["command"]),
        SolverStatus(doc["status"]),
        frozen(doc["request"]),
        frozen(doc["context"]),
        doc["contextIdentity"],
        frozen(doc["domain"]),
        doc["partial"],
        tuple(doc["incompleteReasons"]),
        doc["elapsedMs"],
        tuple(doc["warnings"]),
        tuple(ApplicationDiagnostic(d["code"], frozen(d["parameters"])) for d in doc["diagnostics"]),
    )


def _current_snapshot(db: DatabaseManager, doc: Document) -> FrozenLoadoutSnapshot:
    context = _context(doc["context"], doc["contextIdentity"])
    selector = doc["request"]["snapshot"]
    snapshot = FrozenLoadoutSnapshotGateway(db).load(
        context.mode,
        capability_profile=SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id=selector.get("profileRevisionId"),
        profile_id=selector.get("profileId"),
        rules_version=context.rules_version,
        parameters=selector.get("parameters", {}),
    )
    if snapshot.context_identity != context.identity:
        raise validation_error("loadout_output_stale", "计算数据或设置已改变，请重新计算后再保存。")
    return snapshot


def _validate_tree(snapshot: FrozenLoadoutSnapshot, domain: Document) -> RevalidationOutcome:
    storage = domain.get("storage")
    if not storage or not storage.get("completeTree") or domain["tree"].get("actualCostRUB") is None:
        raise validation_error("loadout_incomplete_save_unsupported", "当前结果缺少完整的配装或价格，无法保存。")
    summary = domain["tree"]
    nodes = _nodes(storage["nodes"])
    tree = build_tree_from_records(snapshot, summary["rootItemId"], nodes)
    if (
        not validate_loadout_tree(tree, snapshot.catalog.projection).valid
        or tree.solution_id != storage["structureId"]
        or dict(tree.attributes.values) != summary["attributes"]
        or max(summary["actualCostRUB"], 0) != storage["actualCostRUB"]
        or {(n.item_id, n.path_key) for n in nodes} != {(n["itemId"], n["path"]) for n in summary["items"]}
    ):
        raise validation_error("loadout_output_mismatch", "结果与原始配装不一致。")
    solution = domain.get("solution") or {}
    batches = _batches(storage["procurementBatches"])
    referenced = {n.procurement_batch_id for n in nodes if n.procurement_batch_id}
    if referenced != {batch.batch_id for batch in batches} or len(referenced) != len(batches):
        raise validation_error("loadout_output_batches", "配装与采购记录不匹配。")
    usage: Counter[str] = Counter()
    limits = {v.capacity_id: v.maximum_units for v in _capacity_limits(snapshot.economy.graph)}
    for batch in batches:
        evidence: Document = dict(batch.evidence)
        ids = [n.item_id for n in nodes if n.procurement_batch_id == batch.batch_id]
        if not ids or batch.source_kind not in {"route", "default_preset"}:
            raise validation_error("loadout_output_batches", "采购记录缺少对应的配装节点。")
        preset = batch.source_kind == "default_preset"
        item = evidence["presetId"] if preset else ids[0]
        route_id = evidence["directRouteId" if preset else "routeId"]
        projection = snapshot.economy.project_item(item, 1 if preset else batch.quantity)
        route = selected_route(projection.player, route_id)
        if (
            evidence["contextIdentity"] != snapshot.context_identity
            or not route.available
            or not route.complete
            or batch.gross_cost_rub != route.cost_rub
            or len(ids) != batch.quantity
            or (not preset and (batch.recovery_rub or len(set(ids)) != 1))
            or tuple((r["capacityId"], r["units"]) for r in evidence["capacityUsage"]) != route.capacity_usage
        ):
            raise validation_error("loadout_output_route", "无法复验当前方案的采购路线。")
        for source, units in route.capacity_usage:
            usage[source] += units
    total = sum(b.net_cost_rub for b in batches) - solution.get("removedRecoveryNetRUB", 0)
    if (
        total != summary["actualCostRUB"]
        or solution.get("netCostRUB", total) != total
        or any(n > limits.get(source, 0) for source, n in usage.items())
    ):
        raise validation_error("loadout_output_cost", "无法复验当前方案的支出或采购限额。")
    return RevalidationOutcome(True, snapshot.context_identity, ())


def save_result(
    db: DatabaseManager,
    doc: Document,
    *,
    key: str | None = None,
    point: str | None = None,
    save_partial: bool = False,
    allow_violation: bool = False,
) -> dict[str, object]:
    if not has_result(doc):
        raise validation_error("loadout_no_result", "请先完成计算并选择可用的方案。")
    candidate = _candidate(doc)
    facade = LoadoutResultFacade.from_database(db)
    domain = doc["domain"]
    save = SaveRequest(key or fingerprint(doc) + (f":{point}" if point else ""))
    snapshot = _current_snapshot(db, doc)
    if candidate.command is LoadoutCommand.SENSITIVITY:
        if candidate.partial and not save_partial:
            raise validation_error("loadout_partial_save_not_authorized", "部分分析需要明确确认后才能保存。")
        rows = [
            r
            for r in domain["points"]
            if r["approved"]
            and r.get("pointPayload")
            and r["independentlyRevalidated"]
            and (not r.get("performanceOnly") or r.get("selectable"))
        ]
        if not rows:
            raise validation_error("loadout_no_result", "分析中没有可保存的已验证结果。")
        publisher = SensitivityResultPersistenceAdapter(LoadoutResultRepository(db), facade)
        if point is None:
            checked: set[str] = set()
            for row in rows:
                digest = fingerprint(row["pointPayload"])
                if digest not in checked:
                    _validate_tree(snapshot, row["pointPayload"])
                    checked.add(digest)
            points = tuple(_point_record(r) for r in rows)
            draft = SensitivityRunDraft(
                _context(doc["context"], doc["contextIdentity"]),
                doc["request"],
                "partial" if candidate.partial else "complete",
                not candidate.partial and (domain.get("recoilWeightSensitivity") or {}).get("boundariesProven", True),
                points,
            )
            receipt = publisher.save_run(
                draft,
                save_partial=save_partial,
                independently_revalidated_points=tuple((p.axis, p.point_index) for p in points),
            )
        else:
            axis, index = parse_sensitivity_point(point)
            row = next((r for r in rows if r["axis"] == axis and r["pointIndex"] == index and r["selectable"]), None)
            if row is None:
                raise validation_error("loadout_point_invalid", "所选分析点没有可保存的结果。")
            evidence = _validate_tree(snapshot, row["pointPayload"])
            selected = replace(
                candidate,
                domain=FrozenJsonObject.from_mapping(row["pointPayload"]),
                status=SolverStatus(row["status"]),
                elapsed_ms=row["elapsedMs"],
            )
            receipt = publisher.save_selected_solution(
                selected,
                save,
                save_partial=save_partial,
                evidence=RevalidatedSensitivitySelection(_point_record(row), evidence),
            )
    else:
        if point is not None or save_partial:
            raise validation_error("loadout_point_invalid", "仅参数分析支持分析点或部分保存。")
        _validate_tree(snapshot, domain)
        if candidate.status is SolverStatus.FEASIBLE and candidate.incomplete_reasons and not candidate.partial:
            # The selected tree and every price are complete. Preserve limitations
            # of the original search separately from the fixed tree's validity.
            candidate = replace(
                candidate,
                warnings=tuple(sorted({*candidate.warnings, "optimality_not_proven"})),
                domain=FrozenJsonObject.from_mapping(
                    {**domain, "searchLimitations": list(candidate.incomplete_reasons)}
                ),
                incomplete_reasons=(),
            )
        persistence = CanonicalLoadoutPersistenceProjector().project(candidate, save)
        if candidate.command is LoadoutCommand.REPRICE and domain.get("manualTree"):
            over = persistence.budget_max_rub is not None and persistence.actual_cost_rub > persistence.budget_max_rub
            if over and not allow_violation:
                raise validation_error("loadout_over_budget", "超预算手动方案需在保存时指定 --allow-violation-save。")
            if over:
                approved = {**domain, "storage": {**domain["storage"], "allowViolationSave": True}}
                persistence = replace(persistence, domain=approved, allow_violation_save=True)
        opened = facade.save(persistence).result.persistence
        receipt = PersistenceReceipt(True, True, opened.result_id, opened.parent_result_id)
    return {"persistence": receipt.to_dict()}


def render_result(db: DatabaseManager, doc: Document, fmt: ResultExportFormat, *, brief: bool = False) -> bytes:
    # A saved analysis point is a complete individual build. Keep the original
    # result/show envelope for full JSON, including its parent and record IDs.
    if doc.get("summary", {}).get("module") == "loadout":
        record = doc["result"]
        if fmt is ResultExportFormat.JSON:
            payload = {"result": {"payload": brief_result(record["payload"])}} if brief else doc
            return (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
        doc = {
            **record["payload"],
            "request": record["request"],
            "context": record["context"],
            "contextIdentity": record["contextIdentity"],
        }
    if not has_result(doc):
        raise validation_error("loadout_no_result", "当前没有可导出的计算结果。")
    if fmt is ResultExportFormat.JSON:
        payload = brief_result(doc) if brief else {**doc, "resultDigest": fingerprint(doc)}
        return (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    with db.read_session() as con:
        names = dict(
            con.execute(
                "SELECT item_id,name FROM catalog_texts WHERE revision_id=? AND locale IN ('en','zh-CN') "
                "ORDER BY locale",
                (doc["context"]["catalogRevision"],),
            )
        )

    @cache
    def pricing() -> FrozenLoadoutSnapshot | None:
        try:
            return _current_snapshot(db, doc)
        except (AppError, LoadoutPortError):
            # An older result must never inherit a new generation's prices.
            return None

    @cache
    def quote(item: str) -> int | None:
        snapshot = pricing()
        if snapshot is None:
            return None
        try:
            route = selected_complete_route(snapshot.economy.project_item(item, 1).player)
        except (AppError, KeyError, ValueError):
            return None
        return route.cost_rub if route else None

    return markdown_result(doc, names, quote, brief=brief).encode("utf-8")


def dispatch_output(db: DatabaseManager, args: argparse.Namespace) -> dict[str, object]:
    try:
        raw = sys.stdin.read() if str(args.input) == "-" else args.input.read_bytes()
        doc = json.loads(raw)
        if not isinstance(doc, dict) or doc.get("resultDigest") != fingerprint(doc):
            raise validation_error("loadout_output_digest", "请选择未经更改的求解 JSON 结果。")
        if args.loadout_command == "save":
            return save_result(
                db,
                doc,
                key=args.key,
                point=args.point,
                save_partial=args.save_partial,
                allow_violation=args.allow_violation_save,
            )
        fmt = ResultExportFormat(args.export_format or ("markdown" if args.output.suffix.lower() == ".md" else "json"))
        stage = stage_output_bytes(fingerprint(doc), render_result(db, doc, fmt, brief=args.brief), args.output, fmt)
        try:
            return {"export": stage.publish().to_dict()}
        finally:
            stage.close()
    except (ValueError, TypeError, KeyError, AttributeError, OSError, LoadoutPortError) as exc:
        raise validation_error("loadout_output_invalid", "无法处理该结果，请核对输入文件、分析点及保存条件。") from exc
