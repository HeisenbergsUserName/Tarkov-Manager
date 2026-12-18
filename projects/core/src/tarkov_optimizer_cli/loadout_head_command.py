"""T23-ready argparse and dispatch fragment for ``loadout head``."""

from __future__ import annotations

import argparse
import json

from tarkov_optimizer_cli.errors import AppError, validation_error
from tarkov_optimizer_cli.loadout_application import (
    HeadApplicationResult,
    LoadoutApplicationError,
    LoadoutApplicationService,
)
from tarkov_optimizer_cli.loadout_execution import DEFAULT_TIMEOUT_SECONDS, ExecutionControl, ProgressSink
from tarkov_optimizer_cli.loadout_ports import JsonValue
from tarkov_optimizer_cli.loadout_requests import HeadRequest
from tarkov_optimizer_cli.loadout_snapshot import SnapshotCapabilityProfile, SnapshotSelector


def register_loadout_head_command(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> argparse.ArgumentParser:
    """Register only the task-owned leaf; T23 owns the parent and root parser."""
    parser = subparsers.add_parser("head", help="验证头盔、附件、面罩与耳机的完整兼容链", allow_abbrev=False)
    parser.add_argument("helmet_id")
    parser.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    parser.add_argument("--item", action="append", default=[], dest="selected_item_ids", metavar="ITEM_ID")
    parser.add_argument("--rules-version", default="loadout-v1")
    parser.add_argument("--time-limit", type=float, default=DEFAULT_TIMEOUT_SECONDS, dest="time_limit_seconds")
    return parser


def head_request_from_namespace(args: argparse.Namespace) -> HeadRequest:
    try:
        return HeadRequest(
            SnapshotSelector(
                args.mode,
                SnapshotCapabilityProfile.HEAD,
                rules_version=args.rules_version,
            ),
            args.helmet_id,
            tuple(args.selected_item_ids),
        )
    except (TypeError, ValueError) as error:
        raise validation_error("loadout_head_arguments_invalid", str(error)) from error


def dispatch_loadout_head_command(
    args: argparse.Namespace,
    service: LoadoutApplicationService,
    *,
    progress_sink: ProgressSink | None = None,
) -> dict[str, JsonValue]:
    request = head_request_from_namespace(args)
    try:
        result = service.head(
            request,
            ExecutionControl.start(args.time_limit_seconds, progress_sink=progress_sink),
        )
    except ValueError as error:
        raise validation_error("loadout_head_arguments_invalid", str(error)) from error
    except LoadoutApplicationError as error:
        raise _application_error(error, "Head compatibility failed.") from error
    return result.to_dict()


def render_head_result(result: HeadApplicationResult, output_format: str) -> str:
    """Render both formats from the same immutable application result."""
    payload = result.to_dict()
    if output_format == "json":
        return json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
    if output_format != "human":
        raise ValueError("output_format must be human or json")
    domain = payload["domain"]
    if not isinstance(domain, dict):  # pragma: no cover - frozen result contract enforces this
        raise ValueError("head result domain is invalid")
    rejection_codes = (
        [row["code"] for row in domain["rejections"] if isinstance(row, dict) and isinstance(row.get("code"), str)]
        if isinstance(domain["rejections"], list)
        else []
    )
    return (
        f"command: {payload['command']}\n"
        f"status: {payload['status']}\n"
        f"compatible: {'yes' if domain['compatible'] else 'no'}\n"
        f"helmetId: {domain['helmetId']}\n"
        f"contextIdentity: {payload['contextIdentity']}\n"
        f"rejections: {json.dumps(rejection_codes, ensure_ascii=False)}\n"
    )


def _application_error(error: LoadoutApplicationError, message: str) -> AppError:
    return AppError(
        error.code,
        message,
        error.exit_code,
        {
            "category": error.category.value,
            "phaseCode": error.phase.value,
            "parameters": error.parameters.to_dict(),
        },
    )


__all__ = [
    "dispatch_loadout_head_command",
    "head_request_from_namespace",
    "register_loadout_head_command",
    "render_head_result",
]
