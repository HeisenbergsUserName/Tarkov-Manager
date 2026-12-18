"""Run the M3 public commands against a checksum-bound real Catalog snapshot.

The script never performs network I/O.  The caller supplies the committed gzip
snapshot (or equivalent bytes) from ``json.tarkov.dev/{mode}/items`` and the
expected uncompressed SHA-256.
"""

from __future__ import annotations

import argparse
import ctypes
import gzip
import hashlib
import io
import json
import os
import platform
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

from tarkov_optimizer_cli.catalog_publisher import (
    CatalogRevisionPublisher,
    stage_catalog,
)
from tarkov_optimizer_cli.cli import run
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, StopToken
from tarkov_optimizer_cli.loadout_optimize_service import (
    OptimizeModelBuilder,
    OptimizeOperationModel,
)
from tarkov_optimizer_cli.loadout_requests import OptimizeRequest, OptimizeSpec
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshotGateway,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter

UPSTREAM_ENDPOINT = "https://json.tarkov.dev/pve/items"
OPTIMIZE_ITEM_ID = "5448bd6b4bdc2dfc2f8b4569"
PRESET_ROOT_ITEM_ID = "64748cb8de82c85eaf0a273a"
DEFAULT_PRESET_ID = "64c152953319a1cf380c4e1b"
HELMET_ITEM_ID = "5645bc214bdc2d363b8b4571"
HEAD_ATTACHMENT_ITEM_ID = "5b46238386f7741a693bcf9c"
THERMAL_CATEGORY_ID = "5d21f59b6dbe99052b54ef83"
HEAD_ROLES = (
    "attachment",
    "eye_coverage",
    "face_cover",
    "headset",
    "headset_blocking",
    "helmet",
    "night_vision",
    "thermal",
)
PER_COMMAND_LIMIT_SECONDS = 30


def _read_source(path: Path) -> tuple[bytes, str]:
    archive_bytes = path.read_bytes()
    source_bytes = (
        gzip.decompress(archive_bytes)
        if path.suffix.lower() == ".gz"
        else archive_bytes
    )
    return source_bytes, hashlib.sha256(archive_bytes).hexdigest()


def _positive_integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    rounded = int(value)
    return rounded if rounded > 0 else None


def _scaled(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value) * 1000)


def _properties(item: dict[str, Any]) -> dict[str, Any]:
    value = item.get("properties")
    return value if isinstance(value, dict) else {}


def _head_attachment_ids(items: dict[str, dict[str, Any]]) -> set[str]:
    attachments: set[str] = set()
    frontier = [
        item
        for item in items.values()
        if _properties(item).get("propertiesType")
        in {"ItemPropertiesHelmet", "ItemPropertiesHeadwear"}
    ]
    visited: set[str] = set()
    while frontier:
        parent = frontier.pop()
        parent_id = str(parent["id"])
        if parent_id in visited:
            continue
        visited.add(parent_id)
        for slot in _properties(parent).get("slots") or []:
            for item_id in slot.get("filters", {}).get("allowedItems") or []:
                if item_id in items and item_id not in attachments:
                    attachments.add(item_id)
                    frontier.append(items[item_id])
    return attachments


def _semantic_roles(item: dict[str, Any], attachments: set[str]) -> set[str]:
    properties = _properties(item)
    property_type = properties.get("propertiesType")
    zones = " ".join(str(value).lower() for value in properties.get("zones") or [])
    roles: set[str] = set()
    if str(item["id"]) in attachments:
        roles.add("attachment")
    if property_type == "ItemPropertiesHelmet":
        roles.add("helmet")
        if properties.get("blocksHeadset") is True:
            roles.add("headset_blocking")
    if property_type == "ItemPropertiesHeadphone":
        roles.add("headset")
    if property_type == "ItemPropertiesGlasses" or "eyes" in zones:
        roles.add("eye_coverage")
    if property_type == "ItemPropertiesArmorAttachment" and any(
        token in zones for token in ("jaw", "face", "neck")
    ):
        roles.add("face_cover")
    if property_type == "ItemPropertiesNightVision":
        roles.add("night_vision")
    if THERMAL_CATEGORY_ID in item.get("categories", []):
        roles.add("thermal")
    return roles


