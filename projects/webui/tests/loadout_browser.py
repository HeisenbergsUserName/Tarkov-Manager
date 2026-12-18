"""Run with a Python that has Playwright. Only the isolated WebUI subprocess uses the project venv."""

import os
import subprocess
import tempfile
from itertools import product
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

PROJECT = Path(__file__).resolve().parents[1]
PYTHON = PROJECT / ".venv/Scripts/python.exe"
CHROME = os.environ.get("CHROME_PATH", "C:/Program Files/Google/Chrome/Application/chrome.exe")
SERVER = """
import sys
from pathlib import Path
from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_webui.server import main

db = DatabaseManager(Path(sys.argv[1]))
db.initialize()
items = [{
    "itemId": f"example-{i}", "width": 1, "height": 1, "stackMaxSize": 1, "types": ["gun"],
    "slots":[{"slotId":f"slot-{i}","required":False,"allowedItemIds":[],"excludedItemIds":[]}],
    "texts": {"en": {"name": f"Blue Example {i}", "shortName": f"EX-{i}"},
              "zh-CN": {"name": f"蓝色示例 {i}", "shortName": f"示例-{i}"}}
} for i in range(15)]
items[2]["categoryIds"]=["root-only"]
items[2]["slots"]=[{"slotId":"group","required":False,"allowedItemIds":["test-option","bridge"],
                   "excludedItemIds":[]}]
items[3]["slots"][0]["allowedItemIds"]=["other-part","cross-mag"]
items[4]["categoryIds"]=["67446d4f04141c10630604e7"]
items[4]["slots"][0]["allowedItemIds"]=["other-part"]
items[5]["slots"][0]["allowedItemIds"]=["nested-child"]
for key,cat in (("bridge","valid"),("other-part","valid"),("nested-mag","5448bc234bdc2d3c308b4569"),
                ("cross-mag","5448bc234bdc2d3c308b4569"),
                ("sight-far","5448fe7a4bdc2d6f028b456b"),("sight-near","5448fe7a4bdc2d6f028b456b"),
                ("iron","5448fe7a4bdc2d6f028b456b")):
    items.append({"itemId":key,"types":["mods"],"categoryIds":[cat],"width":1,"height":1,"stackMaxSize":1,
                  "texts":{"en":{"name":"Fixture "+key}}})
    if key=="bridge":
        items[-1]["slots"]=[{"slotId":"bridge-slot","required":False,
            "allowedItemIds":["sight-near","sight-far","nested-mag","cross-mag","iron"],"excludedItemIds":[]}]
    if key in ("bridge","sight-near"):
        items[-1]["categoryIds"].append("mixed")
    if key=="cross-mag":
        items[-1]["categoryIds"].append("drum")
    if key=="iron":
        items[-1]["categoryIds"].append("55818ac54bdc2d5b648b456e")
items.append({"itemId":"test-option","types":["mods"],"categoryIds":["5448bc234bdc2d3c308b4569"],
    "width":1,"height":1,"stackMaxSize":1,"texts":{"en":{"name":"Test choice","shortName":"Choice"}}})
items[-1]["slots"]=[{"slotId":"nested","required":False,"allowedItemIds":["nested-child"],
                   "excludedItemIds":["skipped"]}]
for key,kind,cat in (("nested-child","ammo","valid"),("skipped","mods","invalid"), ("orphan","mods","invalid")):
    items.append({"itemId":key,"types":[kind],"categoryIds":[cat],"width":1,"height":1,"stackMaxSize":1,
                  "texts":{"en":{"name":"Fixture "+key}}})
items.append({"itemId":"armor","types":["armor","wearable"],"width":1,"height":1,"stackMaxSize":1,
              "slots":[{"slotId":"gear","required":False,"allowedItemIds":["other-part"],"excludedItemIds":[]}],
              "texts":{"en":{"name":"Armor"}}})
categories=[{"categoryId":key} for key in ("67446d4f04141c10630604e7","5448bc234bdc2d3c308b4569",
                                           "5448fe7a4bdc2d6f028b456b",
                                           "valid","invalid","mixed","drum","root-only","55818ac54bdc2d5b648b456e")]
presets=[]
for key,base,default in (("alpha","example-2",True),("beta","example-3",True),
                         ("rocket","example-4",True),("armor","armor",True),
                         ("empty","example-0",True),("ammo-only","example-5",True),
                         ("other","orphan",True),("custom","example-2",False)):
    items.append({"itemId":"preset-"+key,"width":1,"height":1,"stackMaxSize":1,
                  "texts":{"en":{"name":"Default "+key},"zh-CN":{"name":"预设 "+key}}})
    presets.append({"presetId":"preset-"+key,"baseItemId":base,"isDefault":default,
                    "contents":[{"itemId":base,"quantity":1}]})
CatalogRevisionPublisher(db).publish(stage_catalog({"revisionId": "local", "items": items,"categories":categories,
                                                   "presetsComplete":True,"presets":presets}))
sys.exit(main(["--db", sys.argv[1], "--port", "0"]))
"""


