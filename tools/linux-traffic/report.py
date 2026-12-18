"""SSH-only usage summary. Run with the system Python on the host."""

import argparse
import json
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path

DB = Path("/var/lib/linux-traffic/access.sqlite3")
LOCAL = timezone(timedelta(hours=8))
LABELS = {
    "home": "首页",
    "preset": "预设计算",
    "market": "跳蚤市场",
    "sensitivity": "参数分析",
    "head": "头部兼容",
    "route": "获取成本",
    "sell": "出售收益",
    "search": "物品查询",
    "history": "市场历史",
    "catalog": "目录",
    "asset": "静态资源/HEAD",
    "other": "其他请求",
    "solve": "从零计算",
    "variants": "同属性比较（含自动）",
    "replace": "替换计算",
    "optimize": "配装页显示",
    "blocked": "禁用名单页显示",
    "mode": "切换模式",
    "language": "切换语言",
    "block": "禁用",
    "unblock": "解除禁用",
    "select": "选择替换",
    "restore": "恢复原方案",
    "details": "展开详情",
    "copy_details": "复制详情",
    "copy_link": "复制链接",
}
API = ("solve", "variants", "replace")


def stamp(t):
    return datetime.fromtimestamp(t, LOCAL).strftime("%Y-%m-%d %H:%M:%S")


def summarize(db, hours, ip, limit, recent):
    end = int(time.time())
    start = end - hours * 3600
    where = "ts BETWEEN ? AND ?"
    args = [start, end]
    if ip:
        where += " AND ip=?"
        args.append(str(ip))
    counts = Counter()
    outcomes = defaultdict(Counter)
    visitors = defaultdict(Counter)
    days = defaultdict(Counter)
    ips, homes = set(), set()
    day_ips = defaultdict(set)
    last = {}
    sql = f"""SELECT date(ts,'unixepoch','+8 hours'),ip,action,outcome,count(*),max(ts)
              FROM access WHERE {where} GROUP BY 1,2,3,4"""
    for day, addr, action, outcome, n, ts in db.execute(sql, args):
        ips.add(addr)
        counts[action] += n
        outcomes[action][outcome] += n
        days[day]["requests"] += n
        if action == "home" and outcome == "ok":
            homes.add(addr)
            day_ips[day].add(addr)
            days[day]["pv"] += n
        if action in API:
            days[day][action] += n
        if action not in ("asset", "catalog", "other"):
            visitors[addr][action] += n
            last[addr] = max(last.get(addr, 0), ts)
    for day, row in days.items():
        row["home_ips"] = len(day_ips[day])
    top = sorted(visitors, key=lambda addr: (-sum(visitors[addr].values()), addr))[:limit]
    entries = db.execute(
        f"""SELECT ts,ip,action,status,outcome,ms FROM access WHERE {where}
                            ORDER BY ts DESC,rowid DESC LIMIT ?""",
        [*args, recent],
    )
    traffic = [
        {"interface": iface, "samples": points, "received_bytes": rx, "sent_bytes": tx}
        for iface, points, rx, tx in db.execute(
            "SELECT interface,count(*),sum(rx),sum(tx) FROM traffic WHERE ts BETWEEN ? AND ? GROUP BY interface ORDER BY interface",
            (start, end),
        )
    ]
    return {
        "network": traffic,
        "start": stamp(start),
        "end": stamp(end),
        "requests": sum(counts.values()),
        "ips": len(ips),
        "pv": outcomes.get("home", {}).get("ok", 0),
        "home_ips": len(homes),
        "dropped_total": db.execute("SELECT dropped FROM health WHERE id=1").fetchone()[0],
        "daily": days,
        "actions": outcomes,
        "visitors": [{"ip": addr, "last": stamp(last[addr]), "calls": visitors[addr]} for addr in top],
        "recent": [[stamp(ts), *row] for ts, *row in entries],
    }


def show(data):
    print(f"北京时间 {data['start']} 至 {data['end']}")
    print(
        f"共 {data['requests']} 次请求，{data['ips']} 个来源 IP，首页 PV {data['pv']}，首页独立 IP {data['home_ips']}，累计丢弃 {data['dropped_total']} 条"
    )
    for row in data["network"]:
        print(
            f"网卡 {row['interface']}  接收 {row['received_bytes']:,} B  发送 {row['sent_bytes']:,} B  样本 {row['samples']}"
        )
    print("\n日期         总请求  首页PV  首页IP  从零计算  同属性比较  替换计算")
    for day, row in data["daily"].items():
        print(day, *(f"{row.get(key, 0):8}" for key in ("requests", "pv", "home_ips", *API)))
    print("\n功能调用与结果")
    for key, name in LABELS.items():
        row = data["actions"].get(key, {})
        if row or key in API:
            print(name, sum(row.values()), " ".join(f"{k}={v}" for k, v in row.items()))
    print("\n按 IP 汇总（不计静态资源、目录和其他请求）")
    for visitor in data["visitors"]:
        print(
            visitor["ip"], visitor["last"], " ".join(f"{LABELS[k]}={v}" for k, v in visitor["calls"].items())
        )
    if data["recent"]:
        print("\n北京时间 IP 功能 HTTP 状态 耗时")
        for ts, addr, action, status, outcome, ms in data["recent"]:
            print(ts, addr, LABELS[action], status, outcome, f"{ms}ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--ip", type=ip_address)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--recent", type=int, default=0)
    parser.add_argument("--json", action="store_true")
    a = parser.parse_args()
    if not (1 <= a.hours <= 720 and 0 <= a.limit <= 10000 and 0 <= a.recent <= 10000):
        parser.error("hours 1..720, limit/recent 0..10000")
    with closing(sqlite3.connect(a.database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN")
        result = summarize(db, a.hours, a.ip, a.limit, a.recent)
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        show(result)


if __name__ == "__main__":
    main()