def _catalog_payload(
    source: dict[str, Any], source_sha256: str
) -> tuple[dict[str, object], str, dict[str, int]]:
    data = source.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        raise TypeError("input is not a json.tarkov.dev items envelope")
    items: dict[str, dict[str, Any]] = data["items"]
    categories: dict[str, dict[str, Any]] = data.get("itemCategories", {})
    for required in (
        OPTIMIZE_ITEM_ID,
        PRESET_ROOT_ITEM_ID,
        DEFAULT_PRESET_ID,
        HELMET_ITEM_ID,
        HEAD_ATTACHMENT_ITEM_ID,
    ):
        if required not in items:
            raise ValueError(
                f"real Catalog no longer contains benchmark item {required}"
            )
    attachments = _head_attachment_ids(items)
    semantic_category = {role: f"m3-real-semantic-{role}" for role in HEAD_ROLES}
    published_slot_ids = {
        str(slot["id"])
        for item in items.values()
        for slot in _properties(item).get("slots") or []
    }
    omitted_orphan_slot_conflicts = 0
    projected_items: list[dict[str, object]] = []
    for item_id in sorted(items):
        item = items[item_id]
        properties = _properties(item)
        attributes: dict[str, int] = {}
        ergonomics = _scaled(properties.get("ergonomics"))
        recoil = _scaled(properties.get("recoilModifier"))
        if ergonomics is not None:
            attributes["ergonomics"] = ergonomics
        if recoil is not None:
            attributes["recoil"] = recoil
        slots = []
        for slot in properties.get("slots") or []:
            filters = slot.get("filters", {})
            slots.append(
                {
                    "slotId": str(slot["id"]),
                    "required": bool(slot.get("required", False)),
                    "allowedItemIds": sorted(
                        str(value) for value in filters.get("allowedItems") or []
                    ),
                    "excludedItemIds": sorted(
                        str(value) for value in filters.get("excludedItems") or []
                    ),
                }
            )
        roles = _semantic_roles(item, attachments)
        normalized_name = str(item.get("normalizedName") or item_id).replace("-", " ")
        source_conflicting_slots = [
            str(value) for value in item.get("conflictingSlotIds") or []
        ]
        closed_conflicting_slots = [
            value for value in source_conflicting_slots if value in published_slot_ids
        ]
        omitted_orphan_slot_conflicts += len(source_conflicting_slots) - len(
            closed_conflicting_slots
        )
        projected_items.append(
            {
                "itemId": item_id,
                "width": int(item["width"]),
                "height": int(item["height"]),
                # The endpoint omits this field for abstract/system items.  One is
                # the lossless Catalog default for a non-stackable item.
                "stackMaxSize": int(item.get("stackMaxSize", 1)),
                "texts": {"en": {"name": normalized_name}},
                "categoryIds": sorted(
                    {str(value) for value in item.get("categories") or []}
                    | {semantic_category[role] for role in roles}
                ),
                "slots": slots,
                "containsItemIds": sorted(
                    str(value["item"])
                    for value in item.get("containsItems") or []
                    if isinstance(value, dict)
                ),
                "conflictingItemIds": sorted(
                    str(value) for value in item.get("conflictingItems") or []
                ),
                "allowedAmmoItemIds": sorted(
                    str(value) for value in properties.get("allowedAmmo") or []
                ),
                "conflictingCategoryIds": sorted(
                    str(value) for value in item.get("conflictingCategories") or []
                ),
                "conflictingSlotIds": sorted(closed_conflicting_slots),
                "scaledAttributes": attributes,
                "types": sorted(str(value) for value in item.get("types") or []),
            }
        )
    projected_categories = [
        {
            "categoryId": category_id,
            "parentCategoryId": str(category["parent"])
            if category.get("parent")
            else None,
        }
        for category_id, category in sorted(categories.items())
    ]
    projected_categories.extend(
        {"categoryId": semantic_category[role]} for role in HEAD_ROLES
    )
    presets = []
    for item_id in sorted(items):
        item = items[item_id]
        properties = _properties(item)
        if properties.get("propertiesType") != "ItemPropertiesPreset":
            continue
        contents = Counter(
            str(value["item"])
            for value in item.get("containsItems") or []
            if isinstance(value, dict)
            for _ in range(int(value.get("count", 1)))
        )
        presets.append(
            {
                "presetId": item_id,
                "baseItemId": str(properties["baseItem"]),
                "isDefault": bool(properties.get("default", False)),
                "contents": [
                    {"itemId": content_item_id, "quantity": quantity}
                    for content_item_id, quantity in sorted(contents.items())
                ],
            }
        )
    revision_id = f"tarkov-dev-pve-{source_sha256[:16]}"
    payload: dict[str, object] = {
        "revisionId": revision_id,
        "sourceLabel": UPSTREAM_ENDPOINT,
        "categoryConflictsComplete": True,
        "slotConflictsComplete": True,
        "loadoutAttributesComplete": True,
        "attributeScale": 1000,
        "presetsComplete": True,
        "categories": projected_categories,
        "items": projected_items,
        "presets": presets,
        "headTaxonomy": {
            "taxonomyVersion": "m3-real-derived-v1",
            "complete": True,
            "roles": [
                {"role": role, "categoryId": semantic_category[role]}
                for role in HEAD_ROLES
            ],
        },
    }
    return (
        payload,
        revision_id,
        {"omittedOrphanSlotConflictCount": omitted_orphan_slot_conflicts},
    )