def activate(page: Page, selector: str) -> None:
    page.locator(selector).evaluate("el => el.click()")


def search(page: Page, text: str) -> None:
    page.locator("form [data-picker=root_item_id] input[type=search]").evaluate(
        """(el, value) => {
            el.focus();
            el.value = value;
            el.dispatchEvent(new Event('input', { bubbles: true }));
        }""",
        text,
    )


def choose_part(page: Page, policy: str, item: str) -> None:
    activate(page, f"[data-part-policy={policy}] [data-open-parts]")
    activate(page, f"dialog[open] [name=part-draft][value='{item}']")
    activate(page, "dialog[open] [data-apply]")


def verify_preset_dialog(page: Page) -> None:
    form = page.locator("#form-loadout-active")
    trigger = form.locator("#preset-root")
    dialog = page.locator("dialog[open]")
    assert trigger.evaluate("el=>el.matches('button.form-control[aria-haspopup=dialog]')")
    assert not form.locator("[data-picker=root_item_id],select[data-field=preset_id]").count()
    assert trigger.inner_text() == "点击选择默认预设"
    activate(page, "#preset-root")
    assert dialog.locator("label input").evaluate_all("els=>els.map(el=>el.value).sort()") == [
        "preset-alpha",
        "preset-beta",
    ]
    assert not dialog.locator("input:disabled, [data-unlimited]").count()
    search_box = dialog.locator("input[type=search]")
    for q in ("armor", "preset-armor", "rocket", "preset-rocket", "example-4", "example-5", "preset-custom"):
        search_box.evaluate("(el,v)=>{el.value=v;el.dispatchEvent(new Event('input'))}", q)
        assert not dialog.locator("label:visible").count()
    for q in ("预设 alp", "Default alpha", "EX-2", "example-2", "preset-alpha"):
        search_box.evaluate("(el,v)=>{el.value=v;el.dispatchEvent(new Event('input'))}", q)
        assert dialog.locator("label:visible input").input_value() == "preset-alpha"
    activate(page, "dialog[open] label:visible .part-description")
    assert form.locator("[data-field=root_item_id]").input_value() == ""
    activate(page, "dialog[open] [data-apply]")
    assert trigger.inner_text() == "预设 alpha"
    assert form.locator("[data-field=root_item_id]").input_value() == "example-2"
    for action in ("cancel", "unchanged"):
        activate(page, "#preset-root")
        assert dialog.locator("input:checked").input_value() == "preset-alpha"
        if action == "cancel":
            activate(page, "dialog[open] [value=preset-beta]")
            activate(page, "dialog[open] footer [data-dismiss]")
        else:
            activate(page, "dialog[open] [data-apply]")
        assert trigger.inner_text() == "预设 alpha"
    with page.expect_request("**/api/jobs") as request:
        form.evaluate("f=>f.requestSubmit()")
    args = request.value.post_data_json["args"]
    assert args["root_item_id"] == "example-2" and args["preset_id"] == "preset-alpha"


