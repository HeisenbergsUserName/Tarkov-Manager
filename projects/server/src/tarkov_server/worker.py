"""The warm Linux parent loads public facts. A fresh fork processes exactly one request."""

import gc
import json
import sys
import time
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

from tarkov_core.equivalents import MAX_SECONDS, Preview, prepare
from tarkov_optimizer_cli.catalog import CatalogQuery
from tarkov_optimizer_cli.cli import _dispatch_price, _normalize_context_options, build_parser
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_application import LoadoutApplicationError
from tarkov_optimizer_cli.loadout_display import bind_public_stats, markdown_result
from tarkov_optimizer_cli.loadout_execution import ExecutionControl
from tarkov_optimizer_cli.loadout_head_command import dispatch_loadout_head_command
from tarkov_optimizer_cli.loadout_optimize_command import dispatch_loadout_optimize_command
from tarkov_optimizer_cli.loadout_optimize_service import PublicProcurementIndex
from tarkov_optimizer_cli.loadout_ports import LoadoutPortError
from tarkov_optimizer_cli.loadout_preset_command import dispatch_loadout_preset
from tarkov_optimizer_cli.loadout_runtime import create_loadout_runtime
from tarkov_optimizer_cli.loadout_sensitivity_command import execute_loadout_sensitivity_command
from tarkov_optimizer_cli.loadout_sensitivity_service import CURRENT_LOG_PARAMETER
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshotGateway,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.market_command import dispatch_market_command
from tarkov_optimizer_cli.market_service import MarketIntelligenceService

from .history import DB_NAME, MODES, Archive
from .market_windows import MarketRepository, read_windows, source_time
from .policy import arguments, registry
from .public_model import CatalogChanged, PublicDatabase, PublicSnapshot, check_database, generation


@dataclass(frozen=True)
class Bank:
    db: Path
    stamp: tuple
    cutoff: int
    indexes: object
    names: object
    prices: object
    windows: object


def preheat(folder):
    db = folder / "catalog.db"
    manifest = json.loads((folder / "manifest.json").read_bytes())
    stamp = generation(db)
    check_database(db, stamp)
    stats = json.loads((folder / "game_stats.json").read_bytes())
    if stats["revision"] != manifest["revision"]:
        raise CatalogChanged()
    bind_public_stats(stats)
    registry("zh-CN")
    registry("en")
    gateway = FrozenLoadoutSnapshotGateway(PublicDatabase(db))
    indexes = {}
    prices = {}
    with PublicDatabase(db).read_session() as conn:
        names = dict(
            conn.execute(
                "SELECT item_id,name FROM catalog_texts WHERE locale IN ('en','zh-CN') ORDER BY locale"
            )
        )
        for mode in MODES:
            prices[mode] = dict(
                conn.execute(
                    "SELECT item_id,min(unit_price_rub) FROM economy_quotes WHERE mode=? AND unit_price_rub IS NOT NULL GROUP BY item_id",
                    (mode,),
                )
            )
    for mode in MODES:
        selector = SnapshotSelector(mode, SnapshotCapabilityProfile.OPTIMIZATION)
        snapshot = gateway.freeze(selector)
        if (
            snapshot.selector != selector
            or snapshot.context.mode != mode
            or snapshot.context.catalog_revision != manifest["revision"]
            or snapshot.context.economy_generation != manifest["generations"][mode]
        ):
            raise CatalogChanged("Unexpected public snapshot")
        check_database(db, stamp, snapshot)
        indexes[mode] = PublicProcurementIndex(snapshot)
        gc.collect()
    with closing(Archive(folder.parent / DB_NAME, manifest["received"])) as archive:
        if not archive.db.execute("SELECT 1 FROM scans WHERE received=?", (manifest["received"],)).fetchone():
            raise CatalogChanged("Missing archive publication")
    if stamp != generation(db):
        raise CatalogChanged()
    windows = read_windows(folder / "market-windows.json.gz", manifest["received"])
    if any(set(data) != set(names) for data in windows.values()):
        raise CatalogChanged("Incomplete market window index")
    return Bank(db, stamp, manifest["received"], MappingProxyType(indexes), names, prices, windows)


class PublicGateway(FrozenLoadoutSnapshotGateway):
    """Reuse the matching smart-price snapshot, preserving the exact per-request context identity."""

    def __init__(self, db, public):
        super().__init__(db)
        self.public = public
        self.reader = db.history_reader

    def freeze(self, selector):
        base = self.public.index.snapshot
        if (
            selector.mode != base.context.mode
            or selector.profile_id is not None
            or selector.profile_revision_id is not None
            or selector.rules_version != base.context.rules_version
        ):
            raise CatalogChanged("Private or incompatible selector")
        if selector.capability_profile != SnapshotCapabilityProfile.OPTIMIZATION:
            return super().freeze(selector)
        params = dict(selector.parameters)
        if (
            params.keys() - {"priceMode", CURRENT_LOG_PARAMETER}
            or params.get("priceMode", "smart") != "smart"
        ):
            raise CatalogChanged("Unexpected context parameters")
        context = replace(
            base.context, parameters=tuple(sorted((*base.context.parameters, *selector.parameters)))
        )
        evidence = replace(base.economy.evidence, history_reader=self.reader)
        return replace(
            base,
            context=context,
            selector=selector,
            economy=replace(base.economy, context=context, evidence=evidence),
        )

    def assert_current(self, snapshot):
        if (
            snapshot.selector is None
            or self.freeze(snapshot.selector).context_identity != snapshot.context_identity
        ):
            raise CatalogChanged()
        check_database(self.public.path, self.public.stamp, snapshot)