def _economy_payload(
    source: dict[str, Any],
    source_sha256: str,
    revision_id: str,
) -> dict[str, object]:
    items: dict[str, dict[str, Any]] = source["data"]["items"]
    quotes: list[dict[str, object]] = []
    updated = "1970-01-01T00:00:00.000Z"
    for item_id in sorted(items):
        item = items[item_id]
        item_updated = item.get("updated")
        if isinstance(item_updated, str):
            updated = max(updated, item_updated)
        last_low = _positive_integer(item.get("lastLowPrice"))
        average = _positive_integer(item.get("avg24hPrice"))
        if last_low is not None or average is not None:
            quote: dict[str, object] = {
                "itemId": item_id,
                "source": "flea",
                "evidenceKey": "json.tarkov.dev:pve:flea",
                "unitPriceRUB": last_low or average,
                "missingReason": None,
                "noFlea": False,
            }
            if last_low is not None:
                quote["lastLowPriceRUB"] = last_low
            if average is not None:
                quote["avg24hPriceRUB"] = average
            offer_count = item.get("lastOfferCount")
            if (
                isinstance(offer_count, int)
                and not isinstance(offer_count, bool)
                and offer_count >= 0
            ):
                quote["offerCount"] = offer_count
            min_level = item.get("minLevelForFlea")
            if (
                isinstance(min_level, int)
                and not isinstance(min_level, bool)
                and min_level >= 0
            ):
                quote["minPlayerLevel"] = min_level
            quotes.append(quote)
            continue
        trader_rows = [
            value
            for value in item.get("buyFromTrader") or []
            if _positive_integer(value.get("priceRUB")) is not None
        ]
        if trader_rows:
            trader = min(trader_rows, key=lambda value: int(value["priceRUB"]))
            quote = {
                "itemId": item_id,
                "source": "trader_cash",
                "evidenceKey": f"json.tarkov.dev:pve:trader:{trader['trader']}",
                "unitPriceRUB": int(trader["priceRUB"]),
                "missingReason": None,
                "traderId": str(trader["trader"]),
            }
            level = trader.get("minTraderLevel")
            if isinstance(level, int) and not isinstance(level, bool) and level >= 1:
                quote["requiredTraderLevel"] = level
            limit = trader.get("buyLimit")
            if isinstance(limit, int) and not isinstance(limit, bool) and limit >= 1:
                quote["buyLimit"] = limit
            unlock = trader.get("taskUnlock")
            if isinstance(unlock, str) and unlock:
                quote["taskUnlockId"] = unlock
            quotes.append(quote)
            continue
        quotes.append(
            {
                "itemId": item_id,
                "source": "flea",
                "evidenceKey": "json.tarkov.dev:pve:missing",
                "unitPriceRUB": None,
                "missingReason": "upstream_price_missing",
                "noFlea": True,
            }
        )
    return {
        "generationId": f"tarkov-dev-pve-economy-{source_sha256[:16]}",
        "catalogRevisionId": revision_id,
        "mode": "pve",
        "sourceFetchedAt": updated,
        "quotes": quotes,
    }