def verify_part_dialogs(page: Page, tab: str) -> None:
    form = page.locator("#form-loadout-active")
    if tab == "preset":
        activate(page, "#preset-root")
        activate(page, "dialog[open] [value=preset-alpha]")
        activate(page, "dialog[open] [data-apply]")
    form.evaluate("""f=>{
        const ui=TarkovApp.ui;
        f.querySelector('[data-picker=root_item_id]')?.use(ui.byId.get('example-2'));
        ui.byId.get('sight-near').gameStats={sightingRange:50,weight:0.125};
        ui.byId.get('sight-far').gameStats={sightingRange:300};
        ui.byId.get('sight-far').buildDisabled=true;
        ui.byId.get('test-option').gameStats={capacity:30,weight:0.2};
    }""")
    field = {"optimize": "required_item_ids", "preset": "require_item", "sensitivity": "required_item"}[tab]
    dialog = page.locator("dialog.part-dialog[open]")
    for key, label, item, query, metric in (
        ("sights", "瞄具", "sight-near", "Fixture sight", "50 m"),
        ("magazine", "弹匣", "test-option", "Choice", "30 发"),
    ):
        activate(page, f"[name={key}][value=require]")
        box = form.locator(f"[data-part-policy={key}]")
        assert box.locator("button").count() == 1 and not box.locator("input").count()
        assert box.locator(".part-heading").text_content().strip().endswith("：不限制")
        assert box.locator("output").evaluate("""el=>{
            el.click();
            return !el.closest('button') && getComputedStyle(el).cursor==='default' &&
                !document.querySelector('dialog[open]');
        }""")
        opener = box.get_by_role("button", name=label + "选择", exact=True)
        opener.evaluate("el=>el.click()")
        assert dialog.evaluate("""d=>{
            const r=d.getBoundingClientRect();
            return d.matches(':modal') && Math.abs(r.left+r.width/2-innerWidth/2)<1 &&
                Math.abs(r.top+r.height/2-innerHeight/2)<1 &&
                d.querySelector('input[type=search]')===document.activeElement;
        }""")
        assert dialog.locator(".part-results").evaluate("""grid=>{
            const cards=[...grid.querySelectorAll('label')].map(el=>el.getBoundingClientRect());
            const css=getComputedStyle(grid);
            return css.display==='grid' && css.gridTemplateColumns.split(' ').length===4 &&
                grid.scrollWidth===grid.clientWidth && cards.every((r,i)=>r.width===cards[0].width &&
                    r.top===cards[i-i%4].top && r.left===cards[i%4].left &&
                    (i%4===0 || r.left>cards[i-1].right) && (i<4 || r.top>cards[i-4].bottom));
        }""")
        if key == "sights":
            assert dialog.locator("input[value=sight-far]").is_disabled()
            assert not dialog.locator("input[value=iron]").count()
        else:
            assert not dialog.locator("input[value=nested-mag]").count()
        search_input = dialog.locator("input[type=search]")
        change = "(el,v)=>{el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}))}"
        sort = dialog.locator("[data-sort-parts]")
        caption = "瞄准距离" if key == "sights" else "容量"
        assert sort.inner_text() == caption + " ↑"
        search_input.evaluate(change, query)
        assert dialog.locator("label:visible").count() >= 1
        sort.evaluate("el=>el.click()")
        assert sort.inner_text() == caption + " ↓" and search_input.input_value() == query
        if key == "sights":
            assert dialog.locator("input[type=radio]").first.input_value() == "sight-far"
        search_input.evaluate(change, item)
        assert dialog.locator("label:visible").count() == 1
        assert dialog.locator(".part-results").evaluate("""grid=>{
            const first=grid.querySelector('label:not([hidden])').getBoundingClientRect();
            const css=getComputedStyle(grid), r=grid.getBoundingClientRect();
            return Math.abs(first.left-r.left-parseFloat(css.paddingLeft))<1 &&
                Math.abs(first.top-r.top-parseFloat(css.paddingTop))<1;
        }""")
        dialog.locator("label:visible .part-bar").evaluate("el=>el.click()")
        sort.evaluate("el=>el.click()")
        assert sort.inner_text() == caption + " ↑"
        assert dialog.locator("input:checked").input_value() == item and box.get_attribute("data-selected") == ""
        search_input.evaluate(change, "no-match")
        assert dialog.locator("p").is_visible()
        dialog.locator("[data-apply]").evaluate("el=>el.click()")
        assert box.get_attribute("data-selected") == item and metric in box.locator("output").inner_text()
        assert form.evaluate("(f,k)=>TarkovApp.schema.collect(f)[k]", field) == [item]
        # Completing without a change, dismissing a draft and explicitly resetting are distinct.
        for action in ("unchanged", "cancel", "close", "reset"):
            opener.evaluate("el=>el.click()")
            assert dialog.locator("input:checked").input_value() == item
            if action != "unchanged":
                dialog.locator("[data-unlimited]").evaluate("el=>el.click()")
            target = {"cancel": "footer [data-dismiss]", "close": "header [data-dismiss]"}.get(action, "[data-apply]")
            dialog.locator(target).evaluate("el=>el.click()")
            assert box.get_attribute("data-selected") == ("" if action == "reset" else item)
        activate(page, f"[name={key}][value=auto]")
    form.evaluate("()=>TarkovApp.ui.byId.get('sight-far').buildDisabled=false")
    if tab != "preset":
        search(page, "")


