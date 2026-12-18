"""Translate the three public JSON feeds into the same validated core publisher contracts."""

import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any

UPSTREAM_ENDPOINT = "https://json.tarkov.dev/pve/items"
MODES = {"pve": "pve", "pvp": "regular", "pvps": "pvp-season"}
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
        if _properties(item).get("propertiesType") in {"ItemPropertiesHelmet", "ItemPropertiesHeadwear"}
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


def _catalog_payload(source: dict[str, Any]) -> dict[str, Any]:
    data = source.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        raise TypeError("input is not a json.tarkov.dev items envelope")
    items: dict[str, dict[str, Any]] = data["items"]
    categories: dict[str, dict[str, Any]] = data.get("itemCategories", {})
    attachments = _head_attachment_ids(items)
    semantic_category = {role: f"m3-real-semantic-{role}" for role in HEAD_ROLES}
    published_slot_ids = {
        str(slot["id"]) for item in items.values() for slot in _properties(item).get("slots") or []
    }
    projected_items: list[dict[str, object]] = []
    for item_id in sorted(items):
        item = items[item_id]
        properties = _properties(item)
        attributes: dict[str, int] = {}
        ergonomics = _scaled(properties.get("ergonomics"))
        recoil = properties.get("recoilModifier")
        if ergonomics is not None:
            attributes["ergonomics"] = ergonomics
        if type(recoil) in (int, float):
            attributes["recoil"] = round(Decimal(str(recoil)) * 100_000)
        slots = []
        for slot in properties.get("slots") or []:
            filters = slot.get("filters", {})
            slots.append(
                {
                    "slotId": str(slot["id"]),
                    "required": bool(slot.get("required", False)),
                    "allowedItemIds": sorted(str(value) for value in filters.get("allowedItems") or []),
                    "excludedItemIds": sorted(str(value) for value in filters.get("excludedItems") or []),
                }
            )
        roles = _semantic_roles(item, attachments)
        normalized_name = str(item.get("normalizedName") or item_id).replace("-", " ")
        source_conflicting_slots = [str(value) for value in item.get("conflictingSlotIds") or []]
        closed_conflicting_slots = [
            value for value in source_conflicting_slots if value in published_slot_ids
        ]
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
                    str(value["item"]) for value in item.get("containsItems") or [] if isinstance(value, dict)
                ),
                "conflictingItemIds": sorted(str(value) for value in item.get("conflictingItems") or []),
                "allowedAmmoItemIds": sorted(
                    str(value) for value in properties.get("allowedAmmo") or [] if value in items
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
            "parentCategoryId": str(category["parent"]) if category.get("parent") else None,
        }
        for category_id, category in sorted(categories.items())
    ]
    projected_categories.extend({"categoryId": semantic_category[role]} for role in HEAD_ROLES)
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
    payload: dict[str, object] = {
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
            "roles": [{"role": role, "categoryId": semantic_category[role]} for role in HEAD_ROLES],
        },
    }
    return payload


def positive(value):
    return type(value) is int and value > 0


def restrictions(offer):
    return {
        "requiredTraderLevel": offer.get("minTraderLevel"),
        "taskUnlockId": offer.get("taskUnlock"),
        "buyLimit": offer.get("buyLimit"),
    }


def unique_barters(offers):
    """Only the opaque listing ID and ingredient order are irrelevant."""
    seen = set()
    for offer in sorted(offers, key=lambda o: o["id"]):
        terms = {k: v for k, v in offer.items() if k != "id"}
        terms["requiredItems"] = sorted(
            terms["requiredItems"], key=lambda item: json.dumps(item, sort_keys=True)
        )
        key = json.dumps(terms, sort_keys=True, separators=(",", ":"))
        if key not in seen:
            seen.add(key)
            yield offer