def send(**event):
    print(json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False), flush=True)


class Progress:
    def emit(self, progress):
        send(
            progress={
                "event": "progress",
                "phaseCode": progress.phase.value,
                "message": progress.message,
                "completedUnits": progress.completed_units,
                "totalUnits": progress.total_units,
                "percent": progress.percent,
            }
        )


def calculate(db, command, args, public, bank):
    if command == "data/search":
        return CatalogQuery(db).search(args.query, locale=args.locale, limit=args.limit)
    if command in {"price/route", "price/sell"}:
        return _dispatch_price(db, args, cache_routes=False)
    if command in {"market/radar", "market/price-gap"}:
        # Use the active snapshot as the default end. An explicit user window is always honoured.
        if not args.analysis_end_utc:
            args.analysis_end_utc = source_time(bank.cutoff)
        service = MarketIntelligenceService(MarketRepository(db, bank.windows))
        return dispatch_market_command(args, service)
    progress = Progress()
    if command == "loadout/optimize":
        return dispatch_loadout_optimize_command(args, public.application(), progress_sink=progress)
    runtime = create_loadout_runtime(db, snapshots=PublicGateway(db, public))
    if command == "loadout/head":
        return dispatch_loadout_head_command(args, runtime.application, progress_sink=progress)
    if command == "loadout/preset":
        return dispatch_loadout_preset(
            args, runtime.preset, ExecutionControl.start(args.time_limit_seconds, progress_sink=progress)
        )
    if command == "loadout/sensitivity":
        return execute_loadout_sensitivity_command(
            args, runtime.sensitivity, progress_sink=progress
        ).to_dict()
    raise ValueError("Unknown read operation")


def details(bank, result, view=None):
    domain = (view or result["domain"]).copy()
    if not domain.get("tree") and not domain.get("points"):
        return {}
    if view:
        domain["derivedFromSolutionId"] = True
        storage = dict(domain["storage"])
        storage["procurementBatches"] = [
            dict(quantity=1, sourceKind="route", **batch)
            if "quantity" not in batch and "sourceKind" not in batch
            else batch
            for batch in storage["procurementBatches"]
        ]
        domain["storage"] = storage
    if domain.get("tree") and not domain.get("storage"):
        domain["storage"] = domain["tree"].get("display")
    doc = dict(result, domain=domain)
    if view:
        doc["status"] = "FEASIBLE"
    prices = bank.prices[result["context"]["mode"]]
    return {
        k: markdown_result(doc, bank.names, prices.get, brief=brief)
        for k, brief in (("short", True), ("full", False))
    }


def compare(bank, db, argv, seed, choice, public):
    result = seed["result"]
    model = prepare(db, argv, result, public=public.index if seed["command"] == "loadout/optimize" else None)
    key = ""
    if choice:
        key = choice["key"]
        model.options[key] = Preview(**choice)
    data = model.search(key, time.monotonic() + MAX_SECONDS)
    data["views"] = {k: v.view for k, v in model.options.items() if k not in (model.primary.key, data["key"])}
    previews = {
        k: {"key": k, "selected": v.selected, "cost": v.cost, "view": v.view}
        for k, v in model.options.items()
        if k != model.primary.key
    }
    md = details(bank, result, data["view"]) if data["key"] != model.primary.key else {}
    return {"variants": data, "previews": previews, "markdown": md}


def execute(request, bank):
    if generation(bank.db) != bank.stamp:
        raise CatalogChanged()
    seed = request.get("seed")
    source = seed or request
    name, body = source["command"], source["body"]
    argv = arguments(bank.db, name, body)
    parsed = build_parser().parse_args(argv)
    _normalize_context_options(parsed)
    mode = body.get("args", {}).get("mode", "pve")
    public = PublicSnapshot(bank.db, bank.stamp, bank.indexes[mode])
    db = PublicDatabase(bank.db)
    with closing(Archive(bank.db.parent.parent / DB_NAME, bank.cutoff)) as archive:
        db.history_reader = archive.points
        if seed:
            reply = compare(bank, db, argv, seed, request.get("choice"), public)
        else:
            result = dict(calculate(db, name, parsed, public, bank))
            reply = {"result": result}
            if name in {"loadout/optimize", "loadout/preset", "loadout/sensitivity"}:
                domain = result.get("domain") or {}
                if domain.get("tree") or domain.get("points"):
                    reply["markdown"] = details(bank, result)
                if name != "loadout/sensitivity" and domain.get("storage") and domain.get("solution"):
                    reply["seed"] = {"command": name, "body": body, "result": result}
        public.assert_current(public.index.snapshot)
        return reply


def process(request, bank):
    try:
        response = execute(request, bank)
        send(**response)
    except (AppError, LoadoutApplicationError, LoadoutPortError) as exc:
        code = exc.code
        message = exc.message if isinstance(exc, AppError) else "当前条件无法完成计算，请核对参数或调整时限。"
        send(error={"code": code, "message": message})
    except (ValueError, KeyError, SystemExit):
        send(error={"code": "bad_input", "message": "参数或数据版本不匹配，请核对后重试。"})


if __name__ == "__main__":
    from tarkov_linux.warm_parent import serve

    folder = Path(sys.argv[1]).resolve()
    serve(folder / "catalog.db", lambda: preheat(folder), process)
