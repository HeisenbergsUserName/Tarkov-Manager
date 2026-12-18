"""Read-only, revision-bound presentation of computed game results."""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from math import floor
from pathlib import Path
from typing import Any

GAME_STATS = Path(__file__).with_name("game_stats.json")
type Document = dict[str, Any]


_published_stats: Document | None = None


def bind_public_stats(data: Document) -> None:
    """Called once in a new publisher or fork parent before it handles any request."""
    global _published_stats
    _published_stats = data


def supplement(revision: str) -> Document:
    data: Document = _published_stats if _published_stats is not None else json.loads(GAME_STATS.read_bytes())
    return data if data["revision"] == revision else {"items": {}, "groupSlots": {}}


def _brief_tree(domain: Document) -> Document:
    result = {"tree": domain["tree"]}
    if nodes := (domain.get("storage") or {}).get("nodes"):
        result["storage"] = {"nodes": nodes}
    return result


def brief_result(doc: Document) -> Document:
    """Keep only fields from the full JSON, preserving their paths and values."""
    domain = doc["domain"]
    if domain.get("tree"):
        return {"domain": _brief_tree(domain)}
    points = []
    for row in domain["points"]:
        point = {k: row[k] for k in ("axis", "pointIndex", "requestedValue", "status", "solutionId") if k in row}
        if row.get("pointPayload"):
            point["pointPayload"] = _brief_tree(row["pointPayload"])
        points.append(point)
    return {"domain": {"points": points}}


def _text(value: object) -> str:
    return str(value).replace("\r", " ").replace("\n", " ").replace("|", r"\|")


def _rub(value: int | None) -> str:
    return "缺价" if value is None else f"{value:,} ₽"


def _fixed(value: float, digits: int) -> str:
    # Match Number.toFixed on the same binary value in the attribute card.
    return str(Decimal.from_float(value).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def _core(tree: Document, stats: Document) -> tuple[str, str, str]:
    attrs = tree.get("attributes", {})
    scale = tree.get("attributeScale") or 1000
    base = stats.get(tree["rootItemId"], {})
    total = scale * 100
    modifier = total + attrs.get("recoil", 0)

    def axis(key: str) -> str:
        if base.get(key) is None:
            return "—"
        return f"{floor(abs(base[key] * modifier) * 10 / total + 0.5) / 10:.1f}"

    ergo = attrs.get("ergonomics")
    value = "—" if ergo is None else _fixed(ergo / scale, 2).rstrip("0").rstrip(".")
    return axis("recoilVertical"), axis("recoilHorizontal"), value


def _additional(tree: Document, stats: Document) -> list[str]:
    base = stats.get(tree["rootItemId"], {})
    parts = [stats.get(row["itemId"]) for row in tree["items"]]
    complete = bool(parts) and all(p is not None for p in parts)
    impact = sum((p or {}).get("centerOfImpact", 0) for p in parts) if complete else None
    distance = max((p or {}).get("sightingRange", 0) for p in parts) if complete else None
    weight = None
    if complete and all((p or {}).get("weight") is not None for p in parts):
        weight = sum(float((p or {})["weight"]) for p in parts)

    def prop(key: str, unit: str) -> str:
        return f"{base[key]}{unit}" if base.get(key) is not None else "—"

    return [
        f"- 射速 {prop('fireRate', ' 发/分')}",
        f"- 精度（估算） {_fixed(impact * 34.4, 2) + ' MOA' if impact else '—'}",
        f"- 观测距离 {str(distance) + ' m' if distance else '—'}",
        f"- 总重量 {_fixed(weight, 3) + ' kg' if weight is not None else '—'}",
        f"- 有效距离 {prop('effectiveDistance', ' m')}",
        f"- 最大耐久 {prop('maxDurability', '')}",
        f"- 物品数量 {len(parts)}",
    ]


def _structure(section: Document, names: dict[str, str], quote: Callable[[str], int | None], brief: bool) -> list[str]:
    storage = section.get("storage") or {}
    nodes = {n["itemId"]: n for n in storage.get("nodes", [])}
    batches = {b["batchId"]: b for b in storage.get("procurementBatches", [])}
    lines = []
    for item in sorted(section["tree"]["items"], key=lambda x: x["path"]):
        key = item["itemId"]
        line = "  " * item["path"].count("/") + "- " + _text(names.get(key, "未收录物品"))
        if not brief:
            node = nodes.get(key)
            batch = batches.get(node.get("procurementBatchId")) if node else None
            if storage.get("performanceOnly"):
                price = "未计价"
            elif batch and batch.get("quantity") == 1 and batch.get("sourceKind") == "route":
                price = _rub(batch["grossCostRUB"])
            else:
                if batch:
                    origin = "合并计价"
                elif not node or node.get("procurementBatchId"):
                    origin = "未单独计价"
                else:
                    origin = "已拥有" if node["parentInstanceId"] is None else "沿用"
                price = f"{origin}，单件参考价 {_rub(quote(key))}"
            line += f" · `{key}` · {price}"
        lines.append(line)
    return lines


def markdown_result(doc: Document, names: dict[str, str], quote: Callable[[str], int | None], *, brief: bool) -> str:
    context, domain = doc["context"], doc["domain"]
    stats = supplement(context["catalogRevision"])["items"]
    lines: list[str] = []
    if not brief:
        lines += [f"模式 **{context['mode'].upper()}** · 状态 **{doc['status']}**", ""]
        if domain.get("derivedFromSolutionId"):
            lines += ["> 当前方案经过同属性替换，已复验，不包含原方案的最优性证明。", ""]
        elif doc["partial"] or doc["incompleteReasons"]:
            lines += ["> 结果或最优性证明不完整。", ""]
    sections = {}
    if domain.get("tree"):
        sections[domain["tree"]["solutionId"]] = domain
    else:
        if not brief:
            lines += [
                "## 参数分析",
                "",
                "| 分析轴 | 条件 | 状态 | 支出 ₽ | 垂直后坐力 | 水平后坐力 | 人机工效 |",
                "|---|---:|---|---:|---:|---:|---:|",
            ]
        for pt in domain["points"]:
            section = pt.get("pointPayload")
            if section:
                sections.setdefault(pt["solutionId"], section)
            if not brief:
                axes = _core(section["tree"], stats) if section else ("—", "—", "—")
                fields = [pt["axis"], pt["requestedValue"], pt["status"], pt.get("costRUB"), *axes]
                lines.append("| " + " | ".join(_text(v) if v is not None else "—" for v in fields) + " |")
        if not brief:
            lines.append("")
    for index, section in enumerate(sections.values()):
        if index:
            lines += ["---", ""]
        tree = section["tree"]
        name = _text(names.get(tree["rootItemId"], "未收录物品"))
        vertical, horizontal, ergo = _core(tree, stats)
        lines += [f"# {name}", "", f"- 垂直后坐力 {vertical}", f"- 水平后坐力 {horizontal}", f"- 人机工效 {ergo}"]
        if not brief:
            lines += _additional(tree, stats)
            title = "参考价" if section.get("performanceOnly") else "整套支出"
            lines += ["", f"{title} **{_rub(tree.get('actualCostRUB'))}**"]
            if inc := section.get("incrementalCosts"):
                lines.append(f"- 采购 {_rub(inc['purchaseRUB'])}，拆件回收 {_rub(inc['removedRecoveryNetRUB'])}")
        lines += ["", "## 配装结构", "", *_structure(section, names, quote, brief), ""]
    return "\n".join(lines)
