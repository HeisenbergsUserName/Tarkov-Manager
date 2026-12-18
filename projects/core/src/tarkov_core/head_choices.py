"""Shared head slots and their reachable attachments from the active catalog."""

from typing import Any

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO

# Equipment positions are game categories, not the CLI's overlapping semantic roles.
HEADWEAR = "5a341c4086f77401f2541505"
FACE_COVER = "5a341c4686f77469e155819e"
EYEWEAR = "5448e5724bdc2ddf718b4568"
HEADPHONES = "5645bcb74bdc2ded0b8b4578"
HELMET_HEADSET = "6ae86a506eb374e787058932"
SLOT_LABELS = {
    "6ae875046ff1388359032d4c": "面屏",
    "6ae8750562ae418575032d4e": "附加护甲",
    "6ae87505f242b88c62032d4d": "盔罩",
    HELMET_HEADSET: "盔挂耳机",
    "5a2c3a9486f774688b05e574": "夜视仪",
    "5d21f59b6dbe99052b54ef83": "热成像仪",
    "55818b224bdc2dde698b456f": "支架",
    "55818b084bdc2d5b648b4571": "照明",
    "55818b164bdc2ddc698b456c": "战术设备",
}


def _position(item: CatalogItemDTO) -> str | None:
    cats = item.category_ids
    if HEADPHONES in cats and HELMET_HEADSET not in cats:
        return "ears"
    if HEADWEAR in cats:
        return "head"
    if FACE_COVER in cats:
        return "face"
    if EYEWEAR in cats:
        return "eyes"
    return None


def head_choices(visible: list[CatalogItemDTO]) -> dict[str, dict[str, Any]]:
    """Expose only this subgraph. Keep disabled items for explanations in the picker."""
    items = {row.item_id: row for row in visible if "preset" not in row.item_types}
    roots = {key: pos for key, row in items.items() if (pos := _position(row))}
    pending = list(roots)
    result: dict[str, dict[str, Any]] = {}
    while pending:
        key = pending.pop()
        if key in result:
            continue
        row = items[key]
        slots = []
        if roots.get(key) in ("head", None):
            for slot in row.slots:
                ids = sorted((set(slot.allowed_item_ids) - set(slot.excluded_item_ids)) & items.keys())
                categories = {cat for child in ids for cat in items[child].category_ids}
                label = " / ".join(title for cat, title in SLOT_LABELS.items() if cat in categories)
                slots.append({"id": slot.slot_id, "label": label or "附件", "ids": ids})
                pending.extend(ids)
        result[key] = {
            "position": roots.get(key),
            "slots": slots,
            "categories": row.category_ids,
            "blockedCategories": row.conflicting_category_ids,
            "blockedSlots": row.conflicting_slot_ids,
            "blockedItems": row.conflicting_item_ids,
        }
    return result


def layers_for(item: dict[str, Any]) -> list[dict[str, Any]]:
    props = item.get("properties") or {}
    slots = props.get("armorSlots") or []
    layers = []
    # Native slots supersede both summary levels, including the top-level zero placeholders.
    for part in slots or [props]:
        grade = part.get("class")
        if not grade:
            continue
        xyz = [part.get("ricochet" + axis) for axis in "XYZ"]
        if any(n is None for n in xyz) and any(n is not None for n in xyz):
            raise ValueError("Partial ricochet parameters")
        layers.append(
            {
                "part": part.get("nameId") if slots else None,
                "grade": grade,
                "zones": [z.removeprefix("Collider Type ") for z in part.get("zones") or []],
                "material": part["armorMaterial" if slots else "material"],
                "durability": part.get("durability"),
                "blunt": part.get("bluntThroughput"),
                "xyz": xyz if xyz[0] is not None else None,
            }
        )
    return layers