def verify_build_controls(page: Page) -> None:
    form = page.locator("#form-loadout-active")
    form.evaluate("""f=>{
        const u=TarkovApp.ui;
        u.byId.get("sight-near").gameStats={sightingRange:50};
        u.byId.get("sight-far").gameStats={sightingRange:300};
    }""")
    activate(page, "[name=sights][value=require]")
    choose_part(page, "sights", "sight-far")
    assert form.evaluate("""f=>{
        const u=TarkovApp.ui, collect=()=>TarkovApp.schema.collect(f);
        const iron=f.querySelector('[data-field=allow_iron_sights]');
        const must=f.querySelector('[data-picker=required_item_ids]');
        if(!iron.checked) return false;
        iron.checked=false;
        must.use(u.byId.get('iron'));
        let rejected=false;
        try { collect(); } catch(e) { rejected=e.message.includes('允许安装机械瞄具'); }
        if(!rejected) return false;
        iron.click();
        const allowed=collect();
        must.resetSelection();
        iron.click();
        return allowed.required_item_ids.join()==='iron,sight-far' &&
            collect().required_item_ids.join()==='sight-far' &&
            f.querySelector('[data-part-policy=sights]').dataset.selected==='sight-far';
    }""")
    activate(page, "[name=magazine][value=require]")
    choose_part(page, "magazine", "test-option")
    assert form.evaluate("f=>TarkovApp.schema.collect(f).required_item_ids") == ["sight-far", "test-option"]
    assert form.evaluate("""f=>{
        const u=TarkovApp.ui, collect=()=>TarkovApp.schema.collect(f);
        const must=f.querySelector('[data-picker=required_item_ids]');
        const skip=f.querySelector('[data-picker=excluded_item_ids]');
        for(const box of [must,skip]){
            box.use(u.byId.get('sight-far'));
            let rejected=false;
            try { collect(); } catch(e) { rejected=e.message.includes('不可用'); }
            box.resetSelection();
            if(!rejected) return false;
        }
        const picker=f.querySelector('[data-picker=root_item_id]');
        picker.use(u.byId.get('example-3'));
        if(collect().required_item_ids || f.querySelector('[data-part-policy]:not([data-selected=""])')) return false;
        picker.use(u.byId.get('example-2'));
        return !collect().required_item_ids;
    }""")
    choose_part(page, "magazine", "test-option")
    activate(page, "[name=sights][value=auto]")
    assert form.evaluate("f=>TarkovApp.schema.collect(f).required_item_ids") == ["test-option"]
    activate(page, "[name=magazine][value=auto]")
    assert not form.evaluate("f=>TarkovApp.schema.collect(f).required_item_ids")
    assert form.evaluate("""f=>{
        const app=TarkovApp, u=app.ui, id="example-2";
        const root=u.byId.get(id);
        root.gameStats={recoilHorizontal:200,recoilVertical:75,weight:1,fireRate:100,sightingRange:25,centerOfImpact:0.1};
        u.byId.get('test-option').gameStats={weight:0.5,sightingRange:150};
        const set=(key,n)=>f.querySelector('[data-field='+key+']').value=n;
        set('min_attribute-recoilHorizontal',110);
        set('max_attribute-recoilHorizontal',180);
        set('min_attribute-recoilVertical',45.1);
        set('max_attribute-recoilVertical',60.1);
        const args=app.schema.collect(f);
        if(args.min_attribute[0]!=='recoil=-39866'||args.max_attribute[0]!=='recoil=-19867') return false;
        set('min_attribute-recoilHorizontal',190);
        let caught=false;
        try{app.schema.collect(f);}catch(e){caught=e.message.includes('无法同时满足');}
        for(const el of f.querySelectorAll('[data-field*="attribute-recoil"]'))el.value='';
        if(!caught) return false;
        const tree={rootItemId:id,actualCostRUB:100,items:[{itemId:id},{itemId:'test-option'}],
            attributeScale:1000,attributes:{ergonomics:50100,recoil:-25000}};
        const v=u.build.values(tree,'local');
        if(v.h!=='150.0'||v.v!=='56.3'||u.build.values(tree,'other').v!=='—')return false;
        const slot=document.querySelector('#loadouts-result-slot');
        slot.innerHTML=u.loadoutResult({tree,storage:{nodes:[
          {instanceId:'a',itemId:id},{instanceId:'b',itemId:'test-option',parentInstanceId:'a'}
        ]}});
        return true;
    }""")
    assert not page.locator("[data-stats-more]").is_visible()
    activate(page, "[data-stats-view=full]")
    assert "150 m" in page.locator("[data-stats-more]").inner_text()
    activate(page, "[data-stats-view=short]")
    assert not page.locator("[data-stats-more]").is_visible()
    assert page.evaluate("""async () => {
        const app=TarkovApp, prior=app.format.copyText, lang=app.ui.state.locale, copied=[];
        app.format.copyText=async text=>{copied.push(text);return true;};
        try {
            for(const locale of ['zh-CN','en']) {
                app.ui.state.locale=locale;
                await app.ui.load();
                for(const id of ['example-2','test-option']) {
                    const line=document.querySelector('[data-result-item="'+id+'"] .part-line');
                    for(const label of ['复制名称','复制id']) {
                        line.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}));
                        const choices=[...document.querySelectorAll('.build-menu button')];
                        if(id==='example-2' && choices.length!==3) return false;
                        choices.find(btn=>btn.textContent===label).click();
                    }
                }
            }
            return copied.join('|')===('蓝色示例 2|example-2|Test choice|test-option|' +
                'Blue Example 2|example-2|Test choice|test-option');
        } finally {
            app.format.copyText=prior;
            app.ui.state.locale=lang;
            await app.ui.load();
        }
    }""")
    for count, title in [(1, "禁用物品"), (0, "启用物品")]:
        page.locator("[data-build-item] .part-line").evaluate(
            "el=>el.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))"
        )
        assert page.locator(".build-menu button").all_text_contents() == ["打开详情", "复制名称", "复制id", title]
        activate(page, ".build-menu button:last-child")
        page.wait_for_function("n=>document.querySelectorAll('[data-build-item].is-blocked').length===n", arg=count)
    assert form.locator("[data-build-list]").count() == 0
    assert page.evaluate("""()=>{
        const u=TarkovApp.ui, root=document.createElement('div');
        root.innerHTML=u.loadoutResult({status:'OPTIMAL', diagnostics:[{code:'price_gaps_proven_irrelevant'}]});
        if(root.textContent.trim()) return false;
        root.innerHTML=u.loadoutResult({status:'FEASIBLE',incompleteReasons:['deadline_exceeded']});
        if(!root.querySelector('.condition-box.warn')?.textContent.includes('尚未证明全局最优'))return false;
        root.innerHTML=u.status({status:'failed',error:{code:'loadout_deadline_exceeded'},submitted:{time_limit_seconds:0.5}});
        if(!root.querySelector('.condition-box.warn')?.textContent.includes('0.5 秒'))return false;
        root.innerHTML=u.status({status:'failed',error:{code:'database_missing'}});
        return !!root.querySelector('.condition-box.danger');
    }""")


