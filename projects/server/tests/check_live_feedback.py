"""Check fast scrolling, cached icons, a failed pack, and cancellation using a private candidate."""

import argparse

from check_browser import CHROME, tunnel
from measure_web import BOOT, BUFFER, TRIAL, icons, wait
from playwright.sync_api import sync_playwright


def test(browser, base):
    page = browser.new_page(viewport={"width": 2560, "height": 1440})
    page.add_init_script(BOOT + BUFFER)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)[:100]))
    target = base + "/#/head"
    page.goto(target, wait_until="domcontentloaded", timeout=60000)
    wait(page, "!!document.querySelector('.head-scroll .head-option img')")
    stamp = page.evaluate("""()=>{
      const el=document.querySelector('.head-scroll');
      for(let i=0;i<7;i++)el.scrollTop=el.scrollHeight*i/6;
      return performance.now();
    }""")
    rows = icons(page, ".head-scroll", ".head-option img", stamp)
    assert rows["loaded"] == rows["visible"] and rows["loaded"], rows
    print("bottom visible", rows["loaded"], flush=True)
    stamp = page.evaluate("()=>{document.querySelector('.head-scroll').scrollTop=0;return performance.now()}")
    rows = icons(page, ".head-scroll", ".head-option img", stamp)
    assert rows["loaded"] == rows["visible"] and rows["loaded"], rows
    assert page.eval_on_selector_all(".head-scroll img", "els=>els.some(el=>el.src.startsWith('blob:'))")
    print("top visible", rows["loaded"], flush=True)
    page.goto(base + "/#/loadouts?tab=optimize&rootItemId=5447a9cd4bdc2dbd208b4567")
    wait(page, "!!document.querySelector('#form-loadout-active [data-field=root_item_id]')?.value")
    page.evaluate(TRIAL)
    wait(page, "samples.some(x=>x[1]?.startsWith('solver.'))", 12)
    history = page.evaluate("samples")
    assert any(row[3] and row[3] != "已用 0.0 秒" for row in history)
    page.evaluate("() => TarkovApp.api.cancelJob(document.querySelector('[data-stop]').dataset.stop)")
    wait(page, "!!window.finish", 5)
    assert page.evaluate("TarkovApp.store.getJob('loadout/optimize:pve').status") == "cancelled"
    assert page.locator(".solve-progress").count() == 0
    wait(page, "async()=>!(await (await fetch('/health')).json()).busy", 10)
    last = page.evaluate(
        "performance.getEntriesByType('resource').filter(x=>x.name.endsWith('/api/progress')).length"
    )
    page.wait_for_timeout(1650)
    assert last == page.evaluate(
        "performance.getEntriesByType('resource').filter(x=>x.name.endsWith('/api/progress')).length"
    )
    assert not errors, errors
    print("cancelled, no subsequent polling, compute slot released", flush=True)
    page.close()
    fallback = browser.new_page(viewport={"width": 2560, "height": 1440})
    fallback.add_init_script(BOOT)
    fallback.on("pageerror", lambda e: errors.append(str(e)[:100]))
    # An unrecognised version must fall back to the original public WebP route.
    fallback.route("**/api/icons/batch/**", lambda route: route.fulfill(status=404, body="missing"), times=1)
    fallback.goto(target, wait_until="domcontentloaded", timeout=60000)
    wait(fallback, "!!document.querySelector('.head-scroll .head-option img')")
    rows = icons(fallback, ".head-scroll", ".head-option img", 0)
    assert rows["loaded"] == rows["visible"] and rows["loaded"], rows
    assert fallback.eval_on_selector_all(
        ".head-scroll img", "els=>els.some(el=>el.src.includes('/api/icons/'))"
    )
    assert not errors, errors
    print("fallback complete", rows["loaded"], flush=True)
    fallback.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tunnel", required=True, type=int)
    args = parser.parse_args()
    assert args.tunnel > 1024
    with tunnel(args.tunnel) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)
        try:
            test(browser, base)
        finally:
            browser.close()
