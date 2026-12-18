"""Fail-closed relational provider for versioned head-equipment taxonomy facts."""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from dataclasses import dataclass
from typing import Final, Protocol

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import data_error
from tarkov_optimizer_cli.head_taxonomy_contract import (
    HEAD_TAXONOMY_ROLE_SET,
    head_taxonomy_content_sha256,
)
from tarkov_optimizer_cli.loadout_head import HeadTaxonomy

_ROLE_FIELDS: Final[tuple[tuple[str, str], ...]] = (
    ("helmet", "helmet_categories"),
    ("attachment", "attachment_categories"),
    ("headset", "headset_categories"),
    ("face_cover", "face_cover_categories"),
    ("night_vision", "night_vision_categories"),
    ("thermal", "thermal_categories"),
    ("eye_coverage", "eye_coverage_categories"),
    ("headset_blocking", "headset_blocking_categories"),
)
_ROLES: Final[frozenset[str]] = HEAD_TAXONOMY_ROLE_SET
_REQUIRED_TABLE_COLUMNS: Final[dict[str, frozenset[str]]] = {
    "catalog_head_taxonomies": frozenset(
        {
            "revision_id",
            "taxonomy_version",
            "catalog_content_sha256",
            "content_sha256",
            "declared_roles_json",
            "complete",
        }
    ),
    "catalog_head_taxonomy_roles": frozenset({"revision_id", "role", "category_id"}),
}


@dataclass(frozen=True, slots=True)
class VersionedHeadTaxonomy:
    """Immutable taxonomy projection pinned to one computation context."""

    context_identity: str
    catalog_revision: str
    catalog_content_sha256: str
    taxonomy_version: str
    taxonomy_content_sha256: str
    taxonomy: HeadTaxonomy

    def as_dict(self) -> dict[str, object]:
        field_by_role = dict(_ROLE_FIELDS)
        categories = {role: sorted(getattr(self.taxonomy, field_by_role[role])) for role in sorted(field_by_role)}
        return {
            "contextIdentity": self.context_identity,
            "catalogRevision": self.catalog_revision,
            "catalogContentSha256": self.catalog_content_sha256,
            "taxonomyVersion": self.taxonomy_version,
            "taxonomyContentSha256": self.taxonomy_content_sha256,
            "categories": categories,
        }


class HeadTaxonomyProvider(Protocol):
    """Port used by the Loadout head application use case."""

    def load(
        self,
        context: ComputationContext,
        *,
        require_active: bool = True,
    ) -> VersionedHeadTaxonomy: ...


class RelationalHeadTaxonomyProvider:
    """Load only explicit, complete, content-addressed Catalog taxonomy roles."""

    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def load(
        self,
        context: ComputationContext,
        *,
        require_active: bool = True,
    ) -> VersionedHeadTaxonomy:
        with self.database.read_session() as connection:
            _require_context_schema(connection, context)
            _require_contract(connection)
            catalog = connection.execute(
                "SELECT active,m2_eligible,content_sha256,category_conflicts_complete,"
                "slot_conflicts_complete FROM catalog_revisions WHERE revision_id = ?",
                (context.catalog_revision,),
            ).fetchone()
            if catalog is None:
                raise data_error(
                    "head_taxonomy_catalog_missing",
                    "计算上下文引用的 Catalog revision 不存在。",
                )
            is_active = _stored_boolean(catalog["active"], field="catalog_revisions.active")
            if require_active and not is_active:
                raise data_error(
                    "head_taxonomy_catalog_stale",
                    "计算上下文引用的 Catalog revision 已不再 active。",
                )
            catalog_digest = str(catalog["content_sha256"])
            if not _stored_boolean(catalog["m2_eligible"], field="catalog_revisions.m2_eligible") or not _is_sha256(
                catalog_digest
            ):
                raise data_error(
                    "head_taxonomy_catalog_unsigned",
                    "Catalog revision 没有可验证的规范化内容身份。",
                )
            missing_capabilities = tuple(
                name
                for name, complete in (
                    ("category_conflicts", catalog["category_conflicts_complete"]),
                    ("slot_conflicts", catalog["slot_conflicts_complete"]),
                )
                if not _stored_boolean(complete, field=f"catalog_revisions.{name}_complete")
            )
            if missing_capabilities:
                raise data_error(
                    "head_taxonomy_catalog_capability_missing",
                    "Catalog revision 缺少头部兼容所需的完整关系事实。",
                    missingCapabilities=missing_capabilities,
                )
            header = connection.execute(
                "SELECT taxonomy_version,catalog_content_sha256,content_sha256,"
                "declared_roles_json,complete FROM catalog_head_taxonomies WHERE revision_id = ?",
                (context.catalog_revision,),
            ).fetchone()
            if header is None:
                raise data_error(
                    "head_taxonomy_missing",
                    "Catalog revision 没有发布头部装备 taxonomy。",
                )
            rows = connection.execute(
                "SELECT role,category_id FROM catalog_head_taxonomy_roles "
                "WHERE revision_id = ? ORDER BY role,category_id",
                (context.catalog_revision,),
            ).fetchall()
            category_ids = {
                str(row[0])
                for row in connection.execute(
                    "SELECT category_id FROM catalog_categories WHERE revision_id = ?",
                    (context.catalog_revision,),
                )
            }

        return _project(
            context=context,
            catalog_digest=catalog_digest,
            header=header,
            rows=rows,
            catalog_category_ids=category_ids,
        )


def _require_context_schema(connection: sqlite3.Connection, context: ComputationContext) -> None:
    actual = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if context.schema_version != actual:
        raise data_error(
            "head_taxonomy_context_schema_mismatch",
            "计算上下文的 schema version 与数据库不一致。",
            expectedSchemaVersion=context.schema_version,
            actualSchemaVersion=actual,
        )


