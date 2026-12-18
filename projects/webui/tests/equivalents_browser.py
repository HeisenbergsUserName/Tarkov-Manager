"""Exercise the real node picker and solver on a temporary synthetic game catalog."""

import json
import tempfile
from pathlib import Path

from build_policies_browser import open_form, service, submit
from loadout_browser import CHROME, PROJECT
from playwright.sync_api import Page, sync_playwright

SERVER = """
import json
import sys
from pathlib import Path
from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli import loadout_display
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_webui.server import main

manager = DatabaseManager(Path(sys.argv[1]))
manager.initialize()
def item(key, name, points, slots=()):
    return dict(itemId=key, types=['gun' if key=='box' else 'mods'], width=1,height=1,stackMaxSize=1,
                texts={'en': {'name': name}},
                scaledAttributes={'ergonomics': points*1000, 'recoil': -10000 if key=='box' else 0},
                slots=[dict(slotId=s,required=True,allowedItemIds=ids,excludedItemIds=[]) for s,ids in slots])
items = [
    item('box','测试本体',0,[('outer',['a','b'])]),
    item('a','外层甲',6,[('inner-a',['c','d'])]),
    item('b','外层乙',7,[('inner-b',['e','f'])]),
    item('c','子项甲一',4), item('d','子项甲二',4),
    item('e','子项乙一',3), item('f','子项乙二',3),
]
for suffix in ['a1','a2']:
    sample=item('1234567890abcdef123456'+suffix, '测试条目'+suffix, 0, [('sample-'+suffix,['c'])])
    sample['types']=['gun']
    sample['texts']['en']['shortName']='Demo-'+suffix
    extra=item('abcdef1234567890123456'+suffix, '测试可选'+suffix, 0)
    extra['texts']['en']['shortName']='Part-'+suffix
    sample['slots'][0]['allowedItemIds'].append(extra['itemId'])
    items.extend([sample,extra])
CatalogRevisionPublisher(manager).publish(stage_catalog(dict(
    revisionId='sample',categoryConflictsComplete=True,slotConflictsComplete=True,
    loadoutAttributesComplete=True,attributeScale=1000,items=items)))
for mode in ('pve','pvp'):
    EconomyGenerationPublisher(manager).publish(dict(
        generationId='prices-'+mode,catalogRevisionId='sample',mode=mode,sourceFetchedAt='2026-12-14T00:00:00Z',
        quotes=[dict(itemId=k,source='flea',unitPriceRUB=v) for k,v in
                dict(box=777,a=100,b=200,c=20,d=40,e=90,f=30).items()]))
# This synthetic revision has one explicitly tagged slot. Both child slots are ordinary.
stats={i['itemId']:{'weight':0.5} for i in items}
stats['box'].update(recoilHorizontal=160, recoilVertical=65, fireRate=600, maxDurability=100,
                    centerOfImpact=0.05, sightingRange=250, effectiveDistance=450)
stats['e']['weight']=0.75
loadout_display.GAME_STATS=Path(sys.argv[1]).with_suffix('.stats.json')
loadout_display.GAME_STATS.write_text(json.dumps(dict(revision='sample',items=stats,groupSlots={'outer':'test'})))
sys.exit(main(['--db', sys.argv[1], '--port', '0']))
"""


def inspect_options(page: Page, anchor: str, expected: list[str]) -> None:
    node = page.locator(f'[data-build-item="{anchor}"] > details > summary, [data-build-item="{anchor}"] > div')
    assert node.locator(".variant-tag").inner_text() == f"同属性 · {len(expected)}"
    node.evaluate("el=>el.onclick({target:el,preventDefault(){}})")
    options = page.locator(".variant-drawer .variant-option")
    assert options.count() == len(expected)
    assert options.evaluate_all("els=>els.every(el=>el.querySelectorAll('.variant-item').length===1)")
    assert options.locator(".variant-item > span:last-child").all_text_contents() == expected
    assert page.locator(".variant-drawer").evaluate(
        "el=>el.getBoundingClientRect().right<=innerWidth && el.getBoundingClientRect().bottom<=innerHeight"
    )


