"""Headless desktop acceptance against the local 2026-12 catalog."""

import json
from itertools import pairwise

from build_policies_browser import service
from loadout_browser import CHROME, PROJECT, activate
from playwright.sync_api import Page, sync_playwright

SERVER = """
import sys
from tarkov_optimizer_webui.server import main
sys.exit(main(["--db", sys.argv[1], "--port", "0"]))
"""
SHOTS = PROJECT / ".test-runs/head-grades-20261216"
HELMET = "5a154d5cfcdbcb001a3b00da"
EARS = "5645bcc04bdc2d363b8b4572"
EYES = "557ff21e4bdc2d89578b4586"
MASK = "60a7ad2a2198820d95707a2e"
MOUNT = "5a16b8a9fcdbcb00165aa6ca"
SECOND = "5a16b93dfcdbcbcae6687261"
THIRD = "57235b6f24597759bf5a30f1"
SLOT = "head/5a17e449fcdbcbcae6687268"
EAR_SLOT = "head/5a214f4086f774545d34fe5c"


def check_grade_order(page: Page) -> None:
    data = json.loads((PROJECT / "src/tarkov_optimizer_webui/head_protection.json").read_bytes())
    rows = page.locator(".head-option").evaluate_all(
        "els=>els.map(el=>[el.dataset.headId,el.ariaDisabled==='true',el.ariaPressed==='true'])"
    )
    keys = [
        (blocked, -max((part["grade"] for part in data["items"][item]), default=0), not selected)
        for item, blocked, selected in rows
    ]
    assert keys and keys == sorted(keys)


def check_tally(page: Page) -> None:
    """Check both links without moving the desktop pointer or sending key events."""
    scroll = page.locator(".head-scroll")
    before = page.evaluate("()=>[scrollY,document.querySelector('.head-extensions').scrollTop]")
    links = page.locator(".head-tally [role=button]")
    assert links.count() == 2
    session = page.context.new_cdp_session(page)
    try:
        session.send("DOM.enable")
        session.send("CSS.enable")
        root = session.send("DOM.getDocument")["root"]["nodeId"]
        nodes = session.send("DOM.querySelectorAll", {"nodeId": root, "selector": ".head-tally [role=button]"})
        for index, node in enumerate(nodes["nodeIds"]):
            link = links.nth(index)
            color = link.evaluate("el=>getComputedStyle(el).color")
            session.send("CSS.forcePseudoState", {"nodeId": node, "forcedPseudoClasses": ["hover"]})
            assert link.evaluate("""async el=>{
                const style = getComputedStyle(el);
                if (style.cursor !== 'pointer' || style.textDecorationLine !== 'underline') return false;
                await Promise.all(el.getAnimations().map(a=>a.finished));
                return style.color;
            }""") not in (False, color)
            session.send("CSS.forcePseudoState", {"nodeId": node, "forcedPseudoClasses": []})
    finally:
        session.detach()

    for link, down in ((links.last, True), (links.first, False)):
        samples = link.evaluate(
            """(el, down) => new Promise(resolve => {
            const list = document.querySelector('.head-scroll');
            const start = list.scrollTop;
            const grid = list.querySelector('.head-grid');
            const heading = grid.querySelector('h3').getBoundingClientRect().top - grid.getBoundingClientRect().top;
            const target = down ? Math.min(heading, list.scrollHeight - list.clientHeight) : 0;
            const samples = [];
            function sample(now) {
                samples.push([now, (list.scrollTop - start) / (target - start)]);
                if (Math.abs(list.scrollTop - target) < 1 || now - samples[0][0] > 2000) resolve(samples);
                else requestAnimationFrame(sample);
            }
            el.click();
            requestAnimationFrame(sample);
        })""",
            down,
        )
        duration = samples[-1][0] - samples[0][0]
        assert 200 < duration < 1000
        assert all(a[1] <= b[1] for a, b in pairwise(samples))
        quarters = [
            min(samples, key=lambda sample: abs(sample[0] - samples[0][0] - duration * t))[1] for t in (0.25, 0.5, 0.75)
        ]
        print(link.inner_text(), round(duration), "ms", [round(x, 3) for x in quarters])
        assert 0.06 < quarters[0] < 0.22 and 0.42 < quarters[1] < 0.58 and 0.78 < quarters[2] < 0.94
        if down:
            assert scroll.evaluate("""el=>{
                const heading=el.querySelector('h3').getBoundingClientRect();
                const box=el.getBoundingClientRect();
                return el.scrollTop>0 && heading.top>=box.top && heading.bottom<=box.bottom;
            }""")
        else:
            assert scroll.evaluate("el=>el.scrollTop") == 0
        assert page.evaluate("()=>[scrollY,document.querySelector('.head-extensions').scrollTop]") == before


