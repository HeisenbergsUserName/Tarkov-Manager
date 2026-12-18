"""Validated, read-only import of explicitly selected legacy resource directories."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tarkov_optimizer_cli.catalog_publisher import (
    CatalogWriteRepository,
    LegacyCatalogItem,
    LegacyCatalogRevision,
)
from tarkov_optimizer_cli.database import DatabaseManager, utc_now
from tarkov_optimizer_cli.economy_publisher import (
    EconomyGeneration,
    EconomyWriteRepository,
    normalize_generation,
)
from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.legacy_economy_import import preflight_legacy_economy
from tarkov_optimizer_cli.settings import SettingsWriteRepository

INTEGER_FIELDS = frozenset(
    {
        "width",
        "height",
        "stackMaxSize",
        "basePrice",
        "lastLowPrice",
        "avg24hPrice",
        "low24hPrice",
        "high24hPrice",
        "lastOfferCount",
    }
)


@dataclass(frozen=True, slots=True)
class SourceFile:
    relative_path: str
    sha256: str
    domain: str
    disposition: str


@dataclass(frozen=True, slots=True)
class ItemRecord:
    item_id: str
    content_sha256: str
    source_path: str
    raw_json: str
    data: Mapping[str, Any]
    width: int | None
    height: int | None
    stack_max_size: int | None


@dataclass(frozen=True, slots=True)
class StagedImport:
    source_label: str
    manifest_hash: str
    files: tuple[SourceFile, ...]
    items: tuple[ItemRecord, ...]
    categories: tuple[tuple[str, str], ...]
    disabled_item_ids: tuple[str, ...]
    deferred_file_count: int
    ignored_file_count: int
    content_sha256: str
    numeric_content_sha256: str | None
    m2_eligible: bool
    economy_generations: tuple[EconomyGeneration, ...]
    economy_deferred_file_count: int
    economy_ignored_file_count: int


class LegacyImporter:
    """Build and atomically publish a catalog revision without modifying the source."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def inspect(self, source: Path) -> StagedImport:
        root = _validated_root(source)
        item_files, disabled_file, _deferred_count, ignored_count = _discover(root)
        if not item_files:
            raise validation_error(
                "legacy_items_missing",
                "给定目录中没有 items/**/*.json；没有可导入的 Catalog 数据。",
            )

        files: list[SourceFile] = []
        records: dict[str, ItemRecord] = {}
        categories: dict[str, str] = {}
        for item_file in item_files:
            relative = _relative_path(root, item_file)
            digest = _sha256_file(item_file)
            files.append(SourceFile(relative, digest, "catalog", "import"))
            payload = _load_json(item_file, relative)
            file_items = _items_from_payload(payload, relative)
            for item in file_items:
                record = _validate_item(item, relative)
                if len(file_items) == 1 and item_file.stem != "items" and item_file.stem != record.item_id:
                    raise validation_error(
                        "item_filename_mismatch",
                        "单物品 JSON 的文件名与 item id 不一致。",
                        file=relative,
                        itemId=record.item_id,
                    )
                existing = records.get(record.item_id)
                if existing is not None:
                    if existing.content_sha256 != record.content_sha256:
                        raise validation_error(
                            "duplicate_item_conflict",
                            "同一个 item id 出现了不同内容；整次导入已阻止。",
                            itemId=record.item_id,
                            firstFile=existing.source_path,
                            secondFile=relative,
                        )
                    continue
                records[record.item_id] = record
                _collect_categories(item, categories, relative)

        disabled_ids: tuple[str, ...] = ()
        if disabled_file is not None:
            relative = _relative_path(root, disabled_file)
            files.append(SourceFile(relative, _sha256_file(disabled_file), "settings", "import"))
            disabled_ids = _validate_disabled(_load_json(disabled_file, relative), relative)

        item_ids = frozenset(records)
        category_ids = frozenset(categories)
        _validate_references(records.values(), item_ids, category_ids)
        unknown_disabled = sorted(set(disabled_ids) - item_ids)
        if unknown_disabled:
            raise validation_error(
                "disabled_item_orphan",
                "禁用列表引用了 Catalog 中不存在的物品。",
                itemIds=unknown_disabled[:20],
                total=len(unknown_disabled),
            )

        ordered_items = tuple(records[key] for key in sorted(records))
        ordered_categories = tuple(sorted(categories.items()))
        content_sha256 = _catalog_content_hash(ordered_items, ordered_categories)
        m2_eligible = all(_has_verified_dimensions(record) for record in ordered_items)
        numeric_content_sha256 = _catalog_numeric_hash(ordered_items, ordered_categories) if m2_eligible else None
        catalog_item_ids = frozenset(records)
        economy = preflight_legacy_economy(
            root,
            catalog_revision_id=f"catalog-preflight-{content_sha256[:20]}",
            catalog_item_ids=catalog_item_ids,
        )
        if not economy.publishable:
            raise validation_error(
                "legacy_economy_blocked",
                "旧 Economy 配置未通过完整性检查；Catalog 与 Economy 均未写入。",
                diagnostics=[dict(value) for value in economy.diagnostics[:20]],
                blockedFileCount=economy.disposition_counts()["blocked"],
            )
        files.extend(SourceFile(row.relative_path, row.sha256, row.domain, row.disposition) for row in economy.files)
        ordered_files = tuple(sorted(files, key=lambda value: (value.relative_path, value.domain)))
        manifest_hash = _manifest_hash(ordered_files)
        revision_id = f"cat-{manifest_hash[:24]}"
        economy_generations = _bind_economy_generations(
            economy.publisher_payloads,
            catalog_revision_id=revision_id,
            catalog_item_ids=catalog_item_ids,
        )
        if economy_generations and not m2_eligible:
            raise validation_error(
                "catalog_revision_ineligible",
                "旧 Economy 配置只能与具有完整数值尺寸的 Catalog 一起迁移。",
                catalogRevisionId=revision_id,
            )
        economy_counts = economy.disposition_counts()
        return StagedImport(
            source_label=root.name,
            manifest_hash=manifest_hash,
            files=ordered_files,
            items=ordered_items,
            categories=ordered_categories,
            disabled_item_ids=disabled_ids,
            deferred_file_count=economy_counts["deferred"],
            ignored_file_count=ignored_count,
            content_sha256=content_sha256,
            numeric_content_sha256=numeric_content_sha256,
            m2_eligible=m2_eligible,
            economy_generations=economy_generations,
            economy_deferred_file_count=economy_counts["deferred"],
            economy_ignored_file_count=economy_counts["ignored"],
        )

    def run(self, source: Path, *, apply: bool) -> dict[str, Any]:
        staged = self.inspect(source)
        summary = self._summary(staged)
        if not apply:
            return {"status": "dry_run", "wouldWrite": False, **summary}
        return self._apply(staged, summary)

    def _apply(self, staged: StagedImport, summary: dict[str, Any]) -> dict[str, Any]:
        revision_id = f"cat-{staged.manifest_hash[:24]}"
        run_id = f"import-{staged.manifest_hash[:24]}"
        catalog = LegacyCatalogRevision(
            revision_id=revision_id,
            manifest_hash=staged.manifest_hash,
            source_label=staged.source_label,
            content_sha256=staged.content_sha256,
            numeric_content_sha256=staged.numeric_content_sha256,
            m2_eligible=staged.m2_eligible,
            items=tuple(
                LegacyCatalogItem(
                    item_id=record.item_id,
                    content_sha256=record.content_sha256,
                    source_path=record.source_path,
                    raw_json=record.raw_json,
                    data=record.data,
                    width=record.width,
                    height=record.height,
                    stack_max_size=record.stack_max_size,
                )
                for record in staged.items
            ),
            categories=staged.categories,
        )
        with self.database.write_session() as connection:
            existing = connection.execute(
                "SELECT run_id FROM platform_import_runs WHERE manifest_hash = ?",
                (staged.manifest_hash,),
            ).fetchone()
            if existing is not None:
                active = CatalogWriteRepository.active_for_source_manifest(connection, staged.manifest_hash)
                return {
                    "status": "unchanged",
                    "wouldWrite": False,
                    "addedItemRows": 0,
                    "revisionId": revision_id,
                    "active": bool(active),
                    **summary,
                }

            connection.execute("BEGIN IMMEDIATE")
            try:
                applied_at = utc_now()
                CatalogWriteRepository.publish_legacy(connection, catalog, created_at=applied_at)
                SettingsWriteRepository.replace_disabled_item_ids(
                    connection,
                    staged.disabled_item_ids,
                    updated_at=applied_at,
                )
                for generation in staged.economy_generations:
                    EconomyWriteRepository.insert_inactive(
                        connection,
                        generation,
                        source_label="legacy_versioned_config",
                        published_at=applied_at,
                    )
                    EconomyWriteRepository.activate(connection, generation)
                connection.execute(
                    "INSERT INTO platform_import_runs"
                    "(run_id, manifest_hash, source_label, status, item_count, disabled_count, applied_at) "
                    "VALUES (?, ?, ?, 'succeeded', ?, ?, ?)",
                    (
                        run_id,
                        staged.manifest_hash,
                        staged.source_label,
                        len(staged.items),
                        len(staged.disabled_item_ids),
                        applied_at,
                    ),
                )
                connection.executemany(
                    "INSERT INTO platform_import_files"
                    "(run_id, relative_path, sha256, domain, disposition) VALUES (?, ?, ?, ?, ?)",
                    [(run_id, item.relative_path, item.sha256, item.domain, item.disposition) for item in staged.files],
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return {
            "status": "applied",
            "wouldWrite": True,
            "addedItemRows": len(staged.items),
            "revisionId": revision_id,
            "active": True,
            **summary,
        }

    @staticmethod
    def _summary(staged: StagedImport) -> dict[str, Any]:
        return {
            "sourceLabel": staged.source_label,
            "manifestHash": staged.manifest_hash,
            "contentSha256": staged.content_sha256,
            "numericContentSha256": staged.numeric_content_sha256,
            "m2Eligible": staged.m2_eligible,
            "fileCount": len(staged.files),
            "itemCount": len(staged.items),
            "categoryCount": len(staged.categories),
            "disabledItemCount": len(staged.disabled_item_ids),
            "deferredToM2FileCount": staged.deferred_file_count,
            "ignoredOutputFileCount": staged.ignored_file_count,
            "economyGenerationCount": len(staged.economy_generations),
            "economyDeferredFileCount": staged.economy_deferred_file_count,
            "economyIgnoredFileCount": staged.economy_ignored_file_count,
            "phases": ["discover", "hash", "validate", "publish" if staged.items else "validate"],
        }


def _bind_economy_generations(
    payloads: Sequence[object],
    *,
    catalog_revision_id: str,
    catalog_item_ids: frozenset[str],
) -> tuple[EconomyGeneration, ...]:
    generations: list[EconomyGeneration] = []
    for wrapped in payloads:
        as_dict = getattr(wrapped, "as_dict", None)
        if not callable(as_dict):
            raise validation_error("legacy_economy_payload_invalid", "旧 Economy 预检结果无法绑定 Catalog。")
        payload = as_dict()
        if not isinstance(payload, dict):
            raise validation_error("legacy_economy_payload_invalid", "旧 Economy 预检结果必须是 object。")
        source_generation_id = payload.get("generationId")
        mode = payload.get("mode")
        if not isinstance(source_generation_id, str) or not isinstance(mode, str):
            raise validation_error("legacy_economy_payload_invalid", "旧 Economy generation identity 无效。")
        payload["catalogRevisionId"] = catalog_revision_id
        identity = hashlib.sha256(f"{source_generation_id}\0{catalog_revision_id}\0{mode}".encode()).hexdigest()
        payload["generationId"] = f"legacy-{mode}-{identity[:20]}"
        generations.append(
            normalize_generation(
                payload,
                expected_catalog_revision_id=catalog_revision_id,
                catalog_item_ids=catalog_item_ids,
            )
        )
    return tuple(sorted(generations, key=lambda value: (value.mode, value.generation_id)))


def _validated_root(source: Path) -> Path:
    try:
        root = source.expanduser().resolve(strict=True)
    except OSError as error:
        raise validation_error("legacy_source_missing", "旧资源目录不存在。") from error
    if not root.is_dir():
        raise validation_error("legacy_source_not_directory", "旧资源来源必须是目录。")
    if source.is_symlink():
        raise validation_error("legacy_path_escape", "旧资源根目录不能是符号链接。")
    return root


def _discover(root: Path) -> tuple[list[Path], Path | None, int, int]:
    items_root = root / "items"
    if items_root.is_symlink():
        raise validation_error("legacy_path_escape", "items 目录不能是符号链接。")
    item_files: list[Path] = []
    if items_root.is_dir():
        for directory, directories, filenames in os.walk(items_root, followlinks=False):
            current = Path(directory)
            for name in list(directories):
                candidate = current / name
                if candidate.is_symlink():
                    raise validation_error(
                        "legacy_path_escape",
                        "items 内不能包含符号链接目录。",
                        file=_relative_path(root, candidate),
                    )
            for name in filenames:
                candidate = current / name
                if candidate.is_symlink():
                    raise validation_error(
                        "legacy_path_escape",
                        "items 内不能包含符号链接文件。",
                        file=_relative_path(root, candidate),
                    )
                _assert_inside(root, candidate)
                if candidate.suffix.lower() == ".json":
                    item_files.append(candidate)

    disabled = root / "config" / "disabled_items.json"
    if disabled.is_symlink():
        raise validation_error("legacy_path_escape", "disabled_items.json 不能是符号链接。")
    disabled_file = disabled if disabled.is_file() else None
    if disabled_file is not None:
        _assert_inside(root, disabled_file)

    deferred: set[Path] = set()
    config = root / "config"
    if config.is_dir() and not config.is_symlink():
        deferred.update(path for path in config.glob("optimizer_prices*.json") if path.is_file())
        acquisition = config / "acquisition"
        if acquisition.is_dir() and not acquisition.is_symlink():
            deferred.update(path for path in acquisition.rglob("*") if path.is_file())
    output = root / "output"
    ignored = (
        sum(1 for path in output.rglob("*") if path.is_file()) if output.is_dir() and not output.is_symlink() else 0
    )
    return sorted(item_files), disabled_file, len(deferred), ignored


def _assert_inside(root: Path, candidate: Path) -> None:
    try:
        candidate.resolve(strict=True).relative_to(root)
    except (OSError, ValueError) as error:
        raise validation_error("legacy_path_escape", "旧资源路径逃出了所选目录。") from error


def _relative_path(root: Path, candidate: Path) -> str:
    try:
        return candidate.resolve(strict=False).relative_to(root).as_posix()
    except ValueError as error:
        raise validation_error("legacy_path_escape", "旧资源路径逃出了所选目录。") from error


def _load_json(path: Path, relative: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise validation_error("legacy_json_invalid", "旧资源 JSON 无法读取或解析。", file=relative) from error


def _items_from_payload(payload: Any, relative: str) -> list[Mapping[str, Any]]:
    values = payload if isinstance(payload, list) else [payload]
    if not values or any(not isinstance(value, dict) for value in values):
        raise validation_error("item_shape_invalid", "items JSON 必须是物品对象或物品对象数组。", file=relative)
    return values


def _validate_item(item: Mapping[str, Any], relative: str) -> ItemRecord:
    item_id = item.get("id")
    if not isinstance(item_id, str) or not item_id.strip():
        raise validation_error("item_id_invalid", "物品缺少非空字符串 id。", file=relative)
    for field in INTEGER_FIELDS:
        value = item.get(field)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise validation_error(
                "item_integer_invalid",
                "应为整数的物品字段出现了其他类型。",
                file=relative,
                itemId=item_id,
                field=field,
            )
    contains_items = item.get("containsItems")
    if isinstance(contains_items, list):
        for index, contained in enumerate(contains_items):
            if not isinstance(contained, dict) or "count" not in contained:
                continue
            count = contained["count"]
            if isinstance(count, bool) or not isinstance(count, int):
                raise validation_error(
                    "item_integer_invalid",
                    "应为整数的物品字段出现了其他类型。",
                    file=relative,
                    itemId=item_id,
                    field=f"containsItems[{index}].count",
                )
    raw_json = _canonical_json(item)
    return ItemRecord(
        item_id=item_id,
        content_sha256=hashlib.sha256(raw_json.encode("utf-8")).hexdigest(),
        source_path=relative,
        raw_json=raw_json,
        data=item,
        width=_verified_positive_integer(item.get("width")),
        height=_verified_positive_integer(item.get("height")),
        stack_max_size=_verified_positive_integer(item.get("stackMaxSize")),
    )


def _validate_disabled(payload: Any, relative: str) -> tuple[str, ...]:
    if not isinstance(payload, dict) or set(payload) != {"disabled_item_ids"}:
        raise validation_error("disabled_items_invalid", "禁用项文件必须只包含 disabled_item_ids。", file=relative)
    values = payload["disabled_item_ids"]
    if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
        raise validation_error("disabled_items_invalid", "disabled_item_ids 必须是非空字符串数组。", file=relative)
    if len(values) != len(set(values)):
        raise validation_error("disabled_items_duplicate", "禁用项列表包含重复 id。", file=relative)
    return tuple(sorted(values))


def _collect_categories(item: Mapping[str, Any], categories: dict[str, str], relative: str) -> None:
    for field in ("categories", "handbookCategories"):
        values = item.get(field, [])
        if values is None:
            continue
        if not isinstance(values, list):
            raise validation_error("category_shape_invalid", "物品类别必须是数组。", file=relative, field=field)
        for category in values:
            if not isinstance(category, dict) or not isinstance(category.get("id"), str) or not category["id"]:
                raise validation_error("category_shape_invalid", "物品类别缺少非空 id。", file=relative, field=field)
            category_id = str(category["id"])
            raw = _canonical_json(category)
            existing = categories.get(category_id)
            if existing is not None and existing != raw:
                raise validation_error(
                    "category_identity_conflict",
                    "同一个 category id 出现了不同内容。",
                    categoryId=category_id,
                )
            categories[category_id] = raw


def _validate_references(
    records: Iterable[ItemRecord],
    item_ids: frozenset[str],
    category_ids: frozenset[str],
) -> None:
    orphaned: list[dict[str, str]] = []
    total_count = 0
    counts_by_relation_type: dict[str, int] = {}
    for record in records:
        for relation_type, target_kind, target_id, slot_id in _relationships(record.data):
            known = target_id in (item_ids if target_kind == "item" else category_ids)
            if not known:
                total_count += 1
                counts_by_relation_type[relation_type] = counts_by_relation_type.get(relation_type, 0) + 1
                if len(orphaned) < 20:
                    orphaned.append(
                        {
                            "sourceItemId": record.item_id,
                            "relationType": relation_type,
                            "targetKind": target_kind,
                            "targetId": target_id,
                            "slotId": slot_id,
                        }
                    )
    if total_count:
        raise validation_error(
            "catalog_orphan_reference",
            "Catalog 关系引用了本次导入中不存在的目标。",
            totalCount=total_count,
            countsByRelationType=dict(sorted(counts_by_relation_type.items())),
            examples=orphaned,
        )


def _relationships(item: Mapping[str, Any]) -> Iterator[tuple[str, str, str, str]]:
    for field, relation in (
        ("containsItems", "contains"),
        ("conflictingItems", "conflicts"),
    ):
        for target in _target_ids(item.get(field)):
            yield relation, "item", target, ""
    properties = item.get("properties")
    if not isinstance(properties, dict):
        return
    for target in _target_ids(properties.get("allowedAmmo")):
        yield "allows_ammo", "item", target, ""
    slots = properties.get("slots")
    if not isinstance(slots, list):
        return
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        slot_id = slot.get("id")
        if not isinstance(slot_id, str) or not slot_id:
            continue
        filters = slot.get("filters")
        if not isinstance(filters, dict):
            continue
        for field, relation, kind in (
            ("allowedItems", "slot_allows", "item"),
            ("excludedItems", "slot_excludes", "item"),
            ("allowedCategories", "slot_allows", "category"),
            ("excludedCategories", "slot_excludes", "category"),
        ):
            for target in _target_ids(filters.get(field)):
                yield relation, kind, target, slot_id


def _target_ids(value: Any) -> Iterator[str]:
    if not isinstance(value, list):
        return
    for target in value:
        if isinstance(target, str) and target:
            yield target
        elif isinstance(target, dict):
            # Legacy preset contents use ``item`` while compatibility records use
            # ``id``.  Both are stable item identities in their respective schema.
            target_id = target.get("id", target.get("item"))
            if isinstance(target_id, str) and target_id:
                yield target_id


def _manifest_hash(files: Sequence[SourceFile]) -> str:
    payload = [{"relativePath": item.relative_path, "sha256": item.sha256, "domain": item.domain} for item in files]
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _verified_positive_integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 2_147_483_647:
        return None
    return value


def _has_verified_dimensions(record: ItemRecord) -> bool:
    return record.width is not None and record.height is not None and record.stack_max_size is not None


def _catalog_content_hash(
    items: Sequence[ItemRecord],
    categories: Sequence[tuple[str, str]],
) -> str:
    payload = {
        "schemaVersion": 1,
        "categories": [json.loads(raw_json) for _, raw_json in categories],
        "items": [json.loads(item.raw_json) for item in items],
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _catalog_numeric_hash(
    items: Sequence[ItemRecord],
    categories: Sequence[tuple[str, str]],
) -> str:
    payload = {
        "schemaVersion": 1,
        "categoryIds": [category_id for category_id, _ in categories],
        "items": [
            {
                "itemId": item.item_id,
                "width": item.width,
                "height": item.height,
                "stackMaxSize": item.stack_max_size,
            }
            for item in items
        ],
        "relationships": sorted(
            (
                record.item_id,
                relation_type,
                target_kind,
                target_id,
                slot_id,
            )
            for record in items
            for relation_type, target_kind, target_id, slot_id in _relationships(record.data)
        ),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
