"""T40-ready argparse/dispatch fragment for ``market`` commands."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from tarkov_optimizer_cli.economy import BARTER_DEPTHS, DEFAULT_BARTER_DEPTH
from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.fee_options import register_fee_levels
from tarkov_optimizer_cli.market_contracts import MarketAnalysis, MarketFilters
from tarkov_optimizer_cli.market_results import MarketExportFormat, MarketResultFacade
from tarkov_optimizer_cli.market_service import MarketIntelligenceService, PriceGapRequest, RadarRequest


def register_market_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> argparse.ArgumentParser:
    """Register the isolated fragment; this module never edits the root parser."""
    market = subparsers.add_parser("market", help="Market Intelligence", allow_abbrev=False)
    commands = market.add_subparsers(dest="market_command", required=True)

    radar = commands.add_parser("radar", help="读取单模式已发布市场快照与历史", allow_abbrev=False)
    radar.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    _history_options(radar)
    _gap_options(radar)
    _filter_options(radar)
    radar.add_argument(
        "--sort",
        dest="sort_by",
        choices=("price", "offer_count", "confidence", "item_id"),
        default="price",
    )
    _profile_options(radar)
    _delivery_options(radar)

    gap = commands.add_parser("price-gap", help="双出口差价分析", allow_abbrev=False)
    gap.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    _gap_options(gap)
    _window_options(gap)
    _filter_options(gap)
    _profile_options(gap)
    _delivery_options(gap)
    return market


def dispatch_market_command(
    args: argparse.Namespace,
    service: MarketIntelligenceService,
    *,
    results: MarketResultFacade | None = None,
) -> dict[str, object]:
    try:
        filters = _filters(args)
        gap = PriceGapRequest(
            args.mode,
            args.view,
            args.quantity,
            args.flea_price_basis,
            args.availability_basis,
            args.source_policy,
            args.max_depth,
            args.intelligence_center_level,
            args.hideout_management_level,
            filters,
            args.profile_revision_id,
            args.profile_id,
            args.sale_price_basis,
            args.history_days,
            args.analysis_end_utc,
        )
        if args.market_command == "radar":
            analysis = service.radar(
                RadarRequest(
                    args.mode,
                    args.basis,
                    args.history_days,
                    args.analysis_end_utc,
                    filters,
                    args.sort_by,
                    args.profile_revision_id,
                    args.profile_id,
                    gap,
                )
            )
        elif args.market_command == "price-gap":
            analysis = service.price_gap(gap)
        else:  # pragma: no cover - argparse restricts the command
            raise ValueError("unknown market command")
        delivery = _deliver(args, analysis, results)
    except ValueError as error:
        raise validation_error("market_arguments_invalid", str(error)) from error
    payload = analysis.to_dict()
    payload["delivery"] = delivery
    return payload


def render_market_result(payload: dict[str, object], output_format: str, *, locale: str = "en") -> str:
    if output_format == "json":
        return json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
    if output_format != "human":
        raise ValueError("output_format must be human or json")
    result = payload.get("result")
    rows = result.get("rowCount", 0) if isinstance(result, dict) else 0
    labels = (
        {"kind": "类型", "status": "状态", "analysisId": "分析 ID", "rows": "行数", "network": "已请求网络"}
        if locale == "zh-CN"
        else {
            "kind": "kind",
            "status": "status",
            "analysisId": "analysisId",
            "rows": "rows",
            "network": "networkRequested",
        }
    )
    return (
        f"{labels['kind']}: {payload.get('kind')}\n"
        f"{labels['status']}: {payload.get('status')}\n"
        f"{labels['analysisId']}: {payload.get('analysisId')}\n"
        f"{labels['rows']}: {rows}\n"
        f"{labels['network']}: false\n"
    )


def _history_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--basis", choices=("last_low", "robust_history", "acquisition_cost"), default="last_low")
    _window_options(parser)


def _gap_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--sale-price-basis", choices=("last_low", "robust_history"), default="last_low")
    parser.add_argument("--view", choices=("quote_resale", "flea_to_trader"), default="quote_resale")
    parser.add_argument("--quantity", type=int, default=1)
    parser.add_argument("--flea-price-basis", choices=("last_low", "avg24h"), default="last_low")
    parser.add_argument("--availability-basis", choices=("player", "theoretical"), default="player")
    parser.add_argument("--source-policy", choices=("mixed", "flea", "trader"), default="mixed")
    parser.add_argument("--max-depth", type=int, choices=BARTER_DEPTHS, default=DEFAULT_BARTER_DEPTH)
    register_fee_levels(parser)


def _window_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--history-days", type=int, choices=(1, 7, 30), default=7)
    parser.add_argument("--analysis-end-utc")


def _filter_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--query", default="")
    parser.add_argument("--category", action="append", default=[], dest="category_ids")
    parser.add_argument("--min-price", type=int, dest="min_price_rub")
    parser.add_argument("--min-offer-count", type=int, default=0)
    parser.add_argument(
        "--min-confidence",
        choices=("very_low", "low", "medium", "high", "very_high", "unavailable"),
        default="very_low",
    )
    parser.add_argument("--flea-state", choices=("any", "available", "no_flea", "missing"), default="any")


def _profile_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--profile", dest="profile_id")
    group.add_argument("--profile-revision", dest="profile_revision_id")


def _delivery_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--save", dest="save_key")
    parser.add_argument("--export-json", type=Path)
    parser.add_argument("--export-markdown", type=Path)


def _filters(args: argparse.Namespace) -> MarketFilters:
    return MarketFilters(
        query=args.query,
        category_ids=tuple(args.category_ids),
        min_price_rub=args.min_price_rub,
        min_offer_count=args.min_offer_count,
        min_confidence=args.min_confidence,
        flea_state=args.flea_state,
    )


def _deliver(
    args: argparse.Namespace,
    analysis: MarketAnalysis,
    facade: MarketResultFacade | None,
) -> dict[str, object]:
    exports: list[tuple[MarketExportFormat, Path]] = []
    if args.export_json is not None:
        exports.append((MarketExportFormat.JSON, args.export_json))
    if args.export_markdown is not None:
        exports.append((MarketExportFormat.MARKDOWN, args.export_markdown))
    if args.save_key is None and not exports:
        return {"save": None, "exports": []}
    if facade is None:
        raise ValueError("Market result delivery adapter is not configured")
    return facade.deliver(analysis, idempotency_key=args.save_key, exports=tuple(exports)).to_dict()


__all__ = ["dispatch_market_command", "register_market_commands", "render_market_result"]
