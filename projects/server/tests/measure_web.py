"""Headless desktop measurements for visible icons and real streamed job phases."""

import argparse
import json
import time
from pathlib import Path

from check_browser import CHROME, tunnel
from playwright.sync_api import sync_playwright

BOOT = r"""
performance.setResourceTimingBufferSize(6000);
window.samples=[];
window.loadedIcons=new WeakMap();
document.addEventListener('load',ev=>{
  if (ev.target instanceof HTMLImageElement) loadedIcons.set(ev.target,performance.now());
},true);
"""
BUFFER = r"""
// Deliberately deliver the calculation body only at EOF, without delaying the API itself.
const originalFetch=window.fetch;
window.fetch=async(...params)=>{
 const res=await originalFetch(...params);
 if(!String(params[0]).startsWith('/api/run/loadout/'))return res;
 const bytes=await res.arrayBuffer();
 return new Response(bytes,{status:res.status,headers:{'Content-Type':'application/x-ndjson'}});
};
"""
TRIAL = r"""() => {
 const root=document.getElementById('loadouts-result-slot');
 const start=performance.now();
 const record=()=>{
   const node=root.querySelector('.solve-progress');
   const state=TarkovApp.store.getJob('loadout/optimize:pve');
   const last=state?.progress?.at(-1);
   const stage=node?.querySelector('[role=status]')?.textContent;
   const elapsed=node?.querySelector('.solve-time')?.textContent;
   const code=last?.message||last?.phaseCode||state?.status;
   const entry=[Math.round(performance.now()-start),code,stage,elapsed];
   if (String(entry.slice(1))!==String(samples.at(-1)?.slice(1))) samples.push(entry);
   if (state?.status==='succeeded'||state?.status==='cancelled'||state?.status==='failed'){
     observer.disconnect();
     window.finish=performance.now();
   }
 };
 const observer=new MutationObserver(record);
 observer.observe(root,{childList:true,subtree:true,characterData:true});
 document.querySelector('#form-loadout-active').requestSubmit();
 record();
}"""
VISIBLE = r"""([area,selector,t0])=>{
 const panel=document.querySelector(area);
 const b=panel.getBoundingClientRect();
 const imgs=[...panel.querySelectorAll(selector)].filter(el=>{
   const r=el.getBoundingClientRect();
   return r.width>0 && r.height>0 && r.bottom>Math.max(0,b.top) && r.top<Math.min(innerHeight,b.bottom)
       && r.right>Math.max(0,b.left) && r.left<Math.min(innerWidth,b.right);
 });
 const loaded=imgs.filter(el=>el.complete && el.naturalWidth>0);
 const times=loaded.map(el=>Math.max(0,Math.round((loadedIcons.get(el)||performance.now())-t0))).sort((x,y)=>x-y);
 return {visible:imgs.length,loaded:loaded.length,first:times[0],last:times.at(-1),now:performance.now(),
     p50:times[Math.floor(times.length*.5)],p95:times[Math.floor(times.length*.95)]}
}"""
METRICS = r"""t0=>{
 const req=performance.getEntriesByType('resource').filter(e=>e.startTime>=t0-3 && new URL(e.name).pathname.startsWith('/api/icon'));
 const sent=req.filter(e=>e.transferSize);
 return {resources:req.length,network:sent.length,bytes:sent.reduce((s,e)=>s+e.transferSize,0),
   protocol:[...new Set(sent.map(e=>e.nextHopProtocol))],
   ttfbMs:sent.length?Math.round(sent.reduce((s,e)=>s+e.responseStart-e.requestStart,0)/sent.length):0,
   lastNetwork:sent.length?Math.round(Math.max(...sent.map(e=>e.responseEnd))-t0):0}
}"""


def wait(page, expr, limit=80):
    start = time.monotonic()
    while time.monotonic() - start < limit:
        if page.evaluate(expr):
            return
        page.wait_for_timeout(70)
    raise TimeoutError(expr)


def icons(page, area, selector, t0):
    for _ in range(400):
        data = page.evaluate(VISIBLE, [area, selector, t0])
        if data["visible"] and data["visible"] == data["loaded"]:
            break
        page.wait_for_timeout(80)
    page.wait_for_timeout(500)
    data = page.evaluate(VISIBLE, [area, selector, t0])
    del data["now"]
    data.update(page.evaluate(METRICS, t0))
    return data