def _command(database: Path, arguments: list[str]) -> tuple[float, dict[str, Any]]:
    stdout, stderr = io.StringIO(), io.StringIO()
    started = time.perf_counter()
    code = run(
        ["--format", "json", "--db", str(database), *arguments],
        stdout=stdout,
        stderr=stderr,
    )
    elapsed = time.perf_counter() - started
    if code != 0:
        raise RuntimeError(
            f"command failed ({code}): {stderr.getvalue().splitlines()[-1:]}"
        )
    return elapsed, json.loads(stdout.getvalue())


def _peak_working_set_bytes() -> int | None:
    if os.name != "nt":
        return None

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32),
            ("PageFaultCount", ctypes.c_uint32),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(ProcessMemoryCounters),
        ctypes.c_uint32,
    )
    psapi.GetProcessMemoryInfo.restype = ctypes.c_int
    process = kernel32.GetCurrentProcess()
    if not psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
        return None
    return int(counters.PeakWorkingSetSize)


def _raw_solver_metrics(database: DatabaseManager) -> dict[str, object]:
    selector = SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION)
    snapshot = FrozenLoadoutSnapshotGateway(database).freeze(selector)
    request = OptimizeRequest(selector, OptimizeSpec(OPTIMIZE_ITEM_ID))
    operation = cast(
        OptimizeOperationModel, OptimizeModelBuilder().build(request, snapshot)
    )
    started = time.perf_counter()
    result = ProductionSolverAdapter().solve_full(
        operation.production_model,
        recoil_weight_milli=operation.recoil_weight_milli,
        constraints=operation.constraints,
        deadline=MonotonicDeadline.start(PER_COMMAND_LIMIT_SECONDS),
        stop_token=StopToken(),
    )
    elapsed = time.perf_counter() - started
    if result.solution is None:
        raise RuntimeError("raw solver did not return a solution")
    projection = cast(dict[str, object], operation.payload.to_dict()["projection"])
    metrics: dict[str, object] = {
        "rootItemId": OPTIMIZE_ITEM_ID,
        "reachableItemCount": int(projection["reachableItemCount"]),
        "slotCount": len(operation.production_model.slots),
        "reachableCandidateCount": len(operation.production_model.candidates),
        "selectedItemCount": len(result.solution.selected_item_ids),
        "exploredNodes": result.explored_nodes,
        "status": result.status.value,
        "seconds": round(elapsed, 6),
    }
    if metrics["reachableItemCount"] <= 1:
        raise RuntimeError("real weapon graph contains no reachable child items")
    if metrics["slotCount"] < 1 or metrics["reachableCandidateCount"] < 1:
        raise RuntimeError("real weapon graph did not exercise slots and candidates")
    if metrics["selectedItemCount"] < 1 or metrics["exploredNodes"] < 1:
        raise RuntimeError("raw solver did not select or explore a real candidate")
    if elapsed >= PER_COMMAND_LIMIT_SECONDS:
        raise RuntimeError("raw solver exceeded the local performance threshold")
    return metrics