def flea_scans(data):
    """The item-level updated timestamp can change without a new flea scan."""
    if not data["fleaMarket"]["enabled"]:
        return []
    return [
        {
            "itemId": key,
            "source": "flea",
            "observedAt": row["lastScan"],
            "unitPriceRUB": row["lastLowPrice"],
            "offerCount": row.get("lastOfferCount"),
        }
        for key, row in data["items"].items()
        if row.get("lastScan") and positive(row.get("lastLowPrice")) and "noFlea" not in row.get("types", ())
    ]


def economy(data, barters, mode, endpoint, revision, fetched_at, snapshot_id):
    quotes, trade_ins, normalized_barters = [], [], []
    counts = Counter()
    flea = data["fleaMarket"]
    source = f"json.tarkov.dev:{endpoint}"
    for item_id, item in sorted(data["items"].items()):
        prohibited = not flea["enabled"] or "noFlea" in item.get("types", ())
        low = item.get("lastLowPrice")
        mean = item.get("avg24hPrice")
        value = None if prohibited else low if positive(low) else mean if positive(mean) else None
        offer_count = item.get("lastOfferCount")
        min_level = item.get("minLevelForFlea")
        quotes.append(
            {
                "itemId": item_id,
                "source": "flea",
                "evidenceKey": f"{source}:flea",
                "unitPriceRUB": value,
                "missingReason": None
                if value is not None
                else ("flea_prohibited" if prohibited else "upstream_price_missing"),
                "noFlea": prohibited,
                "lastLowPriceRUB": low if not prohibited and positive(low) else None,
                "avg24hPriceRUB": mean if not prohibited and positive(mean) else None,
                "offerCount": offer_count if type(offer_count) is int and offer_count >= 0 else None,
                "minPlayerLevel": max(flea["minPlayerLevel"], min_level or 0),
            }
        )
        counts["pricedFleaItems"] += value is not None
        groups = defaultdict(set)
        for offer in item.get("buyFromTrader") or ():
            if not positive(offer.get("priceRUB")) or offer.get("buyLimit") == 0:
                counts["unusableTraderBuys"] += 1
                continue
            key = (offer["trader"], offer.get("minTraderLevel"), offer.get("taskUnlock"))
            groups[key].add((offer["priceRUB"], offer.get("buyLimit")))
        for (trader, level, task), prices in groups.items():
            # The API supplies no stable offer ID to distinguish two conflicting offers
            # with the same trader, level and unlock. Do not grant capacity twice.
            if len(prices) != 1:
                counts["ambiguousTraderBuyGroups"] += 1
                continue
            price, limit = next(iter(prices))
            quotes.append(
                {
                    "itemId": item_id,
                    "source": "trader_cash",
                    "evidenceKey": f"{source}:buy:{trader}:{level or 0}:{task or 'none'}",
                    "unitPriceRUB": price,
                    "traderId": trader,
                    "requiredTraderLevel": level,
                    "taskUnlockId": task,
                    "buyLimit": limit,
                }
            )
        seen_sell_offers = set()
        for offer in item.get("sellToTrader") or ():
            ru, currency = offer.get("priceRUB"), offer.get("currency")
            if not positive(ru) or not currency:
                continue
            trader, original = offer["trader"], offer.get("price")
            key = (trader, currency, ru, original)
            if key in seen_sell_offers:
                continue
            seen_sell_offers.add(key)
            trade_ins.append(
                {
                    "offerId": f"{item_id}:{trader}:{currency}:{ru}:{original}",
                    "itemId": item_id,
                    "traderId": trader,
                    "currency": currency,
                    "priceRUB": ru,
                    "originalPrice": original if positive(original) else None,
                    "legal": True,
                }
            )
    distinct = list(unique_barters(barters))
    counts["duplicateBarters"] = len(barters) - len(distinct)
    for offer in distinct:
        inputs, output = offer["requiredItems"], offer["offeredItem"]
        if any(item.get("attributes") for item in (output, *inputs)):
            counts["bartersWithUnsupportedItemAttributes"] += 1
            continue
        if any(not positive(item.get("count")) for item in (output, *inputs)):
            counts["bartersWithUnsupportedQuantities"] += 1
            continue
        quantities = Counter()
        for item in inputs:
            quantities[item["item"]] += item["count"]
        normalized_barters.append(
            {
                "barterId": offer["id"],
                "outputItemId": output["item"],
                "outputCount": output["count"],
                "traderId": offer["trader"],
                "requirements": [
                    {"itemId": item_id, "quantity": count} for item_id, count in sorted(quantities.items())
                ],
                **restrictions(offer),
            }
        )
    payload = {
        "generationId": f"tarkov-dev-live-{mode}-{snapshot_id}",
        "catalogRevisionId": revision,
        "mode": mode,
        "sourceFetchedAt": fetched_at,
        "quotes": quotes,
        "priceHistory": flea_scans(data),
        "barters": normalized_barters,
        "traderSellOffers": trade_ins,
    }
    counts.update(quotes=len(quotes), barters=len(normalized_barters), traderSellOffers=len(trade_ins))
    return payload, dict(counts)


