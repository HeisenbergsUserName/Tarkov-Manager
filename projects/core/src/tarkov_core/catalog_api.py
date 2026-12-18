"""Shared read-only catalog lookups for both HTTP hosts."""

from pathlib import Path

from tarkov_optimizer_cli.database import DatabaseManager


class CatalogViews:
    db: Path

    def catalog_manager(self) -> DatabaseManager:
        return DatabaseManager(self.db)

    def catalog_roots(self, locale: str) -> list[dict[str, object]]:
        """Return the small, mode-independent name index for the active game catalog."""
        if not self.db.is_file():
            return []
        with self.catalog_manager().read_session() as connection:
            rows = connection.execute(
                "SELECT t.item_id, t.locale, t.name, t.short_name FROM catalog_texts t "
                "JOIN catalog_revisions r ON r.revision_id=t.revision_id AND r.active=1 "
                "WHERE EXISTS (SELECT 1 FROM catalog_item_types k "
                "WHERE k.revision_id=t.revision_id AND k.item_id=t.item_id AND k.item_type IN ('gun','weapon')) "
                "AND EXISTS (SELECT 1 FROM catalog_slots s WHERE s.revision_id=t.revision_id AND s.item_id=t.item_id) "
                "ORDER BY t.item_id, t.locale",
            ).fetchall()
        names: dict[str, dict[str, tuple[str, str]]] = {}
        for row in rows:
            names.setdefault(row["item_id"], {})[row["locale"]] = (row["name"], row["short_name"])
        items: list[dict[str, object]] = []
        for item_id, translations in names.items():
            name, short = translations.get(locale) or translations.get("en") or next(iter(translations.values()))
            labels = dict.fromkeys(label for pair in translations.values() for label in pair if label)
            items.append({"itemId": item_id, "name": name, "shortName": short, "labels": list(labels)})
        return items

    def presets(self, root: str, locale: str) -> list[dict[str, object]]:
        if not root or not self.db.is_file():
            return []
        with self.catalog_manager().read_session() as connection:
            rows = connection.execute(
                "SELECT p.preset_id, p.is_default, COALESCE(t.name, en.name, p.preset_id) AS name "
                "FROM catalog_presets AS p "
                "JOIN catalog_revisions AS r ON r.revision_id=p.revision_id AND r.active=1 "
                "LEFT JOIN catalog_texts AS t ON t.revision_id=p.revision_id "
                "AND t.item_id=p.preset_id AND t.locale=? "
                "LEFT JOIN catalog_texts AS en ON en.revision_id=p.revision_id "
                "AND en.item_id=p.preset_id AND en.locale='en' "
                "WHERE p.base_item_id=? ORDER BY p.is_default DESC, name, p.preset_id LIMIT 200",
                (locale, root),
            ).fetchall()
        return [{"id": row["preset_id"], "name": row["name"], "isDefault": bool(row["is_default"])} for row in rows]

    def item_labels(self, item_ids: list[str], locale: str, revision: str | None) -> dict[str, object]:
        unique = sorted(set(item_ids))
        if len(unique) > 64 or any(not item_id or len(item_id) > 128 for item_id in unique):
            raise ValueError("物品标签查询超出允许范围。")
        if not unique or not self.db.is_file():
            return {"items": [], "catalogRevision": revision}
        with self.catalog_manager().read_session() as connection:
            if revision is None:
                active = connection.execute("SELECT revision_id FROM catalog_revisions WHERE active=1").fetchone()
                revision = str(active[0]) if active is not None else None
            placeholders = ", ".join("?" for _ in unique)
            rows = connection.execute(
                "SELECT i.item_id, COALESCE(t.name, en.name, i.item_id) AS name, "
                "COALESCE(t.short_name, en.short_name) AS short_name "
                "FROM catalog_items AS i LEFT JOIN catalog_texts AS t ON t.revision_id=i.revision_id "
                "AND t.item_id=i.item_id AND t.locale=? "
                "LEFT JOIN catalog_texts AS en ON en.revision_id=i.revision_id "
                "AND en.item_id=i.item_id AND en.locale='en' "
                f"WHERE i.revision_id=? AND i.item_id IN ({placeholders}) ORDER BY i.item_id",
                (locale, revision, *unique),
            ).fetchall()
        return {
            "catalogRevision": revision,
            "items": [{"itemId": row["item_id"], "name": row["name"], "shortName": row["short_name"]} for row in rows],
        }