def benchmark(
    source_path: Path,
    *,
    source_etag: str,
    expected_source_sha256: str,
    tested_commit: str,
    captured_at: str,
) -> dict[str, object]:
    source_bytes, archive_sha256 = _read_source(source_path)
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    if source_sha256 != expected_source_sha256:
        raise RuntimeError(
            f"source SHA-256 mismatch: expected {expected_source_sha256}, got {source_sha256}"
        )
    source = json.loads(source_bytes)
    catalog_payload, revision_id, adapter_diagnostics = _catalog_payload(
        source, source_sha256
    )
    economy_payload = _economy_payload(source, source_sha256, revision_id)
    with tempfile.TemporaryDirectory(prefix="m3-real-catalog-") as raw_directory:
        database_path = Path(raw_directory) / "benchmark.sqlite3"
        database = DatabaseManager(database_path)
        database.initialize()
        started = time.perf_counter()
        try:
            staged = stage_catalog(catalog_payload)
        except AppError as error:
            raise RuntimeError(
                json.dumps(error.as_dict(), ensure_ascii=False, sort_keys=True)
            ) from error
        stage_seconds = time.perf_counter() - started
        started = time.perf_counter()
        publication = CatalogRevisionPublisher(database).publish(staged)
        catalog_publish_seconds = time.perf_counter() - started
        started = time.perf_counter()
        economy_publication = EconomyGenerationPublisher(database).publish(
            economy_payload
        )
        economy_publish_seconds = time.perf_counter() - started
        raw_solver = _raw_solver_metrics(database)

        optimize_seconds, optimize = _command(
            database_path,
            [
                "loadout",
                "optimize",
                OPTIMIZE_ITEM_ID,
                "--mode",
                "pve",
                "--time-limit",
                "30",
            ],
        )
        preset_seconds, preset = _command(
            database_path,
            [
                "loadout",
                "preset",
                "--root",
                PRESET_ROOT_ITEM_ID,
                "--preset",
                DEFAULT_PRESET_ID,
                "--mode",
                "pve",
            ],
        )
        head_seconds, head = _command(
            database_path,
            [
                "loadout",
                "head",
                HELMET_ITEM_ID,
                "--mode",
                "pve",
                "--item",
                HEAD_ATTACHMENT_ITEM_ID,
                "--time-limit",
                "30",
            ],
        )
        sensitivity_seconds, sensitivity = _command(
            database_path,
            [
                "loadout",
                "sensitivity",
                OPTIMIZE_ITEM_ID,
                "--mode",
                "pve",
                "--build-mode",
                "full",
                "--axis",
                "budget",
                "--budget-boundary-count",
                "1",
                "--time-limit-seconds",
                "30",
            ],
        )
        command_samples = {
            "optimize": (optimize_seconds, optimize),
            "preset": (preset_seconds, preset),
            "head": (head_seconds, head),
            "sensitivity": (sensitivity_seconds, sensitivity),
        }
        for command, (elapsed, result) in command_samples.items():
            if result.get("status") not in {"OPTIMAL", "FEASIBLE"}:
                raise RuntimeError(f"{command} did not return a usable solution")
            if elapsed >= PER_COMMAND_LIMIT_SECONDS:
                raise RuntimeError(
                    f"{command} exceeded {PER_COMMAND_LIMIT_SECONDS:.0f}s threshold"
                )
        optimize_domain = cast(dict[str, Any], optimize["domain"])
        optimize_tree = cast(dict[str, Any], optimize_domain["tree"])
        optimize_solution = cast(dict[str, Any], optimize_domain["solution"])
        selected_item_count = len(
            cast(list[object], optimize_solution["selectedItemIds"])
        )
        selected_node_count = len(cast(list[object], optimize_tree["items"]))
        if selected_item_count < 1 or selected_node_count < 2:
            raise RuntimeError(
                "public optimize command did not select a nontrivial tree"
            )

        head_domain = cast(dict[str, Any], head["domain"])
        head_chain = cast(list[object], head_domain["attachmentChain"])
        if head_domain.get("compatible") is not True:
            raise RuntimeError("head benchmark pair is not compatible")
        if (
            head_domain.get("requestedItemIds") != [HEAD_ATTACHMENT_ITEM_ID]
            or not head_chain
        ):
            raise RuntimeError(
                "head benchmark did not resolve the requested attachment chain"
            )

        sensitivity_domain = cast(dict[str, Any], sensitivity["domain"])
        if sensitivity_domain.get("contract") != "loadout.sensitivity.v1":
            raise RuntimeError("sensitivity result contract is invalid")
        sensitivity_points = cast(list[dict[str, Any]], sensitivity_domain["points"])
        sensitivity_solver_runs = cast(
            list[dict[str, Any]], sensitivity_domain["solverRuns"]
        )
        approved_point_count = sum(
            row.get("approved") is True for row in sensitivity_points
        )
        if (
            len(sensitivity_points) < 1
            or len(sensitivity_solver_runs) < 1
            or approved_point_count < 1
        ):
            raise RuntimeError(
                "sensitivity benchmark did not produce approved solved points"
            )
        database_bytes = database_path.stat().st_size
    peak_bytes = _peak_working_set_bytes()
    return {
        "evidenceContract": "m3.real-catalog-benchmark.v1",
        "source": {
            "endpoint": UPSTREAM_ENDPOINT,
            "etag": source_etag,
            "sha256": source_sha256,
            "byteCount": len(source_bytes),
            "archivePath": source_path.as_posix(),
            "archiveSha256": archive_sha256,
        },
        "capturedAt": captured_at,
        "testedCommit": tested_commit,
        "environment": {
            "operatingSystem": platform.platform(),
            "python": platform.python_version(),
        },
        "invocation": {
            "arguments": sys.argv[1:],
            "source": source_path.as_posix(),
            "sourceEtag": source_etag,
            "expectedSourceSha256": expected_source_sha256,
            "testedCommit": tested_commit,
        },
        "catalog": {
            "revisionId": revision_id,
            "itemCount": publication.item_count,
            "relationshipCount": publication.relationship_count,
            "presetCount": len(catalog_payload["presets"]),
            "stageSeconds": round(stage_seconds, 6),
            "publishSeconds": round(catalog_publish_seconds, 6),
            "adapterDiagnostics": adapter_diagnostics,
        },
        "economy": {
            "generationId": economy_publication["generationId"],
            "quoteCount": economy_publication["quoteCount"],
            "publishSeconds": round(economy_publish_seconds, 6),
        },
        "commands": {
            "thresholdSeconds": PER_COMMAND_LIMIT_SECONDS,
            "optimize": {
                "seconds": round(optimize_seconds, 6),
                "status": optimize["status"],
                "rootItemId": OPTIMIZE_ITEM_ID,
                "selectedItemCount": selected_item_count,
                "selectedNodeCount": selected_node_count,
            },
            "preset": {"seconds": round(preset_seconds, 6), "status": preset["status"]},
            "head": {
                "seconds": round(head_seconds, 6),
                "status": head["status"],
                "helmetItemId": HELMET_ITEM_ID,
                "attachmentItemId": HEAD_ATTACHMENT_ITEM_ID,
                "compatible": head_domain["compatible"],
                "attachmentChainLength": len(head_chain),
            },
            "sensitivity": {
                "seconds": round(sensitivity_seconds, 6),
                "status": sensitivity["status"],
                "contract": sensitivity_domain["contract"],
                "rootItemId": OPTIMIZE_ITEM_ID,
                "pointCount": len(sensitivity_points),
                "approvedPointCount": approved_point_count,
                "solverRunCount": len(sensitivity_solver_runs),
            },
        },
        "rawSolver": raw_solver,
        "resource": {
            "databaseBytes": database_bytes,
            "processPeakWorkingSetBytes": peak_bytes,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--source-etag", required=True)
    parser.add_argument("--expected-source-sha256", required=True)
    parser.add_argument("--tested-commit", required=True)
    parser.add_argument(
        "--captured-at",
        default=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    args = parser.parse_args()
    print(
        json.dumps(
            benchmark(
                args.source,
                source_etag=args.source_etag,
                expected_source_sha256=args.expected_source_sha256,
                tested_commit=args.tested_commit,
                captured_at=args.captured_at,
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