def check_forms(page: Page, url: str) -> None:
    # A fresh launcher tab starts at the target URL, without Playwright's extra about:blank entry.
    page.evaluate("url => location.replace(url)", url + "?launcher=1")
    page.wait_for_url(url + "?launcher=1**", wait_until="networkidle")
    activate(page, '#sidebar-nav [data-route="loadouts"]')
    page.locator("#opt-root").wait_for()
    search(page, "蓝色")
    options = page.locator("[data-picker=root_item_id] .root-options [role=option]")
    options.first.wait_for()
    assert options.count() == 15
    search(page, "eX 2")
    assert options.count() == 1
    options.first.evaluate("el => el.click()")
    assert page.locator("#opt-root").input_value() == "蓝色示例 2"
    assert page.locator("#opt-budget").input_value() == ""
    activate(page, '[data-global-mode="pvps"]')
    assert page.locator("#opt-root").input_value() == "蓝色示例 2"
    page.route("**/api/jobs", lambda route: route.fulfill(status=400, json={"error": {"message": "test stub"}}))
    form = page.locator("#form-loadout-active")
    verify_build_controls(page)
    slider = form.locator("#weight-slider")
    assert slider.input_value() == "0"
    assert form.locator("#weight-scale .major b").all_text_contents() == ["−10", "−5", "0", "+5", "+10"]
    assert form.locator("#weight-scale span").count() == 21
    assert form.locator(".weight-control").evaluate("""control => {
        const rail = control.querySelector('.weight-rail');
        const rect = rail.getBoundingClientRect();
        const ticks = [...control.querySelectorAll('#weight-scale span')];
        return rect.height >= 6 && rect.width > 0 && getComputedStyle(rail).backgroundColor !== 'rgba(0, 0, 0, 0)'
            && ticks.every((tick, i) => {
                const mark = getComputedStyle(tick, '::before');
                const major = i % 5 === 0;
                return mark.height === (major ? '9px' : '4px') && mark.width === (major ? '2px' : '1px')
                    && tick.getBoundingClientRect().top - rect.bottom === 9
                    && Math.abs(tick.getBoundingClientRect().left - rect.left - rect.width * i / 20) < 0.1;
            });
    }""")
    assert form.locator("details input[type=range]").count() == 0
    assert form.locator("[data-policy-category] [value=auto]:checked").count() == 3
    for pos in range(-100, 101):
        value = pos / 10
        slider.evaluate("(el,x)=>{el.value=x;el.dispatchEvent(new Event('input'))}", value)
        if pos % 10 == 0:
            assert form.evaluate(
                """(form, index) => {
                const center = el => el.getBoundingClientRect().left + el.getBoundingClientRect().width / 2;
                const tick = form.querySelectorAll('#weight-scale span')[index];
                return Math.abs(center(tick) - center(form.querySelector('.weight-knob'))) < 0.1;
            }""",
                10 + pos // 10,
            )
        expected = round(3000 * (10 / 3) ** (value / 10))
        assert float(form.locator("#weight-value").inner_text()) == value
        assert form.evaluate("f=>TarkovApp.schema.collect(f).recoil_weight_milli") == expected
    assert form.locator(".weight-group button, .weight-group label").count() == 0
    include = form.locator("details [data-field=root_owned]")
    assert include.count() == 1 and not include.is_visible() and not include.is_checked()
    activate(page, "#form-loadout-active > details.schema-drawer > summary")
    assert include.is_visible()
    assert include.evaluate("""el=>{
        const owned=el.closest('label'), iron=owned.nextElementSibling;
        return !!iron.querySelector('[data-field=allow_iron_sights]') &&
            iron.getBoundingClientRect().top >= owned.getBoundingClientRect().bottom;
    }""")
    activate(page, "[data-field=root_owned]")
    activate(page, "#form-loadout-active > details.schema-drawer > summary")
    assert form.evaluate("f=>TarkovApp.schema.collect(f).root_owned") is True
    for budget, mode in (("", "pvps"), ("0", "pvp"), ("10500", "pve")):
        position, weight = {"pvps": (-10, 900), "pvp": (0, 3000), "pve": (10, 10000)}[mode]
        slider.evaluate("(el,x)=>{el.value=x;el.dispatchEvent(new Event('input'))}", position)
        page.locator("#opt-budget").evaluate(
            "(el, value) => {el.value = value; el.dispatchEvent(new Event('input'))}", budget
        )
        assert page.locator("#opt-budget").input_value() == (f"{int(budget):,}" if int(budget or 0) else "")
        activate(page, f'[data-global-mode="{mode}"]')
        with page.expect_request("**/api/jobs") as request:
            form.evaluate("el => el.requestSubmit()")
        args = request.value.post_data_json["args"]
        assert args["mode"] == mode and args["root_item_id"] == "example-2"
        assert args["root_owned"] is True
        assert args["recoil_weight_milli"] == weight and args["allow_sights"]
        if int(budget or 0):
            assert args["budget_max_rub"] == int(budget)
        else:
            assert "budget_max_rub" not in args
    search(page, "unknown")
    assert page.locator("[data-field=root_item_id]").input_value() == ""
    assert not form.evaluate("el => el.checkValidity()")
    assert "没有匹配" in page.locator("[data-picker=root_item_id] .root-status").inner_text()
    for tab in ("preset", "sensitivity", "optimize"):
        activate(page, f'[data-loadout-tab="{tab}"]')
        page.locator(f'form[data-command="loadout/{tab}"]').wait_for()
        drawer = form.locator(":scope > details.schema-drawer")
        for text in (
            "预算留空或填 0 表示无限。",
            "可在「数据与档案」新建。",
            "默认计入本体价格。",
            "0.1 到 100 秒。",
        ):
            assert text not in (drawer.text_content() or "")
        assert not drawer.locator('[aria-describedby="unpriced-hint"]').count()
        assert form.locator("[data-field=mode]").count() == 0
        assert form.locator("[data-build-list]").count() == 0
        limit = form.locator("details [data-field=time_limit_seconds]")
        assert limit.input_value() == ("40" if tab == "optimize" else "100")
        assert limit.evaluate("""el=>{
            for (const [n,valid] of [[0,false],[0.1,true],[0.5,true],[100,true],[100.1,false]]) {
                el.value=n;
                if(el.checkValidity()!==valid) return false;
            }
            el.value=0.5;
            const value=TarkovApp.schema.collect(el.form).time_limit_seconds;
            el.value=100;
            return value===0.5;
        }""")
        if tab in ("preset", "sensitivity", "optimize"):
            if tab != "preset":
                search(page, "")
                verify_part_dialogs(page, tab)
            assert form.locator("details [data-policy-category]").count() == 0
            assert form.locator("[data-policy-category] legend").all_text_contents() == ["消音器", "瞄具", "弹匣"]
            required, excluded = {
                "optimize": ("required_category_ids", "excluded_category_ids"),
                "preset": ("require_category", "exclude_category"),
                "sensitivity": ("required_category", "excluded_category"),
            }[tab]
            assert form.evaluate("""form=>{
                const ui=TarkovApp.ui;
                const keys=[...form.querySelectorAll('[data-picker]')].filter(el=>
                    /^(require|exclude)d?_(category|item)(_ids)?$/.test(el.dataset.picker));
                if(keys.length!==4) return false;
                for(const el of keys){
                    const input=el.querySelector('[type=search]'), field=el.querySelector('[type=hidden]');
                    const category=el.dataset.picker.includes('category');
                    function search(text){
                        input.value=text;
                        input.dispatchEvent(new Event('input',{bubbles:true}));
                        return el.querySelectorAll('[role=option]').length;
                    }
                    if(category){
                        if(search('')!==2 || search('机械瞄具')!==1 || search('nested-child')!==1)
                            return false;
                    } else if(search('orphan') || search('skipped') || search('nested-child')!==1 ||
                              search('other-part')!==1 || search('sight-near') || search('test-option') ||
                              search('cross-mag') || search('nested-mag')!==1) return false;
                    el.resetSelection();
                    for(const id of category?['invalid','mixed','drum']:['orphan','sight-near','cross-mag']){
                        field.value=JSON.stringify([id]);
                        let rejected=false;
                        try {TarkovApp.schema.collect(form);} catch (e) {rejected=e.message.includes('不可用');}
                        field.value='[]';
                        if(!rejected) return false;
                    }
                }
                const root=form.querySelector('[data-picker=root_item_id]');
                function chooseRoot(id, preset){
                    if(root) return root.use(ui.byId.get(id));
                    form.querySelector('#preset-root').click();
                    const dialog=document.querySelector('dialog[open]');
                    dialog.querySelector('[value='+preset+']').click();
                    dialog.querySelector('[data-apply]').click();
                }
                const both=keys.filter(x=>x.dataset.picker.includes('item'));
                for (const el of both) {
                    el.use(ui.byId.get('other-part'));
                    el.use(ui.byId.get('nested-child'));
                }
                chooseRoot('example-2','preset-alpha');
                for (const el of both) {
                    if(el.querySelector('[type=hidden]').value!=='["nested-child"]') return false;
                    const input=el.querySelector('[type=search]');
                    const hidden=['other-part','Fixture other','example-2','test-option','Fixture sight','cross-mag'];
                    for (const text of hidden) {
                        input.value=text;
                        input.dispatchEvent(new Event('input'));
                        if(el.querySelector('[role=option]')) return false;
                    }
                    el.resetSelection();
                }
                chooseRoot('example-3','preset-beta');
                if(ui.build.parts('example-3').map(x=>x.id).sort().join()!=='cross-mag,other-part') return false;
                if(root) {
                    root.querySelector('[type=search]').value='';
                    root.querySelector('[type=search]').dispatchEvent(new Event('input'));
                }
                return ui.byId.has('orphan') && !ui.byId.get('orphan').buildEligible;
            }""")
            if tab == "preset":
                assert form.locator("#preset-root").inner_text() == "预设 beta"
                page.evaluate("()=>TarkovApp.views.loadouts.render(document.getElementById('app-content'))")
                verify_preset_dialog(page)
                verify_part_dialogs(page, tab)
            controls = form.locator("[data-policy-category]")
            assert controls.count() == 3 and controls.first.is_visible() and controls.last.is_visible()
            ids = controls.evaluate_all("xs=>xs.map(el=>el.dataset.policyCategory)")
            iron = form.locator("details [data-field=allow_iron_sights]")
            assert iron.count() == 1 and iron.is_checked()
            assert iron.evaluate("el=>el.closest('label').textContent") == "允许安装机械瞄具"
            assert form.locator("[data-policy-category] [value=auto]:checked").count() == 3
            assert (
                form.locator("[data-policy-category] .policy-choices span").all_text_contents()
                == ["自动", "安装", "不安装"] * 3
            )
            for sight, left, right in product(("auto", "require", "exclude"), repeat=3):
                activate(page, f"input[name=sights][value={sight}]")
                activate(page, f"input[name=silencer][value={left}]")
                activate(page, f"input[name=magazine][value={right}]")
                args = form.evaluate("f=>TarkovApp.schema.collect(f)")
                assert args["allow_sights"]
                assert form.locator("[data-part-policy=magazine]").is_visible() == (right == "require")
                assert form.locator("[data-part-policy=sights]").is_visible() == (sight == "require")
                if right == "require":
                    assert form.locator("[data-part-policy=magazine] output").inner_text() == "不限制"
                for enabled in (False, True):
                    iron.evaluate("(el,v)=>el.checked=v", enabled)
                    args = form.evaluate("f=>TarkovApp.schema.collect(f)")
                    assert "allow_iron_sights" not in args and args["allow_sights"]
                    for flag, field in (("require", required), ("exclude", excluded)):
                        policies = (left, sight, right)
                        expected = [k for k, x in zip(ids, policies, strict=True) if x == flag]
                        if flag == "exclude" and not enabled:
                            expected.append("55818ac54bdc2d5b648b456e")
                        assert args.get(field, []) == expected
                iron.evaluate("el=>el.checked=false")
            assert form.locator(".weight-directions span").all_text_contents() == ["人机工效倾向", "低后坐力倾向"]
            assert form.evaluate("""form => {
                const [left, right] = [...form.querySelectorAll('.weight-directions span')]
                    .map(node => node.getBoundingClientRect());
                const rail = form.querySelector('.weight-rail').getBoundingClientRect();
                const output = form.querySelector('#weight-value');
                const value = output.getBoundingClientRect();
                return left.left === rail.left && right.right === rail.right &&
                    left.bottom === right.bottom && left.bottom === value.bottom && left.bottom < rail.top &&
                    left.right < value.left && value.right < right.left &&
                    Math.abs(value.left + value.width / 2 - rail.left - rail.width / 2) < 0.1 &&
                    getComputedStyle(output).fontSize === '12px';
            }""")
            assert form.locator("input[type=range]").count() == 1
            assert form.locator("input[type=range]").is_visible()
            assert form.locator("input[type=range]").input_value() == "0"
            assert form.evaluate("""form=>{
                const slider=form.querySelector('#weight-slider');
                if(slider.step!=='0.1') return false;
                slider.value='3.8';
                slider.stepUp();
                slider.dispatchEvent(new Event('input'));
                const args=TarkovApp.schema.collect(form);
                return slider.value==='3.9' && form.querySelector('#weight-value').textContent==='+3.9'
                    && args.recoil_weight_milli===4798 &&
                    (form.dataset.command!=='loadout/sensitivity' || args.current_log_position==='3.9');
            }""")
            activate(page, "[name=sights][value=auto]")
            assert form.evaluate("f=>TarkovApp.schema.collect(f).allow_sights")
            if tab == "sensitivity":
                form.locator("input[type=range]").evaluate("el=>{el.value=10;el.dispatchEvent(new Event('input'))}")
                assert form.evaluate("f=>TarkovApp.schema.collect(f).current_log_position") == "10"
            amount = form.locator("[data-field=budget_max_rub]")
            assert amount.input_value() == ""
            activate(page, '[data-step="1"]')
            assert amount.input_value() == "10,000"
            activate(page, '[data-step="-1"]')
            assert amount.input_value() == ""
            assert amount.get_attribute("placeholder") == "无上限"
            assert not form.evaluate("f=>'budget_max_rub' in TarkovApp.schema.collect(f)")
            activate(page, '[data-step="-1"]')
            assert amount.input_value() == ""
            amount.evaluate("el=>{el.value='0';el.dispatchEvent(new Event('input'))}")
            assert amount.input_value() == ""
            assert not form.evaluate("f=>'budget_max_rub' in TarkovApp.schema.collect(f)")
            amount.evaluate("el=>{el.value='1234567';el.dispatchEvent(new Event('input'))}")
            assert amount.input_value() == "1,234,567"
            activate(page, '[data-step="1"]')
            assert amount.input_value() == "1,244,567"
            activate(page, '[data-step="-1"]')
            assert form.evaluate("f=>TarkovApp.schema.collect(f).budget_max_rub") == 1234567
            amount.evaluate("el=>{el.value='';el.dispatchEvent(new Event('input'))}")
            assert not form.evaluate("f=>'budget_max_rub' in TarkovApp.schema.collect(f)")
            if tab != "preset":
                search(page, "blue")
                options.first.wait_for()
                options.first.evaluate("el => el.click()")
            assert form.locator("[data-field=root_item_id]").input_value()
    activate(page, "[data-loadout-tab=blocked]")
    picker = page.locator("[data-add-block] [role=combobox]")
    picker.evaluate("el=>{el.value='choice'; el.dispatchEvent(new Event('input'))}")
    activate(page, "[data-add-block] [role=option]")
    activate(page, "[data-add-block] button[type=submit]")
    restored = page.locator("[data-enable-build]")
    restored.wait_for()
    activate(page, "[data-global-mode=pvp]")
    assert restored.count() == 1
    page.reload(wait_until="networkidle")
    restored.wait_for()
    activate(page, "[data-enable-build]")
    restored.wait_for(state="detached")
    activate(page, "[data-global-mode=pve]")
    activate(page, "[data-loadout-tab=optimize]")
    assert page.evaluate("history.length") == 1