def check_protection(page: Page) -> None:
    panel = page.locator(".head-effects")
    diagram = panel.locator(".head-figure")

    def levels() -> list[int]:
        return diagram.locator(".zone-label").evaluate_all("els=>els.map(n=>Number(n.dataset.grade))")

    def wear(slot: str, item: str) -> None:
        activate(page, f'[data-head-slot="{slot}"]')
        activate(page, f'[data-head-id="{item}"][aria-disabled=false]')

    def capture(name: str) -> None:
        page.wait_for_function("""()=>[...document.querySelectorAll('.head-effects img,.head-kit img')]
            .every(i=>i.complete && i.naturalWidth)""")
        page.wait_for_timeout(180)
        panel.screenshot(path=SHOTS / f"{name}.png")

    assert panel.locator("#audio-tab[aria-selected=true]").is_visible()
    assert panel.locator(".head-audio h2").inner_text() == "音效影响"
    assert panel.locator(".audio-status").inner_text() == "当前装备"
    assert panel.locator(".head-protection").is_hidden()
    assert panel.evaluate("""el=>{
        const [kit,catalog,card,tabs]=['.head-kit','.head-catalog','.head-audio','.effects-tabs']
            .map(s=>document.querySelector(s).getBoundingClientRect());
        return kit.width===570 && card.width===396 && kit.right+20===catalog.left &&
            catalog.right+20===card.left && kit.top===card.top && catalog.top===card.top &&
            tabs.bottom<card.top && tabs.right===card.right;
    }""")
    activate(page, "#protection-tab")
    size = panel.bounding_box()
    assert size and size["width"] == 396 and size["height"] < 500
    assert panel.evaluate(
        "el=>el.getBoundingClientRect().left>document.querySelector('.head-catalog').getBoundingClientRect().right"
    )
    assert levels() == [0] * 8
    assert panel.locator("#protection-tab").get_attribute("aria-selected") == "true"
    assert not panel.locator("[data-grayscale], .armor-caption, .zone-label.selected").count()
    cards = panel.locator(".armor-layer")
    matches = panel.locator(".armor-layer.matched")
    fills = diagram.locator(".zone-fills path")
    assert fills.evaluate_all("els=>els.every(el=>getComputedStyle(el).fillOpacity==='0')")
    assert diagram.evaluate("""async svg=>{
        const img=new Image();
        img.src=svg.querySelector('#head-profile').getAttribute('href');
        await img.decode();
        return img.naturalWidth===1254 && img.naturalHeight===1254;
    }""")
    assert "radial-gradient" in diagram.evaluate("svg=>getComputedStyle(svg).backgroundImage")
    capture("uncovered")
    assert diagram.evaluate("""svg=>{
        const polygons=[...svg.querySelectorAll('.zone-fills path')];
        const outline=svg.querySelector('#head-clip path');
        if(svg.clientHeight>260 || Math.abs(polygons[0].getCTM().a)>.46)return false;
        if(!outline.getAttribute('d').includes('Q') || polygons.length!==8) return false;
        const landmarks={
            ParietalHead:[[445,432],[579,457]], Eyes:[[340,565],[445,607],[591,585]],
            HeadCommon:[[350,734],[550,717],[341,825],[456,840],[651,785]],
            BackHead:[[783,326],[851,304],[840,415]],
            Jaw:[[369,932],[547,911],[599,947],[730,888],[767,833],[782,801]],
            NeckBack:[[747,899],[787,842]], NeckFront:[[600,965],[660,940]],
            Ears:[[810,657],[883,750]],
        };
        for(const [key,pts] of Object.entries(landmarks)){
            const path=polygons.find(p=>p.dataset.zone===key);
            if(!pts.every(([x,y])=>path.isPointInFill(new DOMPoint(x,y))))return false;
        }
        // Flood-fill each clipped zone. A diagonal boundary can cross one row more than once.
        const width=232, grid=new Uint8Array(width*316);
        for(let row=1;row<=314;row++)for(let col=1;col<=230;col++){
            const pt=new DOMPoint(277.37+3*col,152.18+3*row);
            if(!outline.isPointInFill(pt))continue;
            const hits=polygons.filter(el=>el.isPointInFill(pt));
            if(hits.length!==1)throw Error('Invalid coverage at '+pt.x+','+pt.y);
            grid[row*width+col]=polygons.indexOf(hits[0])+1;
        }
        const seen=new Set();
        for(let i=0;i<grid.length;i++){
            const id=grid[i];
            if(!id)continue;
            if(seen.has(id))throw Error('Disconnected zone '+polygons[id-1].dataset.zone);
            seen.add(id);
            const pending=[i];
            grid[i]=0;
            while(pending.length){
                const n=pending.pop();
                for(const k of [n-1,n+1,n-width,n+width]){
                    if(grid[k]!==id)continue;
                    grid[k]=0;
                    pending.push(k);
                }
            }
        }
        if(seen.size!==8)return false;
        return [...svg.querySelectorAll('.zone-label')].every(g=>{
            const c=g.querySelector('circle'), k=g.dataset.zone, m=polygons[0].getCTM();
            const screen=new DOMPoint(c.cx.baseVal.value,c.cy.baseVal.value).matrixTransform(c.getCTM());
            const pt=screen.matrixTransform(m.inverse());
            const point=polygons.find(el=>el.dataset.zone===k);
            const line=g.querySelector('path'), length=line.getTotalLength();
            const [start,y,elbow,end,ty,tx]=line.getAttribute('d').split(/[MHL ]+/).slice(1).map(Number);
            const left=['Eyes','HeadCommon','Jaw','NeckFront'].includes(k);
            const ordered=left?start<elbow&&elbow<end&&end<tx:start>elbow&&elbow>end&&end>tx;
            if(start!==(left?157:443) || !ordered)throw Error(k+' leader has the wrong layout');
            if(Math.abs(Math.abs(end-elbow)-Math.abs(ty-y))>.001)throw Error(k+' bend is not 45 degrees');
            const toModel=m.inverse().multiply(line.getCTM());
            let entered=false;
            for(let d=0;d<length;d+=.25){
                const sample=line.getPointAtLength(d).matrixTransform(toModel);
                if(!outline.isPointInFill(sample)){
                    if(entered)throw Error(k+' leader leaves the head');
                    continue;
                }
                if(!point.isPointInFill(sample))throw Error(k+' leader crosses another zone');
                entered=true;
            }
            const endpoint=line.getPointAtLength(length).matrixTransform(toModel);
            if(!entered || Math.hypot(pt.x-endpoint.x,pt.y-endpoint.y)>.01)return false;
            return point.isPointInFill(pt) && outline.isPointInFill(pt) &&
                m.a>0 && g.querySelector('text').getCTM().a>0;
        });
    }""")
    wear("head", "59ef13ca86f77445fd0e2483")
    assert levels() == [2] * 8
    assert cards.count() == 1 and not matches.count()
    assert cards.locator(".armor-regions b").inner_text().count("、") == 7
    assert "独立装备" not in panel.inner_text()
    for shape in fills.all():
        shape.evaluate("n=>n.dispatchEvent(new Event('click'))")
        key = shape.get_attribute("data-zone")
        assert diagram.locator(".zone-label[aria-pressed=true]").get_attribute("data-zone") == key
        assert panel.locator(".armor-layer").count() == 1
    wear("head", "5c08f87c0db8340019124324")
    check_grade_order(page)
    assert levels() == [2, 2, 2, 0, 1, 1, 1, 1]
    diagram.locator(".zone-label[data-zone=Eyes]").evaluate("el=>el.dispatchEvent(new Event('click'))")
    assert cards.count() == matches.count() == 1 and cards.locator(".armor-stats").count() == 2
    assert matches.locator(".armor-item b").inner_text() == "1 级"
    assert "玻璃" in matches.locator(".armor-stats").first.inner_text()
    assert panel.locator(".armor-blunt").all_inner_texts() == ["9.9%", "22.5%"]
    assert panel.locator(".armor-xyz b").first.inner_text() == "0.2 / 0.6 / 60"
    capture("protection-shpm")
    transparent = fills.evaluate_all("els=>els.map(el=>getComputedStyle(el).fillOpacity==='0')")
    assert transparent == [n == 0 for n in levels()]
    wear("head", "5a7c4850e899ef00150be885")
    wear("eyes", "5b432be65acfc433000ed01f")
    assert levels() == [3, 3, 3, 0, 0, 0, 0, 0]
    assert cards.count() == 2 and not matches.count()
    assert "未标注部位" in cards.filter(has_text="6B34").inner_text()
    activate(page, "[data-head-clear]")
    wear("ears", "69413241b1ce1e5fbb09ed0a")
    wear("head", HELMET)
    wear("head/5a17e402fcdbcb00165aa6d1", "5a16badafcdbcb001865f72d")
    wear("head/5a17e402fcdbcb00165aa6d1/5a17e4c4fcdbcb001865f747", "5a16ba61fcdbcb098008728a")
    wear("head/5c0e6a91d174af029e696b31", "5c0e66e2d174af02a96252f4")
    activate(page, "[data-head-slot=head]")
    assert cards.count() == 4 and not matches.count()
    original = cards.evaluate_all("els=>els.map(el=>el.dataset.armorId)")
    assert len(set(original)) == 4
    assert panel.locator(".armor-layers").evaluate("el=>el.scrollHeight<=el.clientHeight")
    size = panel.bounding_box()
    assert size and size["height"] <= 1184
    assert "耐久" not in panel.inner_text()
    assert cards.locator(".armor-stats").evaluate_all("""els=>els.every(el=>{
        const cells=[...el.children];
        const [material,blunt,regions,xyz]=cells;
        const labels=cells.map(c=>c.firstChild.textContent).join('|');
        return cells.length===4 && labels==='材料|钝伤传递|防护区域|跳弹 X/Y/Z' &&
            material.offsetTop===blunt.offsetTop && regions.offsetTop===xyz.offsetTop &&
            material.offsetTop<regions.offsetTop && material.offsetLeft===regions.offsetLeft &&
            blunt.offsetLeft===xyz.offsetLeft && material.offsetWidth===blunt.offsetWidth &&
            cells.every(c=>c.scrollWidth<=c.clientWidth);
    })""")
    capture("all-items")
    panel.locator(".armor-layers").evaluate("el=>el.scrollTop=el.scrollHeight")
    diagram.locator(".zone-label[data-zone=ParietalHead]").evaluate("el=>el.dispatchEvent(new Event('click'))")
    assert levels() == [5, 4, 3, 0, 0, 0, 2, 2]
    assert cards.count() == 4 and matches.count() == 2
    assert cards.evaluate_all("els=>els.map(el=>el.classList.contains('matched'))") == [True, True, False, False]
    assert not panel.locator(".armor-layers").evaluate("el=>el.scrollTop")
    assert matches.locator(".armor-item b").all_inner_texts() == ["5 级", "4 级"]
    assert matches.locator(".armor-blunt").all_inner_texts() == ["7.92%", "14.31%"]
    assert matches.locator(".armor-xyz b").first.inner_text() == "0.3 / 0.7 / 85"
    assert panel.locator(".head-protection").evaluate("el=>el.scrollHeight<=el.clientHeight")
    assert page.locator('[data-head-id="5c08f87c0db8340019124324"] .head-grade').inner_text() == "防护 1–2 级"
    capture("protection")
    page.screenshot(path=SHOTS / "head-elbows.png")
    diagram.locator(".zone-fills [data-zone=ParietalHead]").evaluate("el=>el.dispatchEvent(new Event('click'))")
    assert not matches.count() and cards.evaluate_all("els=>els.map(el=>el.dataset.armorId)") == original
    diagram.locator(".zone-fills [data-zone=ParietalHead]").evaluate("el=>el.dispatchEvent(new Event('click'))")
    assert levels() == [5, 4, 3, 0, 0, 0, 2, 2]
    activate(page, "#audio-tab")
    audio_size = panel.locator(".head-audio").bounding_box()
    assert audio_size and all(audio_size[k] == size[k] for k in ("x", "y", "width"))
    assert panel.locator(".head-protection").is_hidden()
    assert not page.locator(".head-grade:visible").count()
    assert panel.locator(".audio-boost").inner_text() == "+5.5%"
    capture("effects-audio")
    activate(page, "#protection-tab")
    assert panel.bounding_box() == size and matches.count() == 2
    preview = page.locator('[data-head-id="5a7c4850e899ef00150be885"]')
    preview.evaluate("el=>el.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}))")
    assert levels() == [3, 3, 3, 0, 0, 0, 0, 0]
    assert diagram.locator(".zone-label.changed").count() == 4
    assert page.locator(".head-extensions .head-slot").count() == 6
    capture("protection-preview")
    preview.evaluate("el=>el.dispatchEvent(new MouseEvent('mouseout',{bubbles:true,relatedTarget:el.parentNode}))")
    assert levels() == [5, 4, 3, 0, 0, 0, 2, 2]
    activate(page, '[data-remove-slot="head/5c0e6a91d174af029e696b31"]')
    assert levels() == [4, 4, 3, 0, 0, 0, 2, 2]
    activate(page, '[data-remove-slot="head/5a17e402fcdbcb00165aa6d1"]')
    assert levels() == [4, 4, 0, 0, 0, 0, 0, 0]
    wear("head", "5ea17ca01412a1425304d1c0")
    wear("head/5ea17ca01412a1425304d1c3", "5ea18c84ecf1982c7712d9a2")
    assert levels() == [6, 6, 0, 0, 0, 0, 0, 0]
    assert matches.locator(".armor-item b").all_inner_texts() == ["6 级", "4 级"]
    activate(page, "[data-head-clear]")
    assert levels() == [0] * 8
    activate(page, "#audio-tab")
    print("PASS PNG profile: eight zones, per-item details, zone ranking, XYZ, preview and audio")