def select(page: Page, option: int, expected: list[str]) -> None:
    with page.expect_response(lambda response: response.url.endswith("/equivalents")) as pending:
        page.locator(".variant-option").nth(option).evaluate("el => el.onclick()")
    assert pending.value.ok
    result = pending.value.json()
    assert [x["itemId"] for x in result["view"]["tree"]["items"]] == ["box", *expected]
    page.locator(".variant-loading").wait_for(state="detached")
    page.wait_for_function(
        "ids => ids.join() === [...document.querySelectorAll('[data-build-item]')].map(n=>n.dataset.buildItem).join()",
        arg=expected,
    )


def hold_selection(page: Page, expected: list[str], cost: str, *, fail: bool = False) -> None:
    """Pause before the real comparison call. No response can have supplied the new tree."""
    page.evaluate("""()=>{
        const api=TarkovApp.api, original=api.equivalents;
        window.variantCalls=0;
        api.equivalents=(...args)=>{
            window.variantCalls++;
            return new Promise((resolve,reject)=>{
                window.finishVariant=fail=>{
                    api.equivalents=original;
                    if(fail)reject(new Error("测试请求中断"));
                    else resolve(original(...args));
                };
            });
        };
        const other=document.querySelectorAll('.has-variants')[1];
        const option=document.querySelector('.variant-option[aria-pressed=false]');
        option.onclick();
        option.onclick();
        other.onclick({target:other,preventDefault(){}});
        other.onkeydown?.({key:'Enter',preventDefault(){}});
    }""")
    assert page.evaluate("window.variantCalls") == 1
    assert page.locator("[data-build-item]").evaluate_all("rows=>rows.map(r=>r.dataset.buildItem)") == expected
    assert cost in page.locator(".build-attributes .facts strong").first.inner_text()
    assert "正在核对替换方案" in page.locator(".variant-loading").inner_text()
    assert page.locator(".part-tree[aria-busy=true]").count() == 1
    assert not page.locator(".has-variants,.variant-drawer,[data-original]:enabled").count()
    assert page.locator("[data-output=save]").is_disabled()
    assert not page.locator(".build-details button:enabled").count()
    assert "正在核对" in page.locator(".build-details pre").inner_text()
    if fail:
        page.evaluate("finishVariant(true)")
    else:
        # Navigate away and back while the same request is in flight.
        page.locator("[data-global-mode=pvp]").evaluate("el=>el.click()")
        assert page.locator(".variant-tag").count() == 2
        page.locator(".has-variants").first.evaluate("el=>el.click()")
        page.locator("div.has-variants").first.evaluate("el=>el.onkeydown({key:'Enter',preventDefault(){}})")
        assert not page.locator(".variant-drawer").count()
        page.locator("[data-global-mode=pve]").evaluate("el=>el.click()")
        assert page.locator(".variant-loading").count() == 1
        assert page.locator("[data-build-item]").evaluate_all("rows=>rows.map(r=>r.dataset.buildItem)") == expected
        assert not page.locator(".has-variants,.variant-drawer,[data-original]:enabled").count()
        assert page.evaluate("window.variantCalls") == 1
        with page.expect_response(lambda response: response.url.endswith("/equivalents")) as response:
            page.evaluate("finishVariant(false)")
        assert response.value.ok
        assert response.value.json()["view"]["tree"]["actualCostRUB"] == int(cost.replace(",", ""))
    page.locator(".variant-loading").wait_for(state="detached")
    page.locator("[data-detail-copy]:enabled").wait_for()
    assert not page.locator(".part-tree[aria-busy=true]").count()
    assert page.locator("[data-output=save]").is_enabled()


