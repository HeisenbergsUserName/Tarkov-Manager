"""Parser/dispatch fragment for ``tarkov loadout substitute``."""

from __future__ import annotations

import argparse
from collections.abc import Mapping

from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.loadout_execution import ExecutionControl
from tarkov_optimizer_cli.loadout_requests import (
    SubstituteRequest,
)
from tarkov_optimizer_cli.loadout_snapshot import SnapshotCapabilityProfile, SnapshotSelector
from tarkov_optimizer_cli.loadout_substitute_service import (
    LoadoutSubstituteService,
    SubstituteServiceRequest,
)


def register_loadout_substitute_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> argparse.ArgumentParser:
    parser = commands.add_parser("substitute", help="以完整树模拟枚举或应用一个替代件")
    parser.add_argument("--result", required=True, dest="source_result_id", type=_trimmed_text)
    parser.add_argument("--target-path", required=True, type=_trimmed_text)
    parser.add_argument("--candidate", action="append", default=[], dest="candidate_item_ids", type=_trimmed_text)
    parser.add_argument("--apply", dest="apply_candidate_id", type=_trimmed_text)
    parser.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile", dest="profile_id", type=_trimmed_text)
    profile.add_argument("--profile-revision", dest="profile_revision_id", type=_trimmed_text)
    return parser


def substitute_request_from_namespace(args: argparse.Namespace) -> SubstituteServiceRequest:
    try:
        selector = SnapshotSelector(
            args.mode,
            SnapshotCapabilityProfile.OPTIMIZATION,
            args.profile_revision_id,
            args.profile_id,
            parameters=(("priceMode", "smart"),),
        )
        request = SubstituteRequest(
            selector,
            args.source_result_id,
            args.target_path,
            tuple(args.candidate_item_ids),
        )
        return SubstituteServiceRequest(request, args.apply_candidate_id)
    except ValueError as error:
        raise validation_error("loadout_substitute_argument_invalid", str(error)) from error


def dispatch_loadout_substitute(
    args: argparse.Namespace,
    service: LoadoutSubstituteService,
    execution: ExecutionControl,
) -> Mapping[str, object]:
    return service.run(substitute_request_from_namespace(args), execution).to_dict()


def _trimmed_text(value: str) -> str:
    if not value.strip() or value != value.strip():
        raise argparse.ArgumentTypeError("must be trimmed nonempty text")
    return value


__all__ = [
    "dispatch_loadout_substitute",
    "register_loadout_substitute_parser",
    "substitute_request_from_namespace",
]
