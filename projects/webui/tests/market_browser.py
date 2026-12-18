import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from build_policies_browser import CHROME, service
from playwright.sync_api import sync_playwright

shots = Path(".test-runs/market-columns")
shots.mkdir(exist_ok=True)
item = "5448fee04bdc2dbc018b4567"
with tempfile.TemporaryDirectory(dir=".test-runs") as td:
    db = Path(td).resolve() / "price-test.db"
    with (
        closing(sqlite3.connect("file:../cli/var/tarkov_optimizer.db?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(db)) as dst,
    ):
        src.backup(dst)
    with service(db) as url, sync_playwright() as pw:
        b = pw.chromium.launch(headless=True, executable_path=CHROME)
        try:
            p = b.new_page(viewport={"width": 2560, "height": 1440}, locale="zh-CN")
            p.set_default_timeout(45000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("pageerror", lambda e: print(e, flush=True))
            p.goto(url + "#/market", wait_until="networkidle")
            f = p.locator(".mk-form")
            out = p.locator("#market-output")

            def check_columns():
                removed = {"产出", "单件到手", "跳蚤利润", "商人利润", "回收利润", "预计利润", "利润率"}
                assert removed.isdisjoint(out.locator("th").all_text_contents())
                main = out.locator(".mk-table > thead th").all_text_contents()
                assert {"获取报价", "单件手续费", "可信度"}.isdisjoint(main)
                assert out.locator(".mk-data .barter-link").count() == 0
                assert out.locator(".mk-more table").evaluate_all("""tables => tables.every(table =>
                    [...table.tHead.rows[0].cells].map(c=>c.textContent).join('|') === '获取渠道|获取报价')""")
                assert out.locator(".mk-table").evaluate("""table => {
                    const width = table.tHead.rows[0].cells.length;
                    return [...table.querySelectorAll('.mk-data')].every(row => row.cells.length === width)
                      && [...table.querySelectorAll('.mk-more > td')].every(cell => cell.colSpan === width)
                      && [...table.querySelectorAll('.mk-more table')].every(sub =>
                        [...sub.tBodies[0].rows].every(row => row.cells.length === sub.tHead.rows[0].cells.length));
                }""")

            def wait_for_table():
                p.locator(".mk-data, #market-output .condition-box.danger").first.wait_for()
                print(out.inner_text()[:180], flush=True)
                assert p.locator(".mk-data").count() > 0
                check_columns()

            def submit():
                previous = out.get_attribute("data-job-id")
                f.evaluate("f=>f.requestSubmit()")
                p.locator(f'#market-output:not([data-job-id="{previous}"])').wait_for()
                wait_for_table()

            def setval(k, v):
                f.locator("[data-field=" + k + "]").evaluate(
                    '(e,v)=>{e.value=v;e.dispatchEvent(new Event("change",{bubbles:true}))}', v
                )

            def fee_controls(form):
                center = form.locator("#field-intelligence_center_level")
                skill = form.locator("#field-hideout_management_level")
                assert center.is_visible() and not skill.is_visible()
                assert center.locator("option").all_text_contents() == [
                    "无情报中心",
                    "1级情报中心",
                    "2级情报中心",
                    "3级情报中心",
                ]
                assert skill.locator("option").all_text_contents() == [f"{i}级" for i in range(52)]
                change = "(e,v)=>{e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}))}"
                preview = form.locator("[data-fee-levels] output")
                for level in (1, 2, 3):
                    center.evaluate(change, level)
                    assert skill.is_visible() and skill.is_enabled()
                    assert skill.bounding_box()["x"] > center.bounding_box()["x"]
                    assert skill.bounding_box()["y"] == center.bounding_box()["y"]
                    assert preview.inner_text().endswith("30%" if level == 3 else " 0%")
                for level, discount in [(0, 30), (25, 37.5), (50, 45), (51, 45)]:
                    skill.evaluate(change, level)
                    assert preview.inner_text() == f"跳蚤手续费减免 {discount}%"
                center.evaluate(change, 0)
                assert skill.is_disabled() and not skill.is_visible()
                center.evaluate(change, 3)
                assert skill.input_value() == "51"
                assert form.evaluate("f=>f.scrollWidth<=f.clientWidth+1")

            def press(selector):
                p.locator(selector).first.evaluate("e=>e.click()")

            def shot(name):
                p.evaluate(
                    "Promise.all([...document.querySelectorAll('.mk-item img')]"
                    ".filter(i=>i.getBoundingClientRect().top<innerHeight).map(i=>i.decode()))"
                )
                p.screenshot(path=shots / (name + ".png"))

            def fits():
                return p.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth && "
                    "document.querySelector('.mk-list').scrollWidth<=document.querySelector('.mk-list').clientWidth"
                )

            wait_for_table()
            assert p.locator("#field-sale_price_basis").input_value() == "last_low"
            assert p.locator("#field-sale_price_basis option").all_text_contents() == ["最近最低价", "稳健历史价"]
            assert not p.locator("#field-sale_price_basis").is_visible()
            shot("default")
            jaeger = out.locator(".mk-more").filter(has_text="直购 · Jaeger LL4").first
            jaeger.evaluate("row => row.previousElementSibling.querySelector('.mk-route').click()")
            assert jaeger.is_visible()
            assert "易货 · Jaeger LL2" in jaeger.inner_text()
            assert jaeger.locator("tbody tr").count() == 3
            assert "跳蚤，直购 × 1，易货 × 1" in jaeger.evaluate("el=>el.previousElementSibling.innerText")
            assert jaeger.locator(".mk-estimate").inner_text() == "[预估成本120,000,000]"
            jaeger.screenshot(path=shots / "trader-names.png")
            assert not {"profit", "profit_rate"} & set(
                p.locator("#field-sort_by option").evaluate_all("xs=>xs.map(x=>x.value)")
            )
            assert not f.locator("[data-field^=min_profit]").count()
            setval("sort_by", "offer_count")
            submit()
            job = out.get_attribute("data-job-id")
            for size in ["small", "large", "medium"]:
                press("[data-scale=" + size + "]")
                shot(size)
                print(size, fits(), p.locator(".mk-icon img").count(), flush=True)
                assert fits()
                check_columns()
                assert (p.locator(".mk-icon img").count() == 0) == (size == "small")
                assert out.get_attribute("data-job-id") == job
            press(".mk-route")
            assert p.locator(".mk-more:visible").count() == 1
            shot("routes")
            press('[data-step="1"]')
            assert "2 /" in p.locator(".mk-pages").inner_text()
            press(".mk-form summary")
            depth = f.locator("select#field-max_depth")
            assert depth.evaluate("e=>e.labels[0].textContent") == "易货递归上限"
            assert depth.input_value() == "1"
            assert depth.locator("option").all_text_contents() == ["0", "1", "2", "3"]
            shot("advanced")
            f.locator("#pick-query").evaluate("(e,q)=>e.value=q", item)
            setval("max_depth", "0")
            setval("basis", "acquisition_cost")
            submit()
            assert out.locator(".mk-more .barter-link").count() == 1
            assert out.locator(".mk-data td").nth(1).inner_text() == "15,530"
            setval("max_depth", "1")
            submit()
            assert out.locator(".mk-data td").nth(1).inner_text() == "11,000"
            setval("basis", "last_low")
            fee_controls(f)
            submit()
            assert "手续费减免 45%" in out.inner_text()
            shot("fee-levels")
            press(".mk-route")
            quote = out.locator(".mk-more:visible .barter-quote")
            assert "× 1" in quote.inner_text() and "[预估成本11,000]" in quote.inner_text()
            assert quote.locator(".barter-link").get_attribute("href") == "#/items?itemId=59e361e886f774176c10a2a5"
            material = out.locator(".mk-more:visible .barter-link")
            material.evaluate("el=>el.focus({preventScroll:true})")
            tooltip = p.locator(".barter-tip")
            tooltip.wait_for()
            assert tooltip.inner_text() == "预期单价 11,000 ₽"
            shot("barter")
            material.evaluate("el=>el.blur()")
            setval("sale_price_basis", "robust_history")
            submit()
            assert "历史报价不足" in out.inner_text()
            setval("view", "flea_to_trader")
            assert not f.locator("[data-fee-levels]").is_visible()
            submit()
            assert "易货" in out.locator(".mk-data").first.inner_text()
            assert "跳蚤直购" in out.locator(".mk-more").first.text_content()
            p.goto(url + "#/items?tab=sell&itemId=" + item, wait_until="networkidle")
            p.locator(".price-output[data-job-status=succeeded]").wait_for()
            print(p.locator(".price-output").inner_text()[:230], flush=True)
            shot("sale")
            output = p.locator(".price-output")
            assert "缺失价格" not in output.inner_text()
            sell = p.locator("#form-price-sell")
            assert sell.locator("#field-sale_price_basis").input_value() == "last_low"
            assert sell.locator("#field-sale_price_basis").evaluate("e=>!!e.closest('details')")
            assert sell.locator("#field-flea_sell_price").count() == 0
            sell.locator(":scope > details").evaluate("el=>el.open=true")
            fee_controls(sell)
            sell.evaluate("e=>e.requestSubmit()")
            output.get_by_text("减免 45%", exact=False).first.wait_for()
            assert "手续费" in output.inner_text()
            sell.locator("#field-sale_price_basis").evaluate("e=>e.value='robust_history'")
            sell.evaluate("e=>e.requestSubmit()")
            output.get_by_text("历史报价不足", exact=False).first.wait_for()
            assert "缺失价格" in output.locator("tbody tr").first.inner_text()
            assert "缺失价格" not in output.locator("tbody tr").last.inner_text()
            p.goto(url + "#/items?tab=route&itemId=" + item, wait_until="networkidle")
            p.locator(".price-output[data-job-status=succeeded]").wait_for()
            assert p.locator("#form-price-route select#field-max_depth").input_value() == "1"
            material = p.locator(".price-output table .barter-link").first
            assert material.get_attribute("data-unit-price") == "预期单价 11,000 ₽"
            material.evaluate("el=>el.click()")
            p.wait_for_url("**/#/items?itemId=59e361e886f774176c10a2a5")
            p.locator("#item-detail .card-title").filter(has_text="过氧化氢").wait_for()
            for tab in ("preset", "sensitivity"):
                p.goto(url + "#/loadouts?tab=" + tab, wait_until="networkidle")
                form = p.locator(f'form[data-command="loadout/{tab}"]')
                form.locator(":scope > details.schema-drawer").evaluate("el=>el.open=true")
                if tab == "sensitivity":
                    assert not form.locator("[data-fee-levels]").is_visible()
                    form.locator("#field-build_mode").evaluate(
                        "e=>{e.value='incremental';e.dispatchEvent(new Event('change',{bubbles:true}))}"
                    )
                fee_controls(form)
                if tab == "sensitivity":
                    form.locator("#field-axis").evaluate(
                        "e=>{e.value='weight';e.dispatchEvent(new Event('change',{bubbles:true}))}"
                    )
                    assert not form.locator("[data-fee-levels]").is_visible()
            assert not errors, errors
        finally:
            b.close()