def check_search(page: Page, url: str) -> None:
    prefix = "1234567890abcdef123456"
    root_id = prefix + "a1"
    for tab, required, excluded in (
        ("preset", "require_item", "exclude_item"),
        ("sensitivity", "required_item", "excluded_item"),
        ("optimize", "required_item_ids", "excluded_item_ids"),
    ):
        # Global item search is available only before a root or preset is selected.
        page.goto(f"{url}#/loadouts?tab={tab}", wait_until="networkidle")
        page.locator(f'form[data-command="loadout/{tab}"]').wait_for()
        for key in (required, excluded) if tab == "preset" else (required, excluded, "root_item_id"):
            picker = page.locator(f'[data-picker="{key}"]')
            root = key == "root_item_id"
            item_id = root_id if root else "abcdef1234567890123456a1"
            for query, count in (
                (root_id, 1 if root else 0),
                ("测试条目", 2 if root else 0),
                ("Demo-", 2 if root else 0),
                ("测试可选", 0 if root else 2),
                ("Part-", 0 if root else 2),
                (prefix, 0),
                (item_id[1:], 0),
                (item_id.upper(), 0),
                (item_id + " ", 0),
                (prefix + "a0", 0),
                (item_id, 1),
            ):
                found = picker.evaluate(
                    """(el, value)=>{
                    const input=el.querySelector('[type=search]');
                    input.value=value;
                    input.dispatchEvent(new Event('input',{bubbles:true}));
                    return el.querySelectorAll('[role=option]').length;
                }""",
                    query,
                )
                assert found == count, (tab, key, query, found)
            picker.evaluate("""el=>{
                const list=el.querySelector('[role=listbox]');
                list.onclick({target:list.querySelector('[role=option]')});
            }""")
            chosen = picker.locator("[type=hidden]").input_value()
            assert chosen == (item_id if key == "root_item_id" else json.dumps([item_id]))
            picker.evaluate("el=>el.resetSelection()")
    page.reload(wait_until="networkidle")


