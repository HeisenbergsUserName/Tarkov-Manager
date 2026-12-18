"""Check the 28 headset records against both extracts, CSV and the offline HTML."""

from pathlib import Path
from playwright.sync_api import sync_playwright
import csv
import json
import base64

here = Path(__file__).resolve().parent
web = here.parents[2] / "projects/webui"
shots = web / ".test-runs/head-mix-audit"
shots.mkdir(parents=True, exist_ok=True)
raw = {}
for path in ("carls", "wtt"):
    for k, v in json.loads((here / f"sources/{path}.json").read_bytes()).items():
        assert raw.get(k, v) == v
        raw[k] = v
with (here / "headset-mix.csv").open(encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
assert len(rows) == len(raw) == 28
assert len({r["同参组"] for r in rows}) == 15
for row in rows:
    assert all(float(row[f]) == v for f, v in raw[row["物品ID"]].items())
with sync_playwright() as pw:
    b = pw.chromium.launch(
        headless=True,
        executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",
    )
    try:
        p = b.new_page(viewport={"width": 2560, "height": 1440}, offline=True)
        err = []
        p.on("pageerror", lambda ex: err.append(str(ex)))
        p.on(
            "request",
            lambda req: (
                err.append(req.url[:35]) if req.url.startswith("http") else None
            ),
        )
        p.goto((here / "耳机混音参数对照.html").as_uri(), wait_until="networkidle")

        def click(target):
            target.evaluate("el=>el.click()")

        def change(selector, v):
            p.locator(selector).evaluate(
                "(el,x)=>{el.value=x;el.dispatchEvent(new Event('change'))}", v
            )

        def shot(name):
            p.wait_for_function(
                "()=>[...document.images].every(i=>i.complete&&i.naturalWidth>0)"
            )
            p.screenshot(path=shots / (name + ".png"))

        tabs = p.locator("[role=tab]")
        seen = set()
        for i in range(4):
            click(tabs.nth(i))
            if i == 0:
                shot("table")
            data = p.locator(
                "#matrix tbody tr"
            ).evaluate_all("""els=>els.map(el=>[el.dataset.key,el.querySelector('img').src.split(',')[1],
                [...el.querySelectorAll('[data-field]')].map(td=>[td.dataset.field,Number(td.innerText)])])""")
            assert len(data) == 28
            for k, blob, vs in data:
                assert (
                    base64.b64decode(blob)
                    == (web / "var/item-icons" / (k + ".webp")).read_bytes()
                )
                for f, v in vs:
                    assert raw[k][f] == v
                    seen.add((k, f))
            assert p.evaluate(
                "()=>[...document.querySelectorAll('#matrix td,#matrix th button')].every(x=>x.scrollWidth<=x.clientWidth+1)"
            )
            for col in range(2, 11):
                for _ in range(2):
                    click(p.locator("#matrix th button").nth(col))
                    values = p.locator(
                        f"#matrix tbody td:nth-child({col + 1})"
                    ).evaluate_all("els=>els.map(t=>Number(t.innerText))")
                    assert values == sorted(
                        values,
                        reverse=p.locator("th.sorted").get_attribute("aria-sort")
                        == "descending",
                    )
        assert len(seen) == 1008
        change("#where", "盔挂耳机")
        assert p.locator("#matrix tbody tr").count() == 5
        click(p.locator("#reset"))
        click(tabs.nth(4))
        assert p.locator("#compare tbody tr").count() == 36
        click(p.locator("#diff"))
        assert p.locator("#compare tbody tr").count() == 1
        assert "EQBand1Gain" in p.locator("#compare tbody").inner_text()
        change("#a", "0")
        change("#b", "4")
        assert p.locator("#compare .empty").is_visible()
        change("#a", "16")
        change("#b", "27")
        assert p.locator("#compare .different").count() == sum(
            x != raw[rows[27]["物品ID"]][f] for f, x in raw[rows[16]["物品ID"]].items()
        )
        shot("compare")
        click(tabs.nth(5))
        assert p.locator("#read").is_visible()
        assert not err, err
        print(
            "PASS 1008 values, 28 icons, 36 bidirectional sorts, headset filter, three A/B pairs, offline"
        )
    finally:
        b.close()