def check_shutdown(page: Page, url: str) -> None:
    manual = page.context.new_page()
    manual.goto(url + "#/loadouts?rootItemId=example-3&mode=pvp", wait_until="networkidle")
    assert manual.locator("#opt-root").input_value() == "蓝色示例 3"
    assert manual.locator("[data-global-mode=pve]").get_attribute("aria-pressed") == "true"
    activate(manual, '#sidebar-nav [data-route="head"]')
    manual.locator("[data-head-slot=head]").wait_for()
    assert manual.evaluate("history.length") > 1
    manual.on("dialog", lambda dialog: dialog.accept())
    manual.route("**/api/shutdown", lambda route: route.fulfill(status=500, json={}))
    activate(manual, "#btn-shutdown-server")
    manual.locator("#btn-shutdown-server:enabled").wait_for()
    manual.unroute("**/api/shutdown")
    manual.route("**/api/shutdown", lambda route: route.fulfill(status=202, json={"status": "stopping"}))
    activate(manual, "#btn-shutdown-server")
    manual.get_by_text("本机服务已停止", exact=False).wait_for()
    page.on("dialog", lambda dialog: dialog.accept())
    with page.expect_event("close", timeout=5000):
        page.evaluate("document.querySelector('#btn-shutdown-server').click()")
    assert not manual.is_closed()


def main() -> None:
    with tempfile.TemporaryDirectory(dir=PROJECT / ".test-runs") as temp, sync_playwright() as playwright:
        service = subprocess.Popen(
            [PYTHON, "-c", SERVER, Path(temp) / "test.db"],
            cwd=PROJECT,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert service.stdout
            url = service.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:")
            browser = playwright.chromium.launch(executable_path=CHROME, headless=True)
            try:
                context = browser.new_context(viewport={"width": 2560, "height": 1440})
                page = context.new_page()
                page.set_default_timeout(6000)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                check_forms(page, url)
                print("PASS search, validation, mode, budgets, build forms, part dialogs and launcher navigation")
                check_shutdown(page, url)
                assert service.wait(timeout=8) == 0
                assert not errors, errors
                print("PASS deep link, manual navigation, shutdown failure, fallback, real tab close and exit")
            finally:
                browser.close()
        finally:
            if service.poll() is None:
                service.terminate()
                service.wait()


if __name__ == "__main__":
    main()
