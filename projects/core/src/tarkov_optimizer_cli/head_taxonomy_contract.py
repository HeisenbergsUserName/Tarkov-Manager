"""Canonical, dependency-free contract for signed head taxonomy facts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Final

HEAD_TAXONOMY_ROLES: Final[tuple[str, ...]] = (
    "attachment",
    "eye_coverage",
    "face_cover",
    "headset",
    "headset_blocking",
    "helmet",
    "night_vision",
    "thermal",
)
HEAD_TAXONOMY_ROLE_SET: Final[frozenset[str]] = frozenset(HEAD_TAXONOMY_ROLES)


def head_taxonomy_content_sha256(
    *,
    catalog_revision: str,
    catalog_content_sha256: str,
    taxonomy_version: str,
    categories_by_role: Mapping[str, tuple[str, ...]],
) -> str:
    """Return the canonical taxonomy identity bound to one Catalog revision."""
    canonical = {
        "catalogContentSha256": catalog_content_sha256,
        "catalogRevision": catalog_revision,
        "categories": {role: list(categories_by_role[role]) for role in sorted(categories_by_role)},
        "taxonomyVersion": taxonomy_version,
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


__all__ = [
    "HEAD_TAXONOMY_ROLES",
    "HEAD_TAXONOMY_ROLE_SET",
    "head_taxonomy_content_sha256",
]
