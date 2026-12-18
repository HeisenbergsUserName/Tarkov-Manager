"""Revision-bound Tarkov.dev protection facts for the desktop head equipment panel."""

import json
import math
from pathlib import Path
from typing import Any

PROTECTION_FILE = Path(__file__).with_name("head_protection.json")
ZONES = frozenset({"ParietalHead", "BackHead", "Ears", "Eyes", "HeadCommon", "Jaw", "NeckFront", "NeckBack"})


def _number(value: object) -> bool:
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def _valid_layer(row: dict[str, Any]) -> bool:
    xyz = row["xyz"]
    return (
        type(row["grade"]) is int
        and 1 <= row["grade"] <= 6
        and isinstance(row["zones"], list)
        and set(row["zones"]) <= ZONES
        and isinstance(row["material"], str)
        and (row["part"] is None or isinstance(row["part"], str))
        and all(row[key] is None or _number(row[key]) for key in ("durability", "blunt"))
        and (xyz is None or (isinstance(xyz, list) and len(xyz) == 3 and all(_number(n) for n in xyz)))
    )


def protection_options(revision: str, digest: str, head_ids: set[str], path: Path = PROTECTION_FILE) -> dict[str, Any]:
    """A stale or incomplete map must not make equipment appear unprotected."""
    try:
        doc = json.loads(path.read_bytes())
        if doc["source"] != "json.tarkov.dev":
            return {"status": "invalid"}
        if (doc["revision"], doc["contentDigest"]) != (revision, digest):
            return {"status": "stale"}
        items = doc["items"]
        if not isinstance(items, dict) or items.keys() != head_ids:
            return {"status": "invalid"}
        for layers in items.values():
            if not isinstance(layers, list) or not all(_valid_layer(row) for row in layers):
                return {"status": "invalid"}
        return {"status": "ok", "items": items}
    except FileNotFoundError:
        return {"status": "missing"}
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        return {"status": "invalid"}