def check(page: Page, url: str) -> None:
    # Capture the exact copy argument without touching the user's system clipboard.
    page.add_init_script("""Object.defineProperty(navigator,'clipboard',{value:{
        writeText: async text=>{window.copied=text}
    }});""")
    check_search(page, url)
    open_form(page, url, "optimize")
    owned = page.locator("input[data-field=root_owned]")
    assert not owned.is_checked()
    assert "已拥有本体" in (owned.locator("..").text_content() or "")
    assert page.locator("[data-field=time_limit_seconds]").input_value() == "40"
    assert not page.locator("form [data-save], form [data-field^=export_], .loadout-actions").count()
    page.locator("[data-global-mode=pvp]").evaluate("el=>el.click()")
    submit(page)
    page.locator(".variant-tag").first.wait_for()
    page.locator("[data-global-mode=pve]").evaluate("el=>el.click()")
    jobs: list[str] = []
    page.on("request", lambda req: jobs.append(req.url) if req.url.endswith("/api/jobs") else None)
    submit(page)
    actions = page.locator(".loadout-actions")
    assert actions.locator("button").all_text_contents() == ["保存结果"]
    assert actions.evaluate("""el=>{
        const save=el.querySelector('button').getBoundingClientRect();
        const toggle=el.nextElementSibling.getBoundingClientRect();
        const center = r => r.top + r.height/2;
        return save.height===30 && save.right < toggle.left && Math.abs(center(save)-center(toggle))<1;
    }""")
    assert page.locator("[data-stats-view]").all_text_contents() == ["简要", "详细"]
    details = page.locator(".build-details")
    assert details.locator("summary").inner_text() == "详情" and not details.evaluate("el=>el.open")
    assert details.locator("[data-copy]").count() == 0
    details.evaluate("el=>el.open=true")
    assert details.locator("button").all_text_contents() == ["Json", "Markdown", "简要", "详细", "导出", "复制"]
    details.locator("[data-detail-copy]:enabled").wait_for()
    assert details.locator("button[aria-pressed=true]").all_text_contents() == ["Markdown", "简要"]
    initial = details.locator("pre").inner_text()
    assert "子项甲一" in initial and "₽" not in initial
    inspect_options(page, "a", ["外层甲", "外层乙"])
    hold_selection(page, ["b", "f"], "1,007", fail=True)
    assert "测试请求中断" in page.locator("#loadouts-result-slot").inner_text()
    assert page.locator("[data-build-item]").evaluate_all("rows=>rows.map(r=>r.dataset.buildItem)") == ["a", "c"]
    assert details.locator("pre").inner_text() == initial
    inspect_options(page, "a", ["外层甲", "外层乙"])
    hold_selection(page, ["b", "f"], "1,007")
    assert "子项乙二" in details.locator("pre").inner_text()
    inspect_options(page, "f", ["子项乙二", "子项乙一"])
    select(page, 1, ["b", "e"])
    assert details.evaluate("el=>el.open")
    texts = {}
    for kind, suffix in (("json", ".json"), ("markdown", ".md")):
        details.locator(f'[data-format="{kind}"]').evaluate("el=>el.onclick()")
        for level in ("full", "short"):
            details.locator(f'[data-level="{level}"]').evaluate("el=>el.onclick()")
            details.locator("[data-detail-copy]:enabled").wait_for()
            text = details.locator("pre").text_content() or ""
            texts[kind, level] = text
            details.locator("[data-detail-copy]").evaluate("el=>el.onclick()")
            assert page.evaluate("window.copied") == text
            with page.expect_download() as download:
                details.locator("[data-detail-export]").evaluate("el=>el.onclick()")
            assert download.value.suggested_filename.endswith(suffix)
            assert download.value.path().read_bytes() == text.encode()
    full = json.loads(texts["json", "full"])
    brief = json.loads(texts["json", "short"])
    assert "request" in full and "request" not in brief
    assert full["domain"]["solution"]["selectedItemIds"] == ["b", "e"]
    assert brief["domain"]["tree"] == full["domain"]["tree"]
    assert brief["domain"]["storage"]["nodes"] == full["domain"]["storage"]["nodes"]
    assert full["domain"]["tree"]["actualCostRUB"] == 1067
    assert full["domain"]["tree"]["rootProcurementPolicy"] == "include"
    md = texts["markdown", "full"]
    short = texts["markdown", "short"]
    assert all(v in md for v in ("PVE", "1,067 ₽", "777 ₽", "200 ₽", "90 ₽", "1.750 kg", "600 发/分", "1.72 MOA"))
    assert all(
        v in short and v in md for v in ("测试本体", "子项乙一", "垂直后坐力 58.5", "水平后坐力 144.0", "人机工效 10")
    )
    assert all(v not in md for v in ("方案 1", "目录版本", "经济版本", "后坐力修正", "子项甲一"))
    assert all(v not in short for v in ("PVE", "₽", "kg", "射速", "`", "支出", "子项甲一"))
    assert page.evaluate("async()=> (await (await fetch('/api/choices')).json()).saved.length") == 0
    actions.locator("[data-output=save]").evaluate("el=>el.onclick()")
    page.locator("[data-saved-link] a").wait_for()
    assert page.evaluate("async()=> (await (await fetch('/api/choices')).json()).saved.length") == 1
    assert len(jobs) == 1
    inspect_options(page, "b", ["外层甲", "外层乙"])
    assert "1,067" in page.locator(".variant-option[aria-pressed=true] .variant-price").inner_text()
    select(page, 0, ["a", "c"])
    details.locator("[data-detail-copy]:enabled").wait_for()
    assert "子项甲一" in details.locator("pre").inner_text() and "子项乙一" not in details.locator("pre").inner_text()
    assert actions.locator("[data-output=save]").is_enabled()
    inspect_options(page, "c", ["子项甲一", "子项甲二"])
    select(page, 1, ["a", "d"])
    with page.expect_response(lambda response: response.url.endswith("/equivalents")) as restored:
        page.locator("[data-original]").evaluate("el=>el.onclick()")
    assert restored.value.json()["key"] == restored.value.json()["original"]
    page.locator('[data-build-item="c"]').wait_for()
    details.locator("[data-detail-copy]:enabled").wait_for()
    assert "子项甲一" in details.locator("pre").inner_text()
    owned.evaluate("el=>el.checked=true")
    with page.expect_response(lambda r: r.url.endswith("/api/jobs")) as request:
        submit(page)
    assert request.value.request.post_data_json["args"]["root_owned"] is True
    assert request.value.request.post_data_json["args"]["time_limit_seconds"] == 40
    page.wait_for_function("()=>document.querySelector('.tree-origin .node-price')?.innerText==='已拥有'")
    assert "120" in page.locator(".build-attributes .facts strong").first.inner_text()
    assert not details.evaluate("el=>el.open")
    details.evaluate("el=>el.open=true")
    details.locator("[data-detail-copy]:enabled").wait_for()
    assert details.locator("button[aria-pressed=true]").all_text_contents() == ["Markdown", "简要"]
    details.locator("[data-level=full]").evaluate("el=>el.onclick()")
    details.locator("[data-detail-copy]:enabled").wait_for()
    assert "已拥有，单件参考价 777 ₽" in details.locator("pre").inner_text()


