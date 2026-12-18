"""Parser/dispatch fragment and strict manual-tree JSON decoder for T21."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.loadout_execution import ExecutionControl
from tarkov_optimizer_cli.loadout_reprice_service import (
    LoadoutRepriceService,
    ManualTreeContext,
    ManualTreeDocument,
    ManualTreeNode,
    RepriceServiceRequest,
)
from tarkov_optimizer_cli.loadout_snapshot import SnapshotCapabilityProfile, SnapshotSelector

_DOCUMENT_FIELDS = frozenset({"schema", "context", "rootItemId", "budgetMaxRUB", "nodes"})
_CONTEXT_FIELDS = frozenset(
    {
        "mode",
        "schemaVersion",
        "catalogRevision",
        "economyGeneration",
        "profileRevision",
        "rulesVersion",
        "parameters",
    }
)
_NODE_FIELDS = frozenset({"path", "itemId", "parentPath", "slotId", "occurrence"})


def register_loadout_reprice_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> argparse.ArgumentParser:
    parser = commands.add_parser("reprice", help="固定完整树并在目标 context 重建全部成本与有效性")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--result", dest="source_result_id", type=_trimmed_text)
    source.add_argument("--tree", type=_path, dest="manual_tree_file")
    parser.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile", dest="profile_id", type=_trimmed_text)
    profile.add_argument("--profile-revision", dest="profile_revision_id", type=_trimmed_text)
    return parser


def reprice_request_from_namespace(args: argparse.Namespace) -> RepriceServiceRequest:
    try:
        manual = None if args.manual_tree_file is None else load_manual_tree_document(args.manual_tree_file)
        selector = SnapshotSelector(
            args.mode,
            SnapshotCapabilityProfile.OPTIMIZATION,
            args.profile_revision_id,
            args.profile_id,
            parameters=(("priceMode", "smart"),),
        )
        return RepriceServiceRequest(
            selector,
            args.source_result_id,
            manual,
        )
    except ValueError as error:
        raise validation_error("loadout_reprice_argument_invalid", str(error)) from error


def dispatch_loadout_reprice(
    args: argparse.Namespace,
    service: LoadoutRepriceService,
    execution: ExecutionControl,
) -> Mapping[str, object]:
    return service.run(reprice_request_from_namespace(args), execution).to_dict()


def load_manual_tree_document(path: Path) -> ManualTreeDocument:
    try:
        decoded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise validation_error(
            "loadout_manual_tree_unreadable",
            "手工树文件必须是可读取的 UTF-8 JSON。",
            fileName=path.name,
        ) from error
    root = _object(decoded, "manual tree")
    _exact_fields(root, _DOCUMENT_FIELDS, "manual tree")
    context_raw = _object(root["context"], "context")
    _exact_fields(context_raw, _CONTEXT_FIELDS, "context")
    nodes_raw = root["nodes"]
    if not isinstance(nodes_raw, list):
        raise validation_error("loadout_manual_tree_schema_invalid", "nodes 必须是 array。")
    nodes: list[ManualTreeNode] = []
    for value in nodes_raw:
        row = _object(value, "node")
        _exact_fields(row, _NODE_FIELDS, "node")
        nodes.append(
            ManualTreeNode(
                _text(row["path"], "path"),
                _text(row["itemId"], "itemId"),
                _optional_text(row["parentPath"], "parentPath"),
                _optional_text(row["slotId"], "slotId"),
                _integer(row["occurrence"], "occurrence"),
            )
        )
    context = ManualTreeContext(
        _text(context_raw["mode"], "mode"),
        _integer(context_raw["schemaVersion"], "schemaVersion"),
        _text(context_raw["catalogRevision"], "catalogRevision"),
        _text(context_raw["economyGeneration"], "economyGeneration"),
        _optional_text(context_raw["profileRevision"], "profileRevision"),
        _text(context_raw["rulesVersion"], "rulesVersion"),
        _parameters(context_raw["parameters"]),
    )
    budget = root["budgetMaxRUB"]
    return ManualTreeDocument(
        context,
        _text(root["rootItemId"], "rootItemId"),
        tuple(nodes),
        None if budget is None else _integer(budget, "budgetMaxRUB"),
        _text(root["schema"], "schema"),
    )


def _object(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise validation_error("loadout_manual_tree_schema_invalid", f"{field} 必须是 object。")
    return {str(key): child for key, child in cast(Mapping[str, object], value).items()}


def _exact_fields(value: Mapping[str, object], expected: frozenset[str], field: str) -> None:
    if frozenset(value) != expected:
        raise validation_error(
            "loadout_manual_tree_schema_invalid",
            f"{field} 字段集合无效。",
            missing=tuple(sorted(expected - frozenset(value))),
            unknown=tuple(sorted(frozenset(value) - expected)),
        )


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise validation_error("loadout_manual_tree_schema_invalid", f"{field} 必须是非空文本。")
    return value


def _optional_text(value: object, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise validation_error("loadout_manual_tree_schema_invalid", f"{field} 必须是非负整数。")
    return value


def _parameters(value: object) -> tuple[tuple[str, str | int | bool | None], ...]:
    parameters = _object(value, "parameters")
    normalized: list[tuple[str, str | int | bool | None]] = []
    for key, child in parameters.items():
        checked_key = _text(key, "parameter name")
        if not isinstance(child, (str, int, bool, type(None))):
            raise validation_error(
                "loadout_manual_tree_schema_invalid",
                "parameter 值必须是 JSON scalar。",
                parameter=checked_key,
            )
        normalized.append((checked_key, child))
    return tuple(sorted(normalized))


def _trimmed_text(value: str) -> str:
    if not value.strip() or value != value.strip():
        raise argparse.ArgumentTypeError("must be trimmed nonempty text")
    return value


def _path(value: str) -> Path:
    return Path(_trimmed_text(value))


__all__ = [
    "dispatch_loadout_reprice",
    "load_manual_tree_document",
    "register_loadout_reprice_parser",
    "reprice_request_from_namespace",
]
