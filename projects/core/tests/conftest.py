from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.fixture
def legacy_source_factory(tmp_path: Path) -> Callable[[], Path]:
    def create() -> Path:
        root = tmp_path / "legacy-fixture"
        category = {"id": "category-root", "name": "Root", "parent": ""}
        item_a = {
            "id": "fixture-a",
            "name": "甲物品",
            "shortName": "甲",
            "description": "测试物品 A",
            "width": 1,
            "height": 1,
            "basePrice": 100,
            "stackMaxSize": 1,
            "categories": [category],
            "containsItems": [],
            "conflictingItems": [{"id": "fixture-a"}],
            "properties": {"slots": [], "allowedAmmo": []},
            "localizations": {
                "zh-CN": {"name": "甲物品", "shortName": "甲", "description": "测试物品 A"},
                "en": {"name": "Item A", "shortName": "A", "description": "Fixture A"},
            },
        }
        item_b = {
            "id": "fixture-b",
            "name": "乙物品",
            "shortName": "乙",
            "width": 1,
            "height": 2,
            "basePrice": 200,
            "lastLowPrice": None,
            "categories": [category],
            "containsItems": [{"id": "fixture-a"}],
            "conflictingItems": [],
            "properties": {
                "allowedAmmo": ["fixture-a"],
                "slots": [
                    {
                        "id": "slot-main",
                        "filters": {
                            "allowedItems": [{"id": "fixture-a"}],
                            "excludedItems": ["fixture-a"],
                            "allowedCategories": ["category-root"],
                            "excludedCategories": ["category-root"],
                        },
                    }
                ],
            },
        }
        write_json(root / "items" / "category-root" / "fixture-a.json", item_a)
        write_json(root / "items" / "category-root" / "fixture-b.json", item_b)
        write_json(root / "items" / "duplicates" / "fixture-a.json", item_a)
        write_json(root / "config" / "disabled_items.json", {"disabled_item_ids": ["fixture-b"]})
        write_json(root / "config" / "optimizer_prices.json", {"deferred": True})
        write_json(root / "config" / "acquisition" / "pve.json", {"deferred": True})
        write_json(root / "output" / "old-result.json", {"ignored": True})
        return root

    return create