def check_workspace(page: Page, url: str, temp: Path) -> None:
    assert page.locator("[data-loadout-tab]").all_text_contents() == [
        "从零配装",
        "预设改装",
        "参数分析",
        "配件禁用名单",
    ]
    page.goto(url + "#/head")
    page.locator("[data-head-slot=head]").wait_for()
    assert page.locator("#sidebar-nav [aria-current=page]").inner_text() == "头部兼容"
    assert page.locator("[data-loadout-tab]").count() == 0
    page.goto(url + "#/results")
    page.locator("[data-open]").first.wait_for()
    assert not page.locator("#form-result-list select").count()
    href = page.locator("[data-open]").first.get_attribute("href")
    assert href
    page.goto(url + href)
    actions = page.locator(".saved-actions")
    actions.wait_for()
    assert actions.locator("a").all_text_contents() == ["重新计价", "替换物品"]
    assert actions.evaluate("""el=>{
        const boxes=[...el.children].map(n=>n.getBoundingClientRect());
        return boxes.every((box,i)=>!i || (box.left-boxes[i-1].right>=12 &&
            box.top===boxes[0].top && box.height===boxes[0].height));
    }""")
    details = page.locator("#saved-view .build-details")
    assert not details.evaluate("el=>el.open")
    assert not page.locator("#form-result-export,#saved-view [data-copy],#saved-view [data-output=save]").count()
    details.evaluate("el=>el.open=true")
    details.locator("[data-detail-copy]:enabled").wait_for()
    assert "子项乙一" in details.locator("pre").inner_text()
    target = temp.resolve() / "已保存方案.md"
    details.locator("[data-detail-path]").evaluate("el=>el.onclick()")
    details.locator(".detail-save-as input").evaluate("(el,path)=>el.value=path", str(target))
    details.locator(".detail-save-as").evaluate("el=>el.requestSubmit()")
    page.wait_for_function(
        "()=>document.querySelector('.detail-save-as [role=status]').textContent.includes('已保存到')"
    )
    assert target.read_text(encoding="utf8") == details.locator("pre").text_content()
    details.locator("[data-format=json]").evaluate("el=>el.onclick()")
    details.locator("[data-level=full]").evaluate("el=>el.onclick()")
    details.locator("[data-detail-copy]:enabled").wait_for()
    text = details.locator("pre").text_content() or ""
    with page.expect_download() as download:
        details.locator("[data-detail-export]").evaluate("el=>el.onclick()")
    assert download.value.path().read_bytes() == text.encode()
    details.locator("[data-detail-copy]").evaluate("el=>el.onclick()")
    assert page.evaluate("window.copied") == text
    record = json.loads(text)
    assert record["result"]["payload"]["domain"]["solution"]["selectedItemIds"] == ["b", "e"]
    for op in ("reprice", "substitute"):
        link = actions.locator(f'a[href*="tab={op}"]').get_attribute("href")
        assert link and link.startswith("#/results?")
        page.goto(url + link)
        page.locator(f'form[data-command="loadout/{op}"]').wait_for()
        assert page.locator("#sidebar-nav [aria-current=page]").inner_text() == "已保存结果"
        assert page.locator("[data-field=source_result_id]").input_value() == record["summary"]["resultId"]
        page.goto(url + href)
        actions.wait_for()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory(dir=PROJECT / ".test-runs") as temp,
        sync_playwright() as playwright,
        service(Path(temp) / "preview.db", SERVER) as origin,
    ):
        browser = playwright.chromium.launch(executable_path=CHROME, headless=True)
        try:
            tab = browser.new_page(viewport={"width": 2560, "height": 1440})
            tab.set_default_timeout(10000)
            errors = []
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            check(tab, origin)
            check_workspace(tab, origin, Path(temp))
            assert not errors, errors
            print("PASS node choices, saved build details, download, path export and workspace navigation")
        finally:
            browser.close()