def run(page: Page, url: str) -> None:
    page.set_default_timeout(8000)
    page.goto(url + "#/head", wait_until="networkidle", timeout=30000)
    options = page.locator(".head-option")
    roots = page.locator(".head-roots .head-slot")
    children = page.locator(".head-extensions .head-slot")
    roots.first.wait_for(timeout=25000)
    assert roots.evaluate_all("els=>els.map(el=>el.dataset.headSlot)") == ["ears", "face", "eyes", "head"]
    assert roots.evaluate_all("""els=>{
        const [a,b,c,h]=els.map(el=>el.getBoundingClientRect());
        return a.top===b.top && b.top===c.top && a.right<b.left && b.right<c.left &&
            h.left===a.left && Math.abs(h.right-c.right)<1 && h.top>a.bottom &&
            els.every(el=>el.querySelector('.head-count').offsetHeight<24);
    }""")
    assert not children.count()
    masks = page.locator(".head-placeholder").evaluate_all(
        "els=>els.map(el=>getComputedStyle(el).maskImage.split('/').pop().split('.png')[0])"
    )
    assert masks == ["headset", "balaclava", "goggles", "helmet"]
    page.wait_for_load_state("networkidle")
    page.wait_for_function("""()=>performance.getEntriesByType('resource')
        .filter(r=>r.name.includes('/head-art/') && r.decodedBodySize>0).length>=4""")
    page.screenshot(path=SHOTS / "empty.png")
    page.locator(".head-kit").screenshot(path=SHOTS / "slots.png")
    check_protection(page)

    def pick(key: str) -> None:
        activate(page, f'[data-head-slot="{key}"]')
        flags = options.evaluate_all("els=>els.map(el=>el.ariaDisabled)")
        assert flags and sorted(flags) == flags
        if "/" not in key:
            check_grade_order(page)

    def wear(key: str) -> None:
        activate(page, f'[data-head-id="{key}"][aria-disabled=false]')
        assert page.locator(f'[data-head-id="{key}"][aria-pressed=true]').count()

    def explain(key: str) -> str:
        option = page.locator(f'[data-head-id="{key}"][aria-disabled=true]')
        option.evaluate("el=>el.scrollIntoView({block:'center'})")
        page.evaluate("()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))")
        option.evaluate("el=>el.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}))")
        tip = page.locator("#head-tip")
        assert tip.is_visible()
        assert tip.evaluate("el=>el.getBoundingClientRect().bottom<=innerHeight")
        return tip.inner_text()

    def search(text: str) -> None:
        page.locator("#head-search").evaluate(
            "(el,q)=>{el.value=q;el.dispatchEvent(new Event('input',{bubbles:true}))}", text
        )

    def highlights(*keys: str) -> None:
        slots = page.locator(".head-slot.is-conflict")
        assert sorted(slots.evaluate_all("els=>els.map(el=>el.dataset.headSlot)")) == sorted(keys)
        assert page.locator(".head-option.is-previewed").count() == int(bool(keys))
        assert page.locator("#head-tip").is_visible() == bool(keys)
        if keys:
            assert slots.evaluate_all("""els=>els.every(el=>{
                const style=getComputedStyle(el);
                return style.backgroundColor==='rgb(63, 40, 40)' && style.borderLeftColor==='rgb(242, 162, 162)';
            })""")
            assert page.locator("#head-tip b").inner_text() == f"与 {len(keys)} 件已装备物品冲突"

    for slot, count in (("eyes", 40), ("face", 127), ("head", 151), ("ears", 23)):
        pick(slot)
        assert options.count() == count
        if slot == "head":
            activate(page, "#protection-tab")
            check_grade_order(page)
            assert options.first.locator(".head-grade").is_visible()
            assert options.locator(".head-grade").filter(has_text="3–4 级").count()
            page.wait_for_load_state("networkidle")
            page.screenshot(path=SHOTS / "ranked.png")
            search("头盔")
            check_grade_order(page)
            search("")
            activate(page, "#audio-tab")
    wear(EARS)
    assert page.locator(".head-placeholder").count() == 3
    pick("eyes")
    wear(EYES)
    pick("head")
    tally = page.locator(".head-tally")
    check_tally(page)
    assert page.locator(".head-remove").count() == 2
    assert "阻挡耳机" in explain("68a6d95addf0111c2f04c9c3")
    highlights("ears", "eyes")
    search(HELMET)
    highlights()
    assert options.count() == 1
    assert tally.locator("[role=button]").count() == 1
    activate(page, ".head-tally span:first-of-type")
    assert page.locator("#head-search").input_value() == HELMET
    wear(HELMET)
    assert children.count() == 5
    pick(EAR_SLOT)
    assert "只能佩戴一副耳机" in explain("5a16b9fffcdbcb0176308b34")
    assert not page.locator(".head-audio.audio-preview").count()
    assert not page.locator(".head-effects.trying").count()
    highlights("ears")
    pick(SLOT)
    highlights()
    assert options.count() == 5
    wear(MOUNT)
    assert children.count() == 6
    pick(children.nth(2).get_attribute("data-head-slot") or "")
    wear(SECOND)
    assert children.count() == 7
    assert page.locator(".head-extensions > ul > li").count() == 5
    pick(children.nth(3).get_attribute("data-head-slot") or "")
    wear(THIRD)
    pick("face")
    text = explain(MASK)
    assert all(label in text for label in ("头部 · ", "眼部 · ", "耳机 · ", "同时覆盖眼部"))
    assert "物品互斥" in text and page.locator(".head-option[aria-disabled=false]").count()
    highlights("ears", "eyes", "head")
    page.screenshot(path=SHOTS / "conflicts.png")
    page.locator(".head-option.is-previewed").evaluate(
        "el=>el.dispatchEvent(new MouseEvent('mouseout',{bubbles:true,relatedTarget:el.parentNode}))"
    )
    highlights()
    assert page.locator("[data-head-slot=face][aria-pressed=true]").count() == 1
    page.locator(f'[data-head-id="{MASK}"]').evaluate("el=>el.focus({preventScroll:true})")
    highlights("ears", "eyes", "head")
    page.locator("#head-search").evaluate("el=>el.focus({preventScroll:true})")
    highlights()
    explain(MASK)
    explain("6a83168651cfbe231b091a0f")
    assert page.locator(".head-extensions .is-conflict").count() >= 2
    assert not page.locator("[data-head-slot=head].is-conflict").count()
    page.locator(".head-scroll").evaluate("el=>el.dispatchEvent(new Event('scroll'))")
    highlights()
    activate(page, f'[data-head-id="{MASK}"]')
    assert not page.locator("[data-remove-slot=face]").count()
    page.locator(".head-option[aria-disabled=false]").first.evaluate("el=>el.click()")
    assert page.locator("[data-remove-slot=face]").count()
    activate(page, "[data-global-mode=pvp]")
    assert children.count() == 7
    pick(SLOT)
    page.wait_for_function("()=>[...document.querySelectorAll('.head-option img')].every(i=>i.complete)")
    page.screenshot(path=SHOTS / "extensions.png")
    wear(MOUNT)
    assert children.count() == 7
    wear("5c0558060db834001b735271")
    assert children.count() == 5
    activate(page, "[data-remove-slot=head]")
    assert children.count() == 0 and page.locator(".head-remove").count() == 3
    activate(page, "[data-head-clear]")
    assert roots.count() == 4 and page.locator(".head-remove").count() == 0
    assert page.locator(".head-placeholder").count() == 4
    activate(page, "#audio-tab")
    audio = page.locator(".head-audio")
    assert audio.locator(".audio-summary").is_hidden()
    assert audio.locator(".audio-details").is_hidden()
    pick("face")
    wear("572b7f1624597762ae139822")
    pick("head")
    wear(HELMET)
    assert not audio.locator(".audio-item,.audio-grade,.audio-pair").count()
    wear("5a7c4850e899ef00150be885")
    assert audio.locator(".audio-item").count() == 1
    assert audio.locator(".audio-summary .audio-pair").count() == 1
    assert audio.locator(".audio-model").is_hidden()
    assert "面部削弱" not in audio.inner_text()
    pick("ears")
    wear("6033fa48ffd42c541047f728")
    assert audio.locator("[data-audio-mode=absolute]").get_attribute("aria-pressed") == "true"
    assert audio.locator(".audio-channel b").all_inner_texts() == ["-3", "-8", "-6", "-7.5"]
    assert audio.locator(".audio-tone .audio-meter").count() == 3
    assert audio.locator(".audio-tone .audio-meter").evaluate_all(
        "bars=>new Set(bars.map(el=>el.clientWidth)).size===1 && bars.every(el=>el.clientWidth>0)"
    )
    assert audio.locator(".audio-tone .less .audio-meter i").evaluate("el=>parseFloat(el.style.left)<50")
    assert audio.locator(".audio-tone .more .audio-meter i").evaluate("el=>parseFloat(el.style.left)===50")
    assert audio.locator(".audio-tone .audio-flat").count() == 1
    page.wait_for_function("()=>[...document.querySelectorAll('.head-audio img')].every(i=>i.complete)")
    audio.screenshot(path=SHOTS / "m32-absolute.png")
    activate(page, "[data-audio-mode=relative]")
    assert audio.locator(".audio-channel b").all_inner_texts() == ["+1", "0", "0", "+2.5"]
    assert audio.locator(".audio-details summary").inner_text() == "详细"
    activate(page, ".audio-details summary")
    details = audio.locator(".audio-details div").first
    assert not any(t in details.inner_text() for t in ("Tarkov.dev", "carlsmei", "中位数", "倍频程", "未提供", "M13"))
    assert details.locator(".audio-pair").filter(has_text="自身动作").locator("b").inner_text() == "-3"
    assert details.locator(".audio-pair b").all_inner_texts()[-3:] == ["-1.52", "0.78", "-0.20"]
    audio.evaluate("el=>el.scrollTop=el.scrollHeight")
    audio.locator(".audio-details").screenshot(path=SHOTS / "m32-details.png")
    activate(page, ".audio-details summary")
    audio.screenshot(path=SHOTS / "m32-relative.png")
    activate(page, "[data-head-clear]")
    # Two direct helmet slots. The second must stay connected past the expanded first.
    pick("ears")
    wear("69413241b1ce1e5fbb09ed0a")
    pick("head")
    wear("5a7c4850e899ef00150be885")
    assert page.locator("#audio-tab[aria-selected=true]").inner_text() == "音效影响"
    assert audio.locator(".audio-boost").inner_text() == "+5.5%"
    assert audio.locator(".audio-grade[data-level=Low]").first.inner_text() == "轻度"
    assert audio.locator(".audio-channel b").all_inner_texts() == ["+2", "+3", "0", "0"]
    assert audio.locator(".audio-tone b").all_inner_texts() == ["↓ 整体减弱", "↓ 局部削弱", "↑ 局部提升"]
    assert audio.locator(".audio-tone .less .audio-meter").count() == 2
    assert audio.locator(".audio-tone .more .audio-meter").count() == 1
    assert audio.locator(".audio-tone small").all_inner_texts() == ["-4.7 至 -4.4 dB", "1.6 kHz × 0.6", "4.9 kHz × 1.3"]
    assert audio.evaluate(
        "el=>el.getBoundingClientRect().left>document.querySelector('.head-catalog').getBoundingClientRect().right"
    )
    assert not any(x in audio.text_content() for x in ("静态估算 · 相对中位数", "相对系数 1", "箭头只表示", "方案音效"))
    assert not audio.locator("select").count()
    assert "比较基准" not in audio.text_content()
    activate(page, ".audio-details summary")
    assert "Tarkov.dev" not in audio.inner_text() and "carlsmei" not in audio.inner_text()
    assert "15 组中位数" not in audio.inner_text() and "护具按件列出" not in audio.inner_text()
    audio.screenshot(path=SHOTS / "audio-details.png")
    activate(page, ".audio-details summary")
    pick("ears")
    page.wait_for_function("()=>[...document.querySelectorAll('.head-audio img')].every(i=>i.complete)")
    audio.screenshot(path=SHOTS / "audio.png")
    page.screenshot(path=SHOTS / "audio-workbench.png")

    def preview(key: str) -> None:
        candidate = page.locator(f'[data-head-id="{key}"][aria-disabled=false]')
        candidate.evaluate("el=>el.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}))")
        assert audio.locator(".audio-status").inner_text() == "候选预览"

    def leave(key: str) -> None:
        page.locator(f'[data-head-id="{key}"]').evaluate(
            "el=>el.dispatchEvent(new MouseEvent('mouseout',{bubbles:true,relatedTarget:el.parentNode}))"
        )
        assert audio.locator(".audio-status").inner_text() == "当前装备"

    vi = "69c1632ca078dbb51e0e31b5"
    preview(vi)
    assert audio.locator(".tone-previous").count() == 3
    assert audio.locator(".tone-result b").first.inner_text() == "↑ 整体增强"
    assert "+13.5%" in audio.locator(".audio-boost").inner_text()
    assert "+5.5%" in audio.locator(".audio-before").first.inner_text()
    assert audio.locator(".audio-channel b").first.inner_text() == "+2 → -3"
    page.wait_for_function("()=>[...document.querySelectorAll('.head-audio img')].every(i=>i.complete)")
    audio.screenshot(path=SHOTS / "audio-preview.png")
    leave(vi)
    assert audio.locator(".audio-boost").inner_text() == "+5.5%"
    activate(page, "[data-audio-mode=absolute]")
    preview(vi)
    assert audio.locator(".audio-channel b").first.inner_text() == "-2 → -7"
    leave(vi)
    assert audio.locator(".audio-channel b").all_inner_texts() == ["-2", "-5", "-6", "-10"]
    # Exercise every independent and helmet-mounted profile at the actual sidebar width.
    assert audio.evaluate("""panel=>{
        const ui=TarkovApp.ui, test=panel.cloneNode(false);
        panel.replaceWith(test);
        try {
            const audio=ui.headAudioPanel(test), ids=Object.keys(ui.headAudio.phones);
            const slot=id=>({key:'ears', item:ui.byId.get(id)});
            function check(){
                return test.querySelectorAll('.tone-result').length===3 &&
                    !/NaN|undefined/.test(test.textContent) &&
                    [...test.querySelectorAll('.audio-tone,.tone-result,.audio-tone small,.audio-channel')]
                        .every(el=>el.scrollWidth<=el.clientWidth+1);
            }
            return ids.length===28 && ids.every(id=>{
                audio.update([slot(id)]);
                if(!check())return false;
                for (const mode of ['relative','absolute']) {
                    test.querySelector('[data-audio-mode='+mode+']').click();
                    const values=ui.headAudio.phones[id].channels;
                    const actual=[...test.querySelectorAll('.audio-channel b')].map(b=>Number(b.textContent));
                    const expected=values.map((x,i)=>mode==='relative'?x-ui.headAudio.median.channels[i]:x);
                    if(actual.join()!==expected.join() || !check())return false;
                }
                const saved=test.querySelector('.audio-model').textContent;
                audio.preview([slot(ids[0])],slot(ids[0]).item);
                if(!check())return false;
                audio.restore();
                return test.querySelector('.audio-model').textContent===saved;
            });
        } finally { test.replaceWith(panel); }
    }""")
    pick("head")
    high = "5aa7e276e5b5b000171d0647"
    preview(high)
    assert audio.locator(".audio-summary [data-level=High]").inner_text() == "重度"
    high_color = audio.locator(".audio-summary [data-level=High]").evaluate("el=>getComputedStyle(el).color")
    leave(high)
    low_color = audio.locator(".audio-summary [data-level=Low]").evaluate("el=>getComputedStyle(el).color")
    # Exercise the otherwise absent middle tier in this isolated browser only.
    page.evaluate("id=>{TarkovApp.ui.headAudio.levels[id]='Medium'}", high)
    preview(high)
    mid = audio.locator(".audio-summary [data-level=Medium]")
    assert mid.inner_text() == "中度"
    assert len({low_color, mid.evaluate("el=>getComputedStyle(el).color"), high_color}) == 3
    leave(high)
    page.evaluate("id=>{TarkovApp.ui.headAudio.levels[id]='High'}", high)
    pick("head/5a7c4850e899ef00150be888")
    wear(MOUNT)
    pick(children.nth(1).get_attribute("data-head-slot") or "")
    wear("68d159d46c606e46b605094d")
    pick(children.nth(2).get_attribute("data-head-slot") or "")
    wear("5c066e3a0db834001b7353f0")
    assert page.locator(".head-extensions > ul > li").count() == 2
    assert page.locator(".head-extensions li.on-path").count() == 3
    assert page.locator(".head-origin small").inner_text() == "2 个扩展槽"
    assert page.locator(".head-extensions").evaluate("""tree=>{
        const helmet=document.querySelector('[data-head-slot=head]').getBoundingClientRect();
        const [first,last]=tree.querySelectorAll(':scope > ul > li');
        const rail=getComputedStyle(first,'::before');
        const branch=getComputedStyle(last.firstElementChild,'::before');
        const a=first.getBoundingClientRect(), b=last.getBoundingClientRect();
        return a.top===helmet.bottom && a.left>helmet.left && b.left===a.left && a.bottom===b.top &&
            rail.borderLeftStyle==='solid' && branch.borderBottomStyle==='solid' &&
            parseFloat(rail.height)===a.height && tree.scrollHeight===tree.clientHeight;
    }""")
    page.wait_for_function("()=>[...document.querySelectorAll('.head-workbench img')].every(i=>i.complete)")
    page.locator(".head-kit").screenshot(path=SHOTS / "helmet-tree.png")
    pick("head/5a7c4baae899ef001617277d")
    assert page.locator(".head-extensions li.on-path").count() == 1
    activate(page, "[data-head-clear]")
    page.goto(url + "#/head?helmetId=" + HELMET)
    page.locator("[data-remove-slot=head]").wait_for()
    assert children.count() == 5
    pick(EAR_SLOT)
    wear("5a16b9fffcdbcb0176308b34")
    assert audio.locator(".audio-boost").inner_text() == "+10%"
    pick("head")
    preview("5a7c4850e899ef00150be885")
    assert not audio.locator(".audio-boost").count()
    leave("5a7c4850e899ef00150be885")
    assert audio.locator(".audio-boost").inner_text() == "+10%"
    activate(page, f'[data-remove-slot="{EAR_SLOT}"]')
    assert not audio.locator(".audio-boost").count()
    pick(SLOT)
    wear("689dbded6c7e684817080c29")
    pick(SLOT + "/689dbded6c7e684817080c2b")
    wear("689b889473ebd6871805edd6")
    pick("face")
    text = explain("6a83168651cfbe231b091a0f")
    assert "类别互斥" in text and "槽位冲突" in text
    highlights(SLOT + "/689dbded6c7e684817080c2b")
    page.locator(".head-option.is-previewed").evaluate(
        "el=>el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))"
    )
    highlights()
    page.goto(url + "#/items?itemId=" + EYES)
    activate(page, '#item-detail a[href*="/head?itemId="]')
    page.locator("[data-remove-slot=eyes]").wait_for()
    assert children.count() == 6
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.wait_for_load_state("networkidle")
    print("PASS: four slots, nested mounts, ordering, blockers, conflict tooltip, replacement, reset and link")


if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    with service(PROJECT.parent / "cli/var/tarkov_optimizer.db", SERVER) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)
        try:
            page = browser.new_page(viewport={"width": 2560, "height": 1440})
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            run(page, url)
            assert not errors, errors
        finally:
            browser.close()