def _require_contract(connection: sqlite3.Connection) -> None:
    missing_tables: list[str] = []
    missing_columns: dict[str, tuple[str, ...]] = {}
    for table, required in _REQUIRED_TABLE_COLUMNS.items():
        columns = {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}
        if not columns:
            missing_tables.append(table)
            continue
        absent = tuple(sorted(required - columns))
        if absent:
            missing_columns[table] = absent
    if missing_tables or missing_columns:
        raise data_error(
            "head_taxonomy_contract_missing",
            "当前 schema 尚未提供显式的头部装备 taxonomy 数据合同。",
            missingTables=tuple(sorted(missing_tables)),
            missingColumns=missing_columns,
        )


def _project(
    *,
    context: ComputationContext,
    catalog_digest: str,
    header: sqlite3.Row,
    rows: list[sqlite3.Row],
    catalog_category_ids: set[str],
) -> VersionedHeadTaxonomy:
    if not _stored_boolean(header["complete"], field="catalog_head_taxonomies.complete"):
        raise data_error("head_taxonomy_incomplete", "头部装备 taxonomy 未声明为完整。")
    version = _stable_text(header["taxonomy_version"])
    bound_digest = str(header["catalog_content_sha256"])
    if bound_digest != catalog_digest:
        raise data_error(
            "head_taxonomy_catalog_binding_mismatch",
            "头部装备 taxonomy 与当前 Catalog 内容身份不一致。",
        )
    declared_roles = _declared_roles(header["declared_roles_json"])
    if declared_roles != _ROLES:
        raise data_error(
            "head_taxonomy_roles_incomplete",
            "头部装备 taxonomy 没有显式声明全部语义角色。",
            missingRoles=tuple(sorted(_ROLES - declared_roles)),
            unknownRoles=tuple(sorted(declared_roles - _ROLES)),
        )

    by_role: dict[str, list[str]] = {role: [] for role in _ROLES}
    seen: set[tuple[str, str]] = set()
    for row in rows:
        role = _stable_text(row["role"])
        category_id = _stable_text(row["category_id"])
        if role not in _ROLES:
            raise data_error("head_taxonomy_role_unknown", "头部装备 taxonomy 包含未知语义角色。", role=role)
        if category_id not in catalog_category_ids:
            raise data_error(
                "head_taxonomy_category_orphan",
                "头部装备 taxonomy 引用了 Catalog 中不存在的 category。",
                role=role,
                categoryId=category_id,
            )
        pair = (role, category_id)
        if pair in seen:
            raise data_error("head_taxonomy_duplicate", "头部装备 taxonomy 包含重复映射。")
        seen.add(pair)
        by_role[role].append(category_id)

    normalized = {role: tuple(sorted(values)) for role, values in by_role.items()}
    row_roles = frozenset(role for role, values in normalized.items() if values)
    if row_roles != _ROLES or declared_roles != row_roles:
        raise data_error(
            "head_taxonomy_roles_incomplete",
            "头部装备 taxonomy 关系行没有覆盖全部已声明语义角色。",
            missingRoles=tuple(sorted(_ROLES - row_roles)),
            unknownRoles=tuple(sorted(row_roles - _ROLES)),
        )
    actual_digest = head_taxonomy_content_sha256(
        catalog_revision=context.catalog_revision,
        catalog_content_sha256=catalog_digest,
        taxonomy_version=version,
        categories_by_role=normalized,
    )
    stored_digest = str(header["content_sha256"])
    if not _is_sha256(stored_digest) or stored_digest != actual_digest:
        raise data_error(
            "head_taxonomy_content_tampered",
            "头部装备 taxonomy 的关系数据与已发布内容身份不一致。",
        )

    values = {field_name: frozenset(normalized[role]) for role, field_name in _ROLE_FIELDS}
    taxonomy = HeadTaxonomy(**values)
    return VersionedHeadTaxonomy(
        context_identity=context.identity,
        catalog_revision=context.catalog_revision,
        catalog_content_sha256=catalog_digest,
        taxonomy_version=version,
        taxonomy_content_sha256=stored_digest,
        taxonomy=taxonomy,
    )


def _declared_roles(value: object) -> frozenset[str]:
    try:
        decoded = json.loads(str(value))
    except json.JSONDecodeError as error:
        raise data_error("head_taxonomy_roles_invalid", "头部装备 taxonomy 角色声明无法解析。") from error
    if not isinstance(decoded, list) or any(not isinstance(role, str) for role in decoded):
        raise data_error("head_taxonomy_roles_invalid", "头部装备 taxonomy 角色声明格式无效。")
    roles = tuple(_stable_text(role) for role in decoded)
    if len(roles) != len(set(roles)):
        raise data_error("head_taxonomy_roles_invalid", "头部装备 taxonomy 角色声明包含重复项。")
    return frozenset(roles)


def _stable_text(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or value != unicodedata.normalize("NFKC", value)
    ):
        raise data_error("head_taxonomy_value_invalid", "头部装备 taxonomy 包含无效标识。")
    return value


def _stored_boolean(value: object, *, field: str) -> bool:
    if type(value) is not int or value not in (0, 1):
        raise data_error(
            "head_taxonomy_boolean_invalid",
            "头部 taxonomy 依赖的数据库布尔值无效。",
            field=field,
        )
    return value == 1


def _is_sha256(value: str) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)


__all__ = [
    "HeadTaxonomyProvider",
    "RelationalHeadTaxonomyProvider",
    "VersionedHeadTaxonomy",
    "head_taxonomy_content_sha256",
]
