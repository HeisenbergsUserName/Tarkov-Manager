"""Short-lived command-line interface for the clean-room application."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Never, TextIO, cast
from urllib.parse import urlparse

from tarkov_optimizer_cli import __version__
from tarkov_optimizer_cli.catalog import CatalogQuery
from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy import (
    BARTER_DEPTHS,
    DEFAULT_BARTER_DEPTH,
    RouteCandidate,
    direct_unit_prices,
    resolve_acquisition,
)
from tarkov_optimizer_cli.economy_cache import EconomyRouteCacheRepository, RouteCacheKey
from tarkov_optimizer_cli.economy_evidence import (
    EconomyEvidenceRepository,
    PublishedFeeEvidence,
    catalog_base_prices,
)
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.economy_repository import EconomyRepository
from tarkov_optimizer_cli.economy_sell import (
    TraderSellOffer,
    calculate_flea_profit,
    calculate_trader_profit,
)
from tarkov_optimizer_cli.errors import (
    EXIT_CONFLICT,
    EXIT_DATA_UNAVAILABLE,
    EXIT_EXTERNAL,
    EXIT_INTERNAL,
    EXIT_SUCCESS,
    EXIT_VALIDATION,
    AppError,
    data_error,
    validation_error,
)
from tarkov_optimizer_cli.fee_options import register_fee_levels
from tarkov_optimizer_cli.importer import LegacyImporter
from tarkov_optimizer_cli.loadout_application import LoadoutApplicationError
from tarkov_optimizer_cli.loadout_execution import (
    DEFAULT_TIMEOUT_SECONDS,
    ExecutionControl,
    ProgressSnapshot,
)
from tarkov_optimizer_cli.loadout_head_command import (
    dispatch_loadout_head_command,
    register_loadout_head_command,
)
from tarkov_optimizer_cli.loadout_optimize_command import (
    dispatch_loadout_optimize_command,
    register_loadout_optimize_command,
)
from tarkov_optimizer_cli.loadout_output import dispatch_output, fingerprint, has_result, register_output_commands
from tarkov_optimizer_cli.loadout_ports import LoadoutPortError, PortErrorCategory
from tarkov_optimizer_cli.loadout_preset_command import (
    dispatch_loadout_preset,
    register_loadout_preset_parser,
)
from tarkov_optimizer_cli.loadout_preset_service import IGNORED_SUBTREE_LOCK
from tarkov_optimizer_cli.loadout_repository import LoadoutResultRepository
from tarkov_optimizer_cli.loadout_reprice_command import (
    dispatch_loadout_reprice,
    register_loadout_reprice_parser,
)
from tarkov_optimizer_cli.loadout_runtime import create_loadout_runtime
from tarkov_optimizer_cli.loadout_sensitivity_command import (
    execute_loadout_sensitivity_command,
    register_loadout_sensitivity_parser,
)
from tarkov_optimizer_cli.loadout_substitute_command import (
    dispatch_loadout_substitute,
    register_loadout_substitute_parser,
)
from tarkov_optimizer_cli.market_command import dispatch_market_command, register_market_commands, render_market_result
from tarkov_optimizer_cli.market_repository import PublishedMarketRepository
from tarkov_optimizer_cli.market_results import MarketResultFacade, MarketResultRepository
from tarkov_optimizer_cli.market_service import MarketIntelligenceService
from tarkov_optimizer_cli.market_statistics import aligned_window, sale_unit_price, summarize_history
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION
from tarkov_optimizer_cli.paths import resolve_database_path
from tarkov_optimizer_cli.profiles import ProfileService
from tarkov_optimizer_cli.result_export import ResultExportFormat, export_result
from tarkov_optimizer_cli.result_repository import ResultRepository
from tarkov_optimizer_cli.result_service import ResultQueryService
from tarkov_optimizer_cli.settings import SettingsService


class _ArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> Never:
        del message  # argparse messages can echo absolute user-supplied paths.
        raise validation_error("invalid_arguments", "命令参数无效；请运行 --help 查看用法。")


def build_parser(*, locale: str = "en") -> argparse.ArgumentParser:
    parser = _ArgumentParser(prog="tarkov", description="Tarkov Optimizer clean-room CLI")
    parser.add_argument("--format", choices=("human", "json"), default="human", dest="output_format")
    parser.add_argument("--db", metavar="FILE", help="显式指定 SQLite 数据库（主要用于便携测试）")
    parser.add_argument("--mode", choices=("pve", "pvp", "pvps"), dest="_global_mode")
    parser.add_argument("--locale", choices=("en", "zh-CN"), default="en", dest="_global_locale")
    commands = cast(
        "argparse._SubParsersAction[argparse.ArgumentParser]",
        parser.add_subparsers(dest="command", required=True),
    )

    commands.add_parser("about", help="显示版本、运行方式与能力范围")
    commands.add_parser("doctor", help="只读检查本机环境和数据库状态")

    database = commands.add_parser("db", help="数据库生命周期")
    database_commands = database.add_subparsers(dest="db_command", required=True)
    database_commands.add_parser("init", help="建立数据库并运行待执行迁移")
    database_commands.add_parser("migrate", help="幂等运行数据库迁移")
    database_commands.add_parser("status", help="显示数据库状态")
    backup = database_commands.add_parser("backup", help="生成经过校验的 SQLite 快照")
    backup.add_argument("--output", type=Path, help="新备份文件；现有文件不会覆盖")
    restore = database_commands.add_parser("restore", help="检查或整库恢复备份")
    restore.add_argument("backup", type=Path)
    restore.add_argument("--apply", action="store_true", help="通过 dry-run 后执行恢复")

    data = commands.add_parser("data", help="共享数据与旧资源导入")
    data_commands = data.add_subparsers(dest="data_command", required=True)
    import_legacy = data_commands.add_parser("import-legacy", help="检查或导入明确给出的旧资源目录")
    import_legacy.add_argument("source", type=Path)
    import_legacy.add_argument("--apply", action="store_true", help="通过 dry-run 后原子发布")
    search = data_commands.add_parser("search", help="在当前 Catalog 中按 ID、名称或别名搜索")
    search.add_argument("query")
    search.add_argument("--locale", default="en")
    search.add_argument("--limit", type=int, default=20)
    disable = data_commands.add_parser("disable", help="全局禁用当前 Catalog 中的物品")
    disable.add_argument("item_id")
    enable = data_commands.add_parser("enable", help="取消物品的全局禁用状态")
    enable.add_argument("item_id")
    refresh = data_commands.add_parser("refresh", help="显式发布 Catalog 或单一模式 Economy 数据")
    refresh_commands = refresh.add_subparsers(dest="refresh_domain", required=True)
    refresh_catalog = refresh_commands.add_parser("catalog", help="从显式本地或 HTTPS JSON 输入发布 Catalog")
    catalog_source = refresh_catalog.add_mutually_exclusive_group(required=True)
    catalog_source.add_argument("--input", type=Path, dest="input_file")
    catalog_source.add_argument("--source-url", dest="source_url")
    refresh_economy = refresh_commands.add_parser("economy", help="从显式本地或 HTTPS JSON 输入发布 Economy")
    refresh_economy.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    economy_source = refresh_economy.add_mutually_exclusive_group(required=True)
    economy_source.add_argument("--input", type=Path, dest="input_file")
    economy_source.add_argument("--source-url", dest="source_url")
    data_commands.add_parser("reload", help="只读重新打开当前已发布 Catalog revision")

    profile = commands.add_parser("profile", help="管理按游戏模式隔离的玩家资料")
    profile_commands = profile.add_subparsers(dest="profile_command", required=True)
    profile_commands.add_parser("list", help="列出 profile 的当前 revision")
    profile_show = profile_commands.add_parser("show", help="显示一个 profile 的当前 revision")
    profile_show.add_argument("profile_id")
    profile_show.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    profile_set = profile_commands.add_parser("set", help="创建一个新的不可变 profile revision")
    profile_set.add_argument("profile_id")
    profile_set.add_argument("--name", required=True)
    profile_set.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    profile_set.add_argument("--level", required=True, type=int)
    profile_set.add_argument("--flea-access", action=argparse.BooleanOptionalAction, required=True)
    profile_set.add_argument("--edition", help="游戏版本；省略表示不应用版本限制")
    profile_set.add_argument("--trader", action="append", default=[], metavar="ID=LEVEL")
    profile_set.add_argument("--incomplete-task", action="append", default=[], metavar="TASK_ID")

    price = commands.add_parser("price", help="查询已发布 Economy generation 的价格路线")
    price_commands = price.add_subparsers(dest="price_command", required=True)
    price_route = price_commands.add_parser("route", help="计算物品的完整获得路线")
    price_route.add_argument("item_id")
    price_route.add_argument("--quantity", type=int, default=5)
    price_route.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    price_route.add_argument("--source-policy", choices=("mixed", "flea", "trader"), default="mixed")
    price_route.add_argument("--price-mode", choices=("smart", "composite", "avg24h", "last_low"), default="smart")
    price_route.add_argument("--availability", choices=("theoretical", "player"), default="theoretical")
    price_route.add_argument("--max-depth", type=int, choices=BARTER_DEPTHS, default=DEFAULT_BARTER_DEPTH)
    profile_selector = price_route.add_mutually_exclusive_group()
    profile_selector.add_argument("--profile", dest="profile_id")
    profile_selector.add_argument("--profile-revision", dest="profile_revision_id")
    price_sell = price_commands.add_parser("sell", help="按明确售价假设计算跳蚤/商人出售利润")
    price_sell.add_argument("item_id")
    price_sell.add_argument("--quantity", type=int, default=5)
    price_sell.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    price_sell.add_argument("--source-policy", choices=("mixed", "flea", "trader"), default="mixed")
    price_sell.add_argument("--availability", choices=("theoretical", "player"), default="theoretical")
    price_sell.add_argument("--max-depth", type=int, choices=BARTER_DEPTHS, default=DEFAULT_BARTER_DEPTH)
    sell_profile = price_sell.add_mutually_exclusive_group()
    sell_profile.add_argument("--profile", dest="profile_id")
    sell_profile.add_argument("--profile-revision", dest="profile_revision_id")
    price_sell.add_argument("--base-price", type=int)
    price_sell.add_argument("--flea-sell-price", type=int)
    price_sell.add_argument("--sale-price-basis", choices=("last_low", "robust_history"), default="last_low")
    price_sell.add_argument("--history-days", type=int, choices=(1, 7, 30), default=7)
    price_sell.add_argument("--trader-sell", action="append", default=[], metavar="TRADER_ID=RUB")
    register_fee_levels(price_sell)
    price_sell.add_argument("--price-mode", choices=("smart", "composite", "avg24h", "last_low"), default="smart")
    price_sell.add_argument(
        "--offer-price-mode",
        choices=("per_item", "whole_stack"),
        default="per_item",
    )
    price_sell.add_argument(
        "--require-all",
        action="store_const",
        const="whole_stack",
        dest="offer_price_mode",
        help=argparse.SUPPRESS,
    )
    price_sell.add_argument("--fee-formula-version", type=int, choices=(1,), default=1)

    result = commands.add_parser("result", help="查看已保存的不可变业务结果")
    result_commands = result.add_subparsers(dest="result_command", required=True)
    result_list = result_commands.add_parser("list", help="列出统一结果索引")
    result_list.add_argument("--module", help="只列出指定业务模块")
    result_list.add_argument("--limit", type=int, default=100)
    result_show = result_commands.add_parser("show", help="显示一个已保存结果的完整领域内容")
    result_show.add_argument("result_id")
    result_export = result_commands.add_parser("export", help="将一个已保存结果安全导出为新文件")
    result_export.add_argument("result_id")
    result_export.add_argument("--output", required=True, type=Path)
    result_export.add_argument(
        "--export-format",
        required=True,
        choices=tuple(ResultExportFormat),
        dest="export_format",
        help="导出文件格式；与全局 --format 输出显示格式相互独立",
    )

    loadout = commands.add_parser("loadout", help="运行冻结数据上的配装分析与生命周期操作")
    loadout_commands = loadout.add_subparsers(dest="loadout_command", required=True)
    register_loadout_head_command(loadout_commands)
    register_loadout_optimize_command(loadout_commands)
    preset = register_loadout_preset_parser(loadout_commands)
    reprice = register_loadout_reprice_parser(loadout_commands)
    substitute = register_loadout_substitute_parser(loadout_commands)
    sensitivity = register_loadout_sensitivity_parser(loadout_commands)
    register_output_commands(loadout_commands)
    for parser_fragment in (preset, reprice, substitute):
        parser_fragment.add_argument(
            "--time-limit",
            type=float,
            default=DEFAULT_TIMEOUT_SECONDS,
            dest="time_limit_seconds",
        )
    sensitivity.allow_abbrev = False
    register_market_commands(commands)
    _relax_context_options(parser)
    _localize_parser_help(parser, locale)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    return run(argv, stdout=sys.stdout, stderr=sys.stderr)


def run(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    raw_arguments = list(sys.argv[1:] if argv is None else argv)
    output_format = _requested_output_format(raw_arguments)
    locale = _requested_locale(raw_arguments)
    parser = build_parser(locale=locale)
    try:
        args = parser.parse_args(raw_arguments)
        _normalize_context_options(args)
        output_format = args.output_format
        locale = args.locale
        args._stderr = stderr
        args._output_format = output_format
        result = _dispatch(args)
        if args.command == "loadout" and output_format == "json" and has_result(result):
            result["resultDigest"] = fingerprint(result)
    except KeyboardInterrupt:
        error = AppError("cancelled", "操作已由用户取消；未提交的事务已回滚。", EXIT_CONFLICT)
        _render_error(error, output_format, stderr, locale=locale)
        return error.exit_code
    except AppError as error:
        _render_error(error, output_format, stderr, locale=locale)
        return error.exit_code
    except LoadoutApplicationError as error:
        mapped = _loadout_application_error(error)
        _render_error(mapped, output_format, stderr, locale=locale)
        return mapped.exit_code
    except LoadoutPortError as error:
        mapped = _loadout_port_error(error)
        _render_error(mapped, output_format, stderr, locale=locale)
        return mapped.exit_code
    except Exception as error:  # pragma: no cover - the boundary is exercised with an injected failure
        internal = AppError(
            "internal_error",
            "发生未预期的内部错误。",
            EXIT_INTERNAL,
            {"exceptionType": type(error).__name__},
        )
        _render_error(internal, output_format, stderr, locale=locale)
        return internal.exit_code
    _render_result(result, output_format, stdout, command=args.command, locale=locale)
    return EXIT_SUCCESS


def _requested_output_format(arguments: Sequence[str]) -> str:
    for index, argument in enumerate(arguments):
        if argument == "--format" and index + 1 < len(arguments):
            return "json" if arguments[index + 1] == "json" else "human"
        if argument.startswith("--format="):
            return "json" if argument.removeprefix("--format=") == "json" else "human"
    return "human"


def _requested_locale(arguments: Sequence[str]) -> str:
    for index, argument in enumerate(arguments):
        if argument == "--locale" and index + 1 < len(arguments):
            return "zh-CN" if arguments[index + 1] == "zh-CN" else "en"
        if argument.startswith("--locale="):
            return "zh-CN" if argument.removeprefix("--locale=") == "zh-CN" else "en"
    return "en"


def _relax_context_options(parser: argparse.ArgumentParser) -> None:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                _relax_context_options(child)
            continue
        if "--mode" in action.option_strings and action.dest != "_global_mode":
            parser.set_defaults(_accepts_mode=True, _mode_required=action.required, _mode_default=action.default)
            action.required = False
            action.default = argparse.SUPPRESS
        if "--locale" in action.option_strings and action.dest != "_global_locale":
            parser.set_defaults(_accepts_locale=True, _locale_default=action.default)
            action.default = argparse.SUPPRESS


def _normalize_context_options(args: argparse.Namespace) -> None:
    child_mode = getattr(args, "mode", None)
    global_mode = getattr(args, "_global_mode", None)
    if child_mode is not None and global_mode is not None and child_mode != global_mode:
        raise validation_error("mode_argument_conflict", "全局 --mode 与命令 --mode 不一致。")
    mode = child_mode or global_mode or getattr(args, "_mode_default", None)
    if getattr(args, "_mode_required", False) and mode is None:
        raise validation_error("mode_argument_required", "此命令需要 --mode；可作为全局或命令参数提供。")
    if getattr(args, "_accepts_mode", False) or global_mode is not None:
        args.mode = mode

    child_locale = getattr(args, "locale", None)
    global_locale = getattr(args, "_global_locale", "en")
    if child_locale is not None and child_locale != global_locale and "_global_locale" in vars(args):
        # The root default is not an explicit conflict; an explicit child locale overrides it.
        global_locale = child_locale
    locale = child_locale or global_locale or getattr(args, "_locale_default", "en")
    if locale not in {"en", "zh-CN"}:
        raise validation_error("locale_argument_invalid", "--locale 必须是 en 或 zh-CN。")
    args.locale = locale


_EN_HELP = {
    "显式指定 SQLite 数据库（主要用于便携测试）": (
        "Use an explicit SQLite database path (primarily for portable tests)."
    ),
    "显示版本、运行方式与能力范围": "Show version, interface and capability scope.",
    "只读检查本机环境和数据库状态": "Inspect the local environment and database without writes.",
    "数据库生命周期": "Manage the database lifecycle.",
    "建立数据库并运行待执行迁移": "Create the database and apply pending migrations.",
    "幂等运行数据库迁移": "Apply database migrations idempotently.",
    "显示数据库状态": "Show database status.",
    "生成经过校验的 SQLite 快照": "Create a validated SQLite backup snapshot.",
    "新备份文件；现有文件不会覆盖": "New backup file; existing files are never overwritten.",
    "检查或整库恢复备份": "Validate or restore a complete database backup.",
    "通过 dry-run 后执行恢复": "Restore after a successful dry run.",
    "共享数据与旧资源导入": "Manage shared data and explicit legacy-resource import.",
    "检查或导入明确给出的旧资源目录": "Validate or import an explicitly supplied legacy-resource directory.",
    "通过 dry-run 后原子发布": "Publish atomically after a successful dry run.",
    "在当前 Catalog 中按 ID、名称或别名搜索": "Search the active Catalog by ID, name or alias.",
    "全局禁用当前 Catalog 中的物品": "Globally disable an item in the active Catalog.",
    "取消物品的全局禁用状态": "Remove an item's global disabled state.",
    "显式发布 Catalog 或单一模式 Economy 数据": ("Explicitly publish Catalog data or Economy data for one mode."),
    "从显式本地或 HTTPS JSON 输入发布 Catalog": ("Publish a Catalog from an explicit local or HTTPS JSON input."),
    "从显式本地或 HTTPS JSON 输入发布 Economy": ("Publish Economy data from an explicit local or HTTPS JSON input."),
    "只读重新打开当前已发布 Catalog revision": "Reopen the published Catalog revision without writes.",
    "管理按游戏模式隔离的玩家资料": "Manage game-mode-isolated player profiles.",
    "列出 profile 的当前 revision": "List current profile revisions.",
    "显示一个 profile 的当前 revision": "Show the current revision of a profile.",
    "创建一个新的不可变 profile revision": "Create a new immutable profile revision.",
    "查询已发布 Economy generation 的价格路线": "Query routes from a published Economy generation.",
    "计算物品的完整获得路线": "Compute complete acquisition routes for an item.",
    "按明确售价假设计算跳蚤/商人出售利润": (
        "Calculate flea-market and trader sale profit from explicit price assumptions."
    ),
    "游戏版本；省略表示不应用版本限制": "Game version; omit it to apply no version restriction.",
    "查看已保存的不可变业务结果": "Inspect immutable saved results.",
    "列出统一结果索引": "List the unified result index.",
    "只列出指定业务模块": "Only list the selected business module.",
    "显示一个已保存结果的完整领域内容": "Show the complete domain payload of a saved result.",
    "将一个已保存结果安全导出为新文件": "Safely export a saved result to a new file.",
    "导出文件格式；与全局 --format 输出显示格式相互独立": (
        "Export file format; independent from the global --format display format."
    ),
    "运行冻结数据上的配装分析与生命周期操作": "Run loadout analysis on frozen data.",
    "保存已计算的结果": "Save a completed loadout result.",
    "直接导出已计算的结果": "Export a completed loadout result without saving it.",
    "求解的 JSON 输出，- 表示标准输入": "JSON output from a completed calculation. Use - for standard input.",
    "单独保存分析点 AXIS:INDEX": "Save an individual analysis point using AXIS:INDEX.",
    "可选的幂等键": "Optional idempotency key.",
    "仅导出简要结果": "Export a compact view of the result only.",
    "从零优化一棵完整武器配装树": "Optimize a complete weapon build tree from scratch.",
    "已拥有本体，预算和支出只计配件；默认计入本体价格": (
        "Treat the root as already owned. By default its purchase counts toward budget and total cost."
    ),
    "从当前官方 defaultPreset 求净增量配装": ("Compute an incremental build from the current official defaultPreset."),
    "固定完整树并在目标 context 重建全部成本与有效性": (
        "Freeze the complete tree and recompute all costs and validity in the target context."
    ),
    "以完整树模拟枚举或应用一个替代件": ("Enumerate or apply one substitute while evaluating the complete tree."),
    "验证头盔、附件、面罩与耳机的完整兼容链": (
        "Validate the complete helmet, attachment, face-shield and headset compatibility chain."
    ),
    "Market Intelligence": "Market intelligence.",
    "读取单模式已发布市场快照与历史": "Read published market snapshots and history for one mode.",
    "双出口差价分析": "Analyze the spread between two sale exits.",
}


def _localize_parser_help(parser: argparse.ArgumentParser, locale: str) -> None:
    if locale == "zh-CN":
        return
    if locale != "en":
        raise ValueError("locale must be en or zh-CN")
    for action in parser._actions:
        action.help = _localized_help(action.help)
        if isinstance(action, argparse._SubParsersAction):
            for choice in action._choices_actions:
                choice.help = _localized_help(choice.help)
            for child in action.choices.values():
                _localize_parser_help(child, locale)


def _localized_help(value: str | None) -> str | None:
    if isinstance(value, str) and any("\u4e00" <= char <= "\u9fff" for char in value):
        return _EN_HELP.get(value, "Command or option; see the CLI README for details.")
    return value


def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    manager = DatabaseManager(resolve_database_path(args.db))
    if args.command == "about":
        return {
            "application": "Tarkov Optimizer CLI",
            "version": __version__,
            "interface": "cli-only",
            "schemaVersion": SCHEMA_VERSION,
            "networkOnStartup": False,
        }
    if args.command == "doctor":
        status = manager.status()
        catalog_search = (
            CatalogQuery(manager).capabilities()
            if status["exists"] and status["schemaVersion"] == SCHEMA_VERSION
            else {
                "searchBackend": "unavailable",
                "searchFallback": True,
                "fallbackReason": "database_not_initialized",
            }
        )
        return {
            "status": "ok",
            "python": platform.python_version(),
            "platform": platform.system(),
            "database": status,
            "catalogSearch": catalog_search,
            "networkChecked": False,
            "writesPerformed": False,
        }
    if args.command == "db":
        return _dispatch_database(manager, args)
    if args.command == "data":
        return _dispatch_data(manager, args)
    if args.command == "profile":
        return _dispatch_profile(manager, args)
    if args.command == "price":
        return _dispatch_price(manager, args)
    if args.command == "result":
        return _dispatch_result(manager, args)
    if args.command == "loadout":
        return _dispatch_loadout(
            manager,
            args,
            stderr=cast(TextIO, getattr(args, "_stderr", sys.stderr)),
            output_format=str(getattr(args, "_output_format", "human")),
        )
    if args.command == "market":
        return _dispatch_market(manager, args)
    raise validation_error("command_unknown", "未知命令。")


def _result_query_service(manager: DatabaseManager) -> ResultQueryService:
    return ResultQueryService(
        ResultRepository(manager),
        LoadoutResultRepository(manager),
        markets=MarketResultRepository(manager),
    )


def _dispatch_market(manager: DatabaseManager, args: argparse.Namespace) -> dict[str, Any]:
    service = MarketIntelligenceService(PublishedMarketRepository(manager))
    return dispatch_market_command(args, service, results=MarketResultFacade(manager))


class _CliProgressSink:
    def __init__(self, stream: TextIO, output_format: str) -> None:
        self._stream = stream
        self._format = output_format
        self._last: tuple[object, ...] | None = None

    def emit(self, progress: ProgressSnapshot) -> None:
        key = (
            progress.phase,
            progress.completed_units,
            progress.total_units,
            progress.percent,
            progress.message,
        )
        if key == self._last:
            return
        self._last = key
        payload = {
            "event": "progress",
            "phaseCode": progress.phase.value,
            "completedUnits": progress.completed_units,
            "totalUnits": progress.total_units,
            "percent": progress.percent,
            "message": progress.message,
        }
        if self._format == "json":
            self._stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        else:
            message = "" if progress.message is None else f" {progress.message}"
            self._stream.write(f"progress {progress.phase.value} {progress.percent}%{message}\n")
        self._stream.flush()


def _dispatch_loadout(
    manager: DatabaseManager,
    args: argparse.Namespace,
    *,
    stderr: TextIO,
    output_format: str,
) -> dict[str, Any]:
    if args.loadout_command in {"save", "export"}:
        return dispatch_output(manager, args)
    runtime = create_loadout_runtime(manager)
    progress = _CliProgressSink(stderr, output_format)
    if args.loadout_command == "head":
        return dict(dispatch_loadout_head_command(args, runtime.application, progress_sink=progress))
    if args.loadout_command == "optimize":
        return dict(dispatch_loadout_optimize_command(args, runtime.application, progress_sink=progress))
    if args.loadout_command == "preset":
        execution = _loadout_execution(args.time_limit_seconds, progress)
        result: dict[str, Any] = dict(dispatch_loadout_preset(args, runtime.preset, execution))
        if output_format == "human":
            for detail in result.get("diagnostics", ()):
                if detail["code"] == IGNORED_SUBTREE_LOCK:
                    paths = json.dumps(detail["parameters"]["paths"], ensure_ascii=False)
                    if args.locale == "zh-CN":
                        stderr.write(f"警告：当前预设中找不到以下路径，已忽略对应的 --lock-subtree 参数：{paths}\n")
                    else:
                        stderr.write(f"Warning: ignored --lock-subtree paths absent from the current preset: {paths}\n")
        return result
    if args.loadout_command == "reprice":
        execution = _loadout_execution(args.time_limit_seconds, progress)
        return dict(dispatch_loadout_reprice(args, runtime.reprice, execution))
    if args.loadout_command == "substitute":
        execution = _loadout_execution(args.time_limit_seconds, progress)
        return dict(dispatch_loadout_substitute(args, runtime.substitute, execution))
    if args.loadout_command == "sensitivity":
        try:
            return execute_loadout_sensitivity_command(
                args,
                runtime.sensitivity,
                progress_sink=progress,
            ).to_dict()
        except ValueError as error:
            raise validation_error(
                "loadout_request_invalid",
                "Loadout 命令参数不满足业务约束。",
                reason=str(error),
            ) from error
    raise validation_error("loadout_command_unknown", "未知 loadout 命令。")


def _loadout_execution(timeout_seconds: float, progress: _CliProgressSink) -> ExecutionControl:
    try:
        return ExecutionControl.start(timeout_seconds, progress_sink=progress)
    except ValueError as error:
        raise validation_error(
            "loadout_time_limit_invalid",
            "计算时限须在 0.1 到 100 秒之间。",
            timeoutSeconds=timeout_seconds,
        ) from error


def _loadout_application_error(error: LoadoutApplicationError) -> AppError:
    return AppError(
        error.code,
        error.command_message("Loadout command failed."),
        error.exit_code,
        {
            "category": error.category.value,
            "phaseCode": error.phase.value,
            "parameters": error.parameters.to_dict(),
        },
    )


def _loadout_port_error(error: LoadoutPortError) -> AppError:
    exit_code = {
        PortErrorCategory.VALIDATION: EXIT_VALIDATION,
        PortErrorCategory.DATA_UNAVAILABLE: EXIT_DATA_UNAVAILABLE,
        PortErrorCategory.EXTERNAL: EXIT_EXTERNAL,
        PortErrorCategory.CONFLICT: EXIT_CONFLICT,
        PortErrorCategory.INTERNAL: EXIT_INTERNAL,
    }[error.category]
    return AppError(
        error.code,
        "Loadout command failed.",
        exit_code,
        {"category": error.category.value, "parameters": error.parameters.to_dict()},
    )


def _dispatch_result(manager: DatabaseManager, args: argparse.Namespace) -> dict[str, Any]:
    service = _result_query_service(manager)
    if args.result_command == "list":
        summaries = service.list(module=args.module, limit=args.limit)
        return {
            "status": "ok",
            "networkRequested": False,
            "count": len(summaries),
            "results": [summary.to_dict() for summary in summaries],
        }
    if args.result_command == "show":
        return {
            "status": "ok",
            "networkRequested": False,
            **service.show(args.result_id).to_dict(),
        }
    if args.result_command == "export":
        view = service.show(args.result_id)
        receipt = export_result(view, args.output, output_format=ResultExportFormat(args.export_format))
        return {
            "status": "ok",
            "networkRequested": False,
            "export": receipt.to_dict(),
        }
    raise validation_error("result_command_unknown", "未知 result 命令。")


def _dispatch_database(manager: DatabaseManager, args: argparse.Namespace) -> dict[str, Any]:
    if args.db_command in {"init", "migrate"}:
        return manager.initialize()
    if args.db_command == "status":
        return manager.status()
    if args.db_command == "backup":
        return manager.backup(args.output)
    if args.db_command == "restore":
        try:
            return manager.restore(args.backup, apply=args.apply)
        except OSError as error:
            raise validation_error("backup_missing", "指定的备份文件不存在或不可读取。") from error
    raise validation_error("db_command_unknown", "未知数据库命令。")


def _dispatch_data(manager: DatabaseManager, args: argparse.Namespace) -> dict[str, Any]:
    if args.data_command == "import-legacy":
        return LegacyImporter(manager).run(args.source, apply=args.apply)
    if args.data_command == "search":
        return CatalogQuery(manager).search(args.query, locale=args.locale, limit=args.limit)
    if args.data_command == "disable":
        return SettingsService(manager).disable_item(args.item_id)
    if args.data_command == "enable":
        return SettingsService(manager).enable_item(args.item_id)
    if args.data_command == "refresh":
        return _dispatch_refresh(manager, args)
    if args.data_command == "reload":
        status = manager.status()
        if not status["exists"]:
            raise data_error("database_missing", "数据库尚未建立；请先运行 db init。")
        return {
            "status": "reloaded",
            "networkRequested": False,
            "activeCatalogRevision": status.get("activeCatalogRevision"),
            "activeItemCount": status.get("activeItemCount", 0),
            "activeEconomyGenerations": status.get("activeEconomyGenerations", {}),
            "activeProfileRevisionCount": status.get("activeProfileRevisionCount", 0),
        }
    raise validation_error("data_command_unknown", "未知数据命令。")


def _dispatch_refresh(manager: DatabaseManager, args: argparse.Namespace) -> dict[str, Any]:
    payload, source_label, network_requested = _refresh_payload(args)
    if args.refresh_domain == "catalog":
        if not isinstance(payload, dict):
            raise validation_error("catalog_payload_invalid", "Catalog 输入必须是 JSON object。")
        publication = CatalogRevisionPublisher(manager).publish(stage_catalog(payload, source_label=source_label))
        return {
            "status": "published",
            "domain": "catalog",
            "phasesCompleted": ["fetch", "normalize", "validate", "publish"],
            "networkRequested": network_requested,
            **publication.as_dict(),
        }
    if args.refresh_domain == "economy":
        if not isinstance(payload, dict):
            raise validation_error("economy_payload_invalid", "Economy 输入必须是 JSON object。")
        if payload.get("mode") != args.mode:
            raise validation_error(
                "mode_argument_mismatch",
                "--mode 与 Economy 输入中的 mode 不一致。",
                requestedMode=args.mode,
            )
        economy_result = EconomyGenerationPublisher(manager).publish(payload)
        return {
            "domain": "economy",
            "phasesCompleted": ["fetch", "normalize", "validate", "publish"],
            "networkRequested": network_requested,
            **economy_result,
        }
    raise validation_error("refresh_domain_unknown", "未知 refresh 数据域。")


def _refresh_payload(args: argparse.Namespace) -> tuple[object, str, bool]:
    input_file = getattr(args, "input_file", None)
    source_url = getattr(args, "source_url", None)
    if input_file is not None:
        if not isinstance(input_file, Path):
            raise validation_error("refresh_input_invalid", "refresh input 路径无效。")
        return _read_json_payload(input_file), input_file.name, False
    if not isinstance(source_url, str):
        raise validation_error("refresh_source_required", "refresh 必须显式提供 --input 或 --source-url。")
    parsed = urlparse(source_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise validation_error("refresh_source_url_invalid", "refresh --source-url 必须是无凭据的 HTTPS URL。")
    return _fetch_json_url(source_url), f"https:{parsed.hostname}", True


def _fetch_json_url(url: str, *, maximum_bytes: int = 64 * 1024 * 1024) -> object:
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "tarkov-cli/1"})
    opener = urllib.request.build_opener(_RejectRedirects)
    try:
        with opener.open(request, timeout=30) as response:
            declared = response.headers.get("Content-Length")
            if declared is not None and int(declared) > maximum_bytes:
                raise validation_error("refresh_response_too_large", "refresh 网络响应超过大小上限。")
            raw = response.read(maximum_bytes + 1)
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            raise AppError("refresh_redirect_rejected", "refresh 网络源不允许重定向。", EXIT_EXTERNAL) from error
        raise AppError("refresh_network_failed", "refresh 网络请求失败。", EXIT_EXTERNAL) from error
    except AppError:
        raise
    except (OSError, urllib.error.URLError, ValueError) as error:
        raise AppError("refresh_network_failed", "refresh 网络请求失败。", EXIT_EXTERNAL) from error
    if len(raw) > maximum_bytes:
        raise validation_error("refresh_response_too_large", "refresh 网络响应超过大小上限。")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise validation_error("refresh_response_invalid_json", "refresh 网络响应不是有效 UTF-8 JSON。") from error


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        del args, kwargs
        return None


def _read_json_payload(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise validation_error(
            "refresh_input_unreadable",
            "refresh 输入文件不存在或无法读取。",
            file=path.name,
        ) from error
    except json.JSONDecodeError as error:
        raise validation_error(
            "refresh_input_invalid_json",
            "refresh 输入文件不是有效 JSON。",
            file=path.name,
        ) from error


def _dispatch_profile(manager: DatabaseManager, args: argparse.Namespace) -> dict[str, Any]:
    service = ProfileService(manager)
    if args.profile_command == "list":
        return service.list_profiles()
    if args.profile_command == "show":
        return service.show(args.profile_id, mode=args.mode)
    if args.profile_command == "set":
        return service.set_profile(
            args.profile_id,
            display_name=args.name,
            mode=args.mode,
            player_level=args.level,
            flea_access=args.flea_access,
            edition=args.edition,
            trader_levels=_parse_trader_levels(args.trader),
            incomplete_task_ids=args.incomplete_task,
        )
    raise validation_error("profile_command_unknown", "未知 profile 命令。")


def _parse_trader_levels(values: Sequence[str]) -> dict[str, int]:
    levels: dict[str, int] = {}
    for value in values:
        trader_id, separator, raw_level = value.partition("=")
        if not separator or not trader_id.strip():
            raise validation_error("trader_level_argument_invalid", "--trader 必须使用 ID=LEVEL 格式。")
        try:
            level = int(raw_level)
        except ValueError as error:
            raise validation_error("trader_level_argument_invalid", "--trader 的 LEVEL 必须是整数。") from error
        normalized_id = trader_id.strip()
        if normalized_id in levels:
            raise validation_error(
                "trader_duplicate",
                "同一条命令不能重复提供 trader id。",
                traderId=normalized_id,
            )
        levels[normalized_id] = level
    return levels


def _dispatch_price(manager: DatabaseManager, args: argparse.Namespace, *, cache_routes: bool = True) -> dict[str, Any]:
    if args.price_command not in {"route", "sell"}:
        raise validation_error("price_command_unknown", "未知 price 命令。")
    if args.availability == "player" and args.profile_id is None and args.profile_revision_id is None:
        raise validation_error(
            "profile_required",
            "availability=player 时必须指定 --profile 或 --profile-revision。",
        )
    trader_sell_offers: tuple[TraderSellOffer, ...] = ()
    parameters: dict[str, str | int | bool | None] = {
        "quantity": args.quantity,
        "sourcePolicy": args.source_policy,
        "availability": args.availability,
        "maxDepth": args.max_depth,
        "barterQuoteVersion": 2,
        "priceMode": args.price_mode,
    }
    if args.price_command == "sell":
        trader_sell_offers = _parse_trader_sell_offers(args.trader_sell)
        sale_window = aligned_window(datetime.now(UTC).isoformat(timespec="seconds"), args.history_days)
        parameters["salePriceBasis"] = args.sale_price_basis
        if args.sale_price_basis == "robust_history":
            parameters["saleStartUTC"], parameters["saleEndUTC"] = sale_window
        override_fingerprint = _sell_override_fingerprint(
            args.base_price,
            args.flea_sell_price,
            trader_sell_offers,
        )
        parameters.update(
            {
                "priceCommand": "sell",
                "basePriceRUB": args.base_price,
                "fleaSellPriceRUB": args.flea_sell_price,
                "offerPriceMode": args.offer_price_mode,
                "intelligenceCenterLevel": args.intelligence_center_level,
                "hideoutManagementLevel": args.hideout_management_level,
                "fleaFeeFormulaVersion": args.fee_formula_version,
                "overrideFingerprint": override_fingerprint,
            }
        )
    loaded = EconomyRepository(manager).load_active(
        args.mode,
        profile_id=args.profile_id,
        profile_revision_id=args.profile_revision_id,
        parameters=parameters,
    )
    with manager.read_session() as connection:
        known_item = connection.execute(
            "SELECT 1 FROM catalog_items WHERE revision_id = ? AND item_id = ?",
            (loaded.context.catalog_revision, args.item_id),
        ).fetchone()
    if known_item is None:
        raise data_error("catalog_item_unknown", "物品不在当前已发布的 Catalog 中。", itemId=args.item_id)
    availability_mode: Literal["player", "ignore_unlocks"] = (
        "player" if args.availability == "player" else "ignore_unlocks"
    )
    cache_key: RouteCacheKey | None = None
    cache: EconomyRouteCacheRepository | None = None
    if args.price_command == "route" and cache_routes:
        cache_key = RouteCacheKey(
            loaded.context,
            args.item_id,
            args.quantity,
            args.source_policy,
            availability_mode,
            args.max_depth,
        )
        cache = EconomyRouteCacheRepository(manager)
        cached = cache.get_active(cache_key)
        if cached is not None:
            return {**cached.result, "cache": {"hit": True, "key": cached.cache_key}}
    selection = resolve_acquisition(
        loaded.graph,
        args.item_id,
        args.quantity,
        source_policy=args.source_policy,
        availability_mode=availability_mode,
        player_profile=loaded.profile,
        max_depth=args.max_depth,
    )
    if args.price_command == "sell":
        evidence = EconomyEvidenceRepository(manager).load_active(args.mode, item_id=args.item_id)
        if (
            evidence.generation_id != loaded.context.economy_generation
            or evidence.catalog_revision_id != loaded.context.catalog_revision
        ):
            raise data_error(
                "economy_snapshot_changed",
                "出售证据读取期间 active Economy generation 已变化；请重试。",
            )
        require_all = args.offer_price_mode == "whole_stack"
        published_fee = _select_published_fee(
            evidence.fees,
            count=args.quantity,
            require_all=require_all,
            formula_version=args.fee_formula_version,
        )
        base_price = args.base_price
        if base_price is None and published_fee is not None:
            base_price = published_fee.base_price_rub
        if base_price is None:
            with manager.read_session() as connection:
                base_price = catalog_base_prices(connection, loaded.context.catalog_revision, args.item_id).get(
                    args.item_id
                )
        quotes = [q for q in loaded.graph.flea_quotes if q.item_id == args.item_id]
        last_low = min((q.last_low_price_rub for q in quotes if q.last_low_price_rub is not None), default=None)
        summary = None
        if args.sale_price_basis == "robust_history":
            summary = summarize_history(
                evidence.item_history(args.item_id, sale_window[0]),
                analysis_start_utc=sale_window[0],
                analysis_end_utc=sale_window[1],
            )
        sale_unit = sale_unit_price(args.sale_price_basis, last_low, summary, no_flea=any(q.no_flea for q in quotes))
        flea_sell_price = args.flea_sell_price
        if flea_sell_price is None and sale_unit is not None:
            flea_sell_price = sale_unit * args.quantity if require_all else sale_unit
        if not trader_sell_offers:
            trader_sell_offers = tuple(
                TraderSellOffer(
                    offer.offer_id,
                    offer.trader_id,
                    offer.price_rub,
                    offer.original_price,
                    offer.currency,
                    legal=offer.legal,
                    missing_reason=offer.missing_reason,
                )
                for offer in evidence.trader_sell_offers
            )
        acquisition_cost = selection.best.cost_rub if selection.best.eligible_for_minimum else None
        try:
            flea = calculate_flea_profit(
                base_price,
                flea_sell_price,
                acquisition_cost,
                count=args.quantity,
                require_all=require_all,
                intelligence_center_level=args.intelligence_center_level,
                hideout_management_level=args.hideout_management_level,
            )
            trader = calculate_trader_profit(
                trader_sell_offers,
                quantity=args.quantity,
                acquisition_cost_rub=acquisition_cost,
            )
        except ValueError as error:
            raise validation_error("sell_argument_invalid", str(error)) from error
        explicit_overrides = [
            name
            for name, present in (
                ("basePriceRUB", args.base_price is not None),
                ("fleaSellPriceRUB", args.flea_sell_price is not None),
                ("traderSellOffers", bool(args.trader_sell)),
            )
            if present
        ]
        comparison = _fee_evidence_comparison(published_fee, flea.fee_rub)
        return {
            "status": "calculated",
            "networkRequested": False,
            "sellEvidenceBasis": (
                "published_generation" if not explicit_overrides else "published_generation_with_explicit_overrides"
            ),
            "explicitOverrides": explicit_overrides,
            "availabilityBasis": args.availability,
            "sourceFetchedAt": loaded.source_fetched_at,
            "context": loaded.context.as_dict(),
            "contextIdentity": loaded.context.identity,
            "acquisitionOptimality": selection.optimality,
            "acquisition": _route_dict(selection.best),
            "salePriceBasis": "manual" if args.flea_sell_price is not None else args.sale_price_basis,
            "saleHistory": summary.to_dict() if summary is not None else None,
            "flea": _json_safe(flea),
            "trader": _json_safe(trader),
            "publishedFeeEvidence": _json_safe(published_fee),
            "publishedTraderSellOffers": _json_safe(evidence.trader_sell_offers),
            "feeEvidenceComparison": comparison,
        }
    direct_prices = direct_unit_prices(loaded.graph) if args.max_depth else {}
    result: dict[str, Any] = {
        "status": "calculated",
        "networkRequested": False,
        "availabilityBasis": args.availability,
        "sourceFetchedAt": loaded.source_fetched_at,
        "context": loaded.context.as_dict(),
        "contextIdentity": loaded.context.identity,
        "optimality": selection.optimality,
        "best": _route_dict(selection.best, direct_prices),
        "alternatives": [_route_dict(route, direct_prices) for route in selection.alternatives],
        "diagnostics": [_route_dict(route, direct_prices) for route in selection.diagnostics],
    }
    if not cache_routes:
        return result
    if cache is None or cache_key is None:  # Defensive guard for future price subcommands.
        raise RuntimeError("route cache was not initialized")
    stored = cache.put(cache_key, result)
    return {**result, "cache": {"hit": False, "key": stored.cache_key}}


def _route_dict(route: RouteCandidate, direct_prices: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "routeType": route.route_type,
        "routeId": route.route_id,
        "outputItemId": route.output_item_id,
        "requestedCount": route.requested_count,
        "outputCount": route.output_count,
        "transactionCount": route.transaction_count,
        "producedCount": route.produced_count,
        "surplusCount": route.surplus_count,
        "costRUB": route.cost_rub,
        "complete": route.complete,
        "available": route.available,
        "missingReasons": list(route.missing_reasons),
        "capacityUsage": dict(route.capacity_usage),
        "cyclePath": list(route.cycle_path),
        "inputs": [
            {**_route_dict(child, direct_prices), "expectedUnitPriceRUB": direct_prices.get(child.output_item_id)}
            if direct_prices is not None and route.kind == "barter"
            else _route_dict(child, direct_prices)
            for child in route.inputs
        ],
    }


def _parse_trader_sell_offers(values: Sequence[str]) -> tuple[TraderSellOffer, ...]:
    offers: list[TraderSellOffer] = []
    seen: set[str] = set()
    for value in values:
        trader_id, separator, raw_price = value.partition("=")
        trader_id = trader_id.strip()
        if not separator or not trader_id:
            raise validation_error("trader_sell_argument_invalid", "--trader-sell 必须使用 TRADER_ID=RUB 格式。")
        try:
            price = int(raw_price)
        except ValueError as error:
            raise validation_error("trader_sell_argument_invalid", "--trader-sell 的 RUB 必须是整数。") from error
        if trader_id in seen:
            raise validation_error("trader_sell_duplicate", "同一 trader id 只能提供一次。", traderId=trader_id)
        seen.add(trader_id)
        try:
            offers.append(TraderSellOffer(f"cli:{trader_id}", trader_id, price, price, "RUB"))
        except ValueError as error:
            raise validation_error("trader_sell_argument_invalid", str(error), traderId=trader_id) from error
    return tuple(offers)


def _sell_override_fingerprint(
    base_price_rub: int | None,
    flea_sell_price_rub: int | None,
    offers: tuple[TraderSellOffer, ...],
) -> str:
    payload = {
        "basePriceRUB": base_price_rub,
        "fleaSellPriceRUB": flea_sell_price_rub,
        "traderSellOffers": [
            {
                "currency": offer.currency,
                "legal": offer.legal,
                "offerId": offer.offer_id,
                "originalPrice": offer.original_price,
                "priceRUB": offer.price_rub,
                "traderId": offer.trader_id,
            }
            for offer in sorted(offers, key=lambda item: (item.trader_id, item.offer_id))
        ],
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _select_published_fee(
    fees: tuple[PublishedFeeEvidence, ...],
    *,
    count: int,
    require_all: bool,
    formula_version: int,
) -> PublishedFeeEvidence | None:
    matches = tuple(
        fee
        for fee in fees
        if fee.count == count and fee.require_all == require_all and fee.formula_version == formula_version
    )
    if not matches:
        return None
    identities = {(fee.base_price_rub, fee.sell_price_rub, fee.fee_rub, fee.missing_reason) for fee in matches}
    if len(identities) != 1:
        raise data_error(
            "fee_evidence_ambiguous",
            "同一出售口径存在冲突的已发布手续费证据。",
            feeIds=[fee.fee_id for fee in matches],
        )
    return matches[0]


def _fee_evidence_comparison(
    evidence: PublishedFeeEvidence | None,
    local_fee_rub: int | None,
) -> dict[str, object]:
    if evidence is None:
        return {"comparable": False, "reason": "published_fee_evidence_missing"}
    if evidence.fee_rub is None or local_fee_rub is None:
        return {"comparable": False, "reason": evidence.missing_reason or "local_fee_unavailable"}
    difference = abs(evidence.fee_rub - local_fee_rub)
    rate = Decimal(difference) / Decimal(evidence.fee_rub) if evidence.fee_rub else None
    return {
        "comparable": True,
        "publishedFeeRUB": evidence.fee_rub,
        "localFeeRUB": local_fee_rub,
        "differenceRUB": difference,
        "differenceRate": str(rate) if rate is not None else None,
        "warning": "fee_formula_validation_difference" if rate is not None and rate > Decimal("0.05") else None,
    }


def _json_safe(value: object) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if is_dataclass(value) and not isinstance(value, type):
        return _json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _render_result(
    result: dict[str, Any],
    output_format: str,
    stream: TextIO,
    *,
    command: str | None = None,
    locale: str = "en",
) -> None:
    if command == "market":
        stream.write(render_market_result(result, output_format, locale=locale))
        return
    if output_format == "json":
        stream.write(json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n")
        return
    for key, value in result.items():
        if isinstance(value, (dict, list)):
            rendered = json.dumps(value, ensure_ascii=False, sort_keys=True)
        elif isinstance(value, bool):
            rendered = "yes" if value else "no"
        elif value is None:
            rendered = "-"
        else:
            rendered = str(value)
        stream.write(f"{_human_label(key, locale)}: {rendered}\n")


def _render_error(error: AppError, output_format: str, stream: TextIO, *, locale: str = "en") -> None:
    payload = error.as_dict()
    if locale == "en":
        payload["error"]["message"] = _english_error_message(error.code)
    if output_format == "json":
        stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    else:
        label = "错误" if locale == "zh-CN" else "error"
        message = error.message if locale == "zh-CN" else _english_error_message(error.code)
        stream.write(f"{label} [{error.code}]: {message}\n")
        details = payload["error"]["details"]
        if details:
            stream.write(json.dumps(details, ensure_ascii=False, sort_keys=True) + "\n")


_ZH_LABELS = {
    "status": "状态",
    "command": "命令",
    "version": "版本",
    "application": "应用",
    "interface": "界面",
    "schemaVersion": "架构版本",
    "networkRequested": "已请求网络",
    "writesPerformed": "已执行写入",
    "database": "数据库",
    "results": "结果",
    "warnings": "警告",
}


def _human_label(key: str, locale: str) -> str:
    return _ZH_LABELS.get(key, key) if locale == "zh-CN" else key


def _english_error_message(code: str) -> str:
    messages = {
        "invalid_arguments": "Invalid command arguments; run --help for usage.",
        "loadout_filter_out_of_scope": "Item or category outside loadout scope. Check option and invalidIds.",
        "loadout_output_digest": "Use an unchanged JSON result from a completed calculation.",
        "loadout_output_stale": "Data or settings have changed. Recalculate before saving.",
        "loadout_over_budget": "Use --allow-violation-save to explicitly save an over-budget manual result as invalid.",
        "cancelled": "The operation was cancelled; uncommitted work was rolled back.",
        "internal_error": "An unexpected internal error occurred.",
        "mode_argument_conflict": "Global and command-specific --mode values conflict.",
        "mode_argument_required": "This command requires --mode, globally or on the command.",
        "database_missing": "The database does not exist; run `tarkov db init` before this command.",
        "database_not_initialized": "The database is not initialized; run `tarkov db init` first.",
        "backup_missing": "The requested backup does not exist or cannot be read.",
        "refresh_network_failed": "The explicit refresh request failed; verify the HTTPS source and retry.",
        "refresh_redirect_rejected": "The explicit refresh source redirected; use the final HTTPS URL directly.",
    }
    if code in messages:
        return messages[code]
    if code.endswith(("_invalid", "_unsupported")):
        return "The supplied value or data is invalid or unsupported; review --help and the structured details."
    if code.endswith(("_missing", "_unavailable")):
        return "Required data is missing or unavailable; initialize or publish it, then retry."
    if code.endswith(("_conflict", "_busy", "_locked")):
        return "The operation conflicts with current state or another process; review details and retry safely."
    if code.endswith(("_corrupt", "_mismatch")):
        return "Integrity validation failed; keep the source unchanged and review the structured details."
    return "The command could not complete; use the stable error code, structured details, doctor, and --help."
