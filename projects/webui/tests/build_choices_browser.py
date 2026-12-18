"""Measure synchronous picker updates with a snapshot of the local desktop catalog."""

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from build_policies_browser import service
from loadout_browser import CHROME, PROJECT
from playwright.sync_api import sync_playwright

CHECK = """form => {
    const u = TarkovApp.ui;
    const root = form.querySelector('[data-picker=root_item_id]');
    const inputs = ['required_item_ids','excluded_item_ids'].map(k =>
        form.querySelector('[data-picker='+k+'] input[type=search]'));
    const allRoots = u.items.filter(x=>x.buildRoot);
    const roots = allRoots.filter(x=>!x.disabled);
    const modes = ['sights','magazine'];
    const reserved = new Set(allRoots.flatMap(r=>modes.flatMap(k=>u.build.candidates(r.id,k))));
    if (u.items.some(x=>!!x.buildPolicyPart!==reserved.has(x))) throw Error('incorrect global union');
    function checkAdvanced(parts) {
        const match=u.match;
        try {
            for (const [index,input] of inputs.entries()) {
                const expected=parts.filter(p=>!reserved.has(p) && (index || !(p.disabled || p.buildDisabled)));
                let actual;
                u.match=rows=>{actual=rows;return [];};
                input.dispatchEvent(new Event('input'));
                if(actual.length!==expected.length || actual.some((p,i)=>p!==expected[i]))
                    throw Error('unexpected advanced candidates');
            }
        } finally { u.match=match; }
    }
    checkAdvanced(u.buildParts);
    const metrics = ['sightingRange','capacity'];
    const times = {search:[], change:[]};
    const counts = [0,0];
    let largest;
    for (const policy of modes) form.querySelector('[name='+policy+'][value=require]').click();
    for (const item of roots) {
        const start = performance.now();
        root.use(item);
        times.change.push(performance.now()-start);
        const allowed = u.build.parts(item.id);
        checkAdvanced(allowed);
        if (allowed.some(x=>!x.buildEligible || x.buildRoot)) throw Error('root leakage');
        if (!largest || allowed.length>largest.partIndexes.length) largest=item;
        for (const [index,policy] of modes.entries()) {
            const box = form.querySelector('[data-part-policy='+policy+']');
            if (box.dataset.selected || box.querySelector('input')) throw Error('default');
            box.querySelector('[data-open-parts]').click();
            const dialog = document.querySelector('.part-dialog[open]');
            const sort = dialog.querySelector('[data-sort-parts]');
            for (const direction of [1,-1]) {
                if (direction===-1) sort.click();
                if (!sort.textContent.endsWith(direction===1?'↑':'↓')) throw Error('arrow');
                const expected = new Set(policy==='sights' ?
                    allowed.filter(x=>x.isSight).map(x=>x.id) : item.magazines);
                let prior=-Infinity;
                for (const row of dialog.querySelectorAll('input[type=radio]')) {
                    const part = u.byId.get(row.value);
                    const metric = part.gameStats?.[metrics[index]];
                    const value = metric==null ? Infinity : direction*metric;
                    if (!expected.delete(row.value) || !allowed.includes(part) || value<prior) throw Error('options');
                    if (row.disabled!==!!(part.disabled || part.buildDisabled)) throw Error('disabled');
                    prior=value;
                    if (direction===1) counts[index]++;
                }
                if (expected.size) throw Error('missing');
            }
            dialog.close();
            dialog.remove();
        }
    }
    root.use(largest);
    for (let i=0;i<100;i++) {
        const input=inputs[i%2];
        input.value=['a','m','瞄','30',''][i%5];
        const start=performance.now();
        input.dispatchEvent(new Event('input',{bubbles:true}));
        times.search.push(performance.now()-start);
    }
    for (const input of inputs) input.closest('[data-picker]').resetSelection();
    const report={roots:roots.length, global:u.buildParts.length, largest:largest.partIndexes.length, counts,
        reserved:reserved.size, advanced:u.buildParts.length-reserved.size};
    for (const [name,samples] of Object.entries(times)) {
        samples.sort((a,b)=>a-b);
        report[name]=[0.5,0.95,1].map(q=>+samples[Math.ceil(samples.length*q)-1].toFixed(2));
    }
    if (document.documentElement.scrollWidth>innerWidth) throw Error('overflow');
    return report;
}"""


def main() -> None:
    source = PROJECT.parent / "cli/var/tarkov_optimizer.db"
    with tempfile.TemporaryDirectory(dir=PROJECT / ".test-runs") as folder:
        db = Path(folder) / "bench.db"
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(db)) as dst,
        ):
            src.backup(dst)
        with service(db) as url, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=CHROME, headless=True)
            try:
                page = browser.new_page(viewport={"width": 2560, "height": 1440})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url + "#/loadouts?tab=optimize", wait_until="networkidle")
                form = page.locator("#form-loadout-active")
                print("Synchronous DOM updates (median, p95, max ms)", form.evaluate(CHECK))
                assert not errors, errors
            finally:
                browser.close()


if __name__ == "__main__":
    main()
