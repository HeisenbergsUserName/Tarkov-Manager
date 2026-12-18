"""Read-only browser acceptance against a staged or released market."""

import argparse
from pathlib import Path

from check_browser import CHROME, tunnel
from playwright.sync_api import sync_playwright

AUDIT = """mode => {
    const app = window.TarkovApp;
    const rows = app.store.getJob('market/radar:' + mode).result.result.rows;
    const tasks = new Map(app.ui.tasks.filter(t=>t.mode===mode).map(t=>[t.id, t.name]));
    let complete = 0, missing = 0, locked = 0, taskItem = null;
    const check = (ok, msg) => {if (!ok) throw Error(msg)};
    for (const row of rows) {
        let prior = 0;
        check(!('unitFeeRUB' in row || 'confidence' in row),'main fields');
        for(const q of row.routes) {
            check(q.acquisitionCostRUB >= prior, 'order');
            prior = q.acquisitionCostRUB;
            check(!('traderResale' in q || 'fleaSale' in q || 'recommendedExit' in q),'extra fields');
            if(q.taskUnlockId) {
                check(tasks.get(q.taskUnlockId), 'missing task name');
                locked++;
                taskItem ||= [row.itemId, tasks.get(q.taskUnlockId)];
            }
            if(q.routeType !== 'barter') continue;
            const full = q.inputs.every(part=>part.expectedUnitPriceRUB>0);
            const cost = full ? q.inputs.reduce((a,b)=>a+b.quantity*b.expectedUnitPriceRUB,0) : 0;
            check(q.estimateComplete===full && q.acquisitionCostRUB===cost, 'estimate');
            if(full) complete++; else missing++;
        }
    }
    for (const id of ['5c110624d174af029e69734c','6acc4e8fada0d6309902b04d']) {
        const row=rows.find(r=>r.itemId===id);
        check(row.routes.filter(q=>q.routeType==='barter').length===1, 'duplicate');
    }
    return {size:rows.length, complete, missing, locked, taskItem};
}"""


def check(page, url, folder):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(90000)
    page.goto(url + "/#/market", wait_until="domcontentloaded")
    for mode in ["pve", "pvp", "pvps"]:
        if mode != "pve":
            page.locator(f'[data-global-mode="{mode}"]').evaluate("b=>b.click()")
        page.wait_for_function(
            """mode=>['succeeded','failed'].includes(
            window.TarkovApp?.store?.getJob('market/radar:'+mode)?.status)""",
            arg=mode,
        )
        assert page.locator(".mk-data").count(), page.locator("#market-output").inner_text()[:190]
        result = page.evaluate(AUDIT, mode)
        assert result["size"] > 1000 and result["complete"] and result["locked"]
        print(mode, result, flush=True)
        if mode == "pve":
            assert page.locator(".mk-table > thead th").all_text_contents() == [
                "物品",
                "最近最低价",
                "挂单",
                "商人回收价",
                "获取渠道",
                "建议卖给",
            ]
            task_id, task_name = result["taskItem"]
            for key, expected in [
                ("5c110624d174af029e69734c", "易货 · Jaeger LL2"),
                ("6acc4e8fada0d6309902b04d", "易货 · Therapist LL1"),
                (task_id, "[完成" + task_name + "]"),
            ]:
                old = page.locator("#market-output").get_attribute("data-job-id")
                page.locator(".mk-form").evaluate(
                    """(f,key)=>{
                    f.querySelector('#pick-query').value=key;
                    f.requestSubmit();
                }""",
                    key,
                )
                page.locator(f'#market-output:not([data-job-id="{old}"]) .mk-route').first.evaluate(
                    "b=>b.click()"
                )
                detail = page.locator(".mk-more:visible")
                assert detail.locator("th").all_text_contents() == ["获取渠道", "获取报价"]
                assert expected in detail.inner_text(), detail.inner_text()[:220]
                print(detail.inner_text()[:220], flush=True)
                page.locator(".mk-table").screenshot(path=folder / (key + ".png"))
            old = page.locator("#market-output").get_attribute("data-job-id")
            page.locator(".mk-form #pick-query").evaluate("q=>{q.value=''; q.form.requestSubmit()}")
            page.locator(f'#market-output:not([data-job-id="{old}"]) .mk-pages [data-step]').first.wait_for()
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tunnel", type=int, required=True)
    port = parser.parse_args().tunnel
    folder = Path(".test-runs") / ("market-stage" if port else "market-live")
    folder.mkdir(parents=True, exist_ok=True)
    with tunnel(port) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)
        try:
            check(browser.new_page(viewport={"width": 2560, "height": 1440}, locale="zh-CN"), base, folder)
        finally:
            browser.close()