def progress(page):
    wait(page, "!!document.querySelector('#form-loadout-active [data-field=root_item_id]')?.value")
    page.evaluate(TRIAL)
    wait(page, "!!window.finish", 100)
    data = page.evaluate("""() => {
        const job=TarkovApp.store.getJob('loadout/optimize:pve');
        return {status:job.status,error:job.error?.code, events:job.progress.length,
        samples,elapsed:Math.round(finish-job.startedAt),
        resource:performance.getEntriesByType('resource').filter(e=>e.name.endsWith('/api/run/loadout/optimize'))
          .map(e=>[Math.round(e.responseStart-e.startTime),Math.round(e.duration),e.transferSize,e.nextHopProtocol])};
    }""")
    data["polls"] = page.evaluate(
        "performance.getEntriesByType('resource').filter(e=>e.name.endsWith('/api/progress')).length"
    )
    if data["status"] == "succeeded":
        wait(page, "!!document.querySelector('.assembly') && !document.querySelector('.variant-loading')")
        data["icons"] = icons(page, ".assembly", ".node-icon img", page.evaluate("finish"))
    return data


def run(args):
    runs = []
    with tunnel(args.tunnel) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)
        try:
            page = browser.new_page(viewport={"width": 2560, "height": 1440})
            page.add_init_script(BOOT + (BUFFER if args.buffered else ""))
            if args.single:
                # Same assets and endpoint, but use the stock per-image path.
                page.add_init_script("delete window.IntersectionObserver;")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)[:120]))
            for name in args.case:
                page.goto("about:blank")
                route = {
                    "progress": "loadouts?tab=optimize&rootItemId=5447a9cd4bdc2dbd208b4567",
                    "preset": "loadouts?tab=preset",
                    "head": "head",
                    "market": "market",
                }[name]
                for attempt in range(args.repeat if name != "progress" else 1):
                    target = base + "/#/" + route
                    if page.url == target:
                        page.reload(wait_until="domcontentloaded", timeout=60000)
                    else:
                        page.goto(target, wait_until="domcontentloaded", timeout=60000)
                    wait(page, "window.TarkovApp?.ui?.items?.length>1000")
                    row = {
                        "case": name,
                        "iteration": attempt + 1,
                        "readyMs": page.evaluate("Math.round(performance.now())"),
                    }
                    if name == "progress":
                        row.update(progress(page))
                        print(name, {k: v for k, v in row.items() if k != "samples"}, flush=True)
                        print(
                            "updates",
                            len(row["samples"]),
                            "phases",
                            [
                                [r[0], r[1]]
                                for i, r in enumerate(row["samples"])
                                if not i or row["samples"][i - 1][1] != r[1]
                            ][:30],
                            flush=True,
                        )
                    else:
                        if name == "preset":
                            wait(page, "!!document.getElementById('preset-root')")
                            stamp = page.evaluate(
                                "() => {const start=performance.now();document.getElementById('preset-root').onclick();return start;}"
                            )
                            area, selector = ".part-results", "img"
                        elif name == "head":
                            wait(page, "!!document.querySelector('.head-scroll .head-option')")
                            stamp = page.evaluate(
                                "performance.getEntriesByType('resource').find(e=>e.name.includes('/api/choices?')).responseEnd"
                            )
                            area, selector = ".head-scroll", ".head-option img"
                        else:
                            wait(page, "!!document.querySelector('.mk-table')")
                            stamp = page.evaluate(
                                "performance.getEntriesByType('resource').find(e=>e.name.includes('/api/run/market/radar')).responseEnd"
                            )
                            area, selector = ".mk-list", ".mk-icon img"
                        row.update(icons(page, area, selector, stamp))
                        print(row, flush=True)
                    runs.append(row)
                    if args.out:
                        args.out.parent.mkdir(parents=True, exist_ok=True)
                        args.out.write_text(
                            json.dumps({"runs": runs, "errors": errors}, ensure_ascii=False, indent=2),
                            encoding="utf8",
                        )
            assert not errors, errors
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tunnel", type=int, default=0)
    parser.add_argument("--buffered", action="store_true")
    parser.add_argument("--single", action="store_true")
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument(
        "--case",
        nargs="+",
        choices=("progress", "head", "preset", "market"),
        default=["progress", "head", "preset"],
    )
    parser.add_argument("--out", type=Path)
    run(parser.parse_args())