def catalog(packages, translations):
    base = packages["pve"]["data"]
    if len(base["items"]) < 1000 or not base["itemCategories"]:
        raise ValueError("Incomplete game catalog")

    def comparable(item, field):
        value = item.get(field)
        if field == "properties" and isinstance(value, dict) and isinstance(value.get("allowedAmmo"), list):
            # The feed can permute this set between otherwise identical modes.
            return {**value, "allowedAmmo": sorted(value["allowedAmmo"])}
        return value

    # Mode-specific quotes never enter the common catalog identity.
    for mode, document in packages.items():
        other = document["data"]
        if other["items"].keys() != base["items"].keys() or other["itemCategories"] != base["itemCategories"]:
            raise ValueError(f"Catalog indexes differ for {mode}")
        for key, item in other["items"].items():
            if item["id"] != key or any(
                comparable(item, field) != comparable(base["items"][key], field)
                for field in (
                    "properties",
                    "categories",
                    "conflictingCategories",
                    "conflictingItems",
                    "conflictingSlotIds",
                    "containsItems",
                    "types",
                    "width",
                    "height",
                    "stackMaxSize",
                )
            ):
                raise ValueError(f"Catalog facts differ for {mode}")
    data = _catalog_payload(packages["pve"])
    for entry in data["items"]:
        key = entry["itemId"]
        prices = {doc["data"]["items"][key].get("basePrice") for doc in packages.values()}
        if len(prices) == 1 and positive(value := next(iter(prices))):
            entry["basePrice"] = value
        for lang, locale in (("en", "en"), ("zh", "zh-CN")):
            labels = translations[lang]["data"]
            name = labels.get(key + " Name")
            short = labels.get(key + " ShortName")
            if isinstance(name, str) and name.strip():
                entry["texts"][locale] = {"name": name}
                if isinstance(short, str) and short.strip():
                    entry["texts"][locale]["shortName"] = short
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    data["revisionId"] = "public-" + hashlib.sha256(raw).hexdigest()[:24]
    return data


def stats(revision, items):
    rows, roles = {}, {}
    for key, item in items.items():
        if not {"gun", "mods", "weapon"}.intersection(item["types"]):
            continue
        props = _properties(item)
        for slot in props.get("slots") or ():
            for role in ("mod_muzzle", "mod_handguard", "mod_stock"):
                name = slot.get("nameId") or ""
                if name == role or name.startswith(role + "_"):
                    roles[slot["id"]] = role
        rows[key] = {
            field: value
            for field in (
                "centerOfImpact",
                "effectiveDistance",
                "fireRate",
                "maxDurability",
                "recoilHorizontal",
                "recoilVertical",
                "sightingRange",
                "capacity",
                "weight",
            )
            if type(value := props.get(field, item.get(field))) in (int, float)
        }
    return {"revision": revision, "items": rows, "groupSlots": roles}
