"""Headless Windows desktop verification. No OS input. Uses a loopback tunnel for a staged server."""

import argparse
import os
import socket
import subprocess
import time
from contextlib import contextmanager

from deployment_env import public_host, ssh_target
from playwright.sync_api import sync_playwright

CHROME = os.environ.get("CHROME_PATH", "C:/Program Files/Google/Chrome/Application/chrome.exe")


@contextmanager
def tunnel(port, *, https=False):
    if not port:
        yield "https://" + public_host()
        return
    user, key, known_hosts = ssh_target()
    address = f"127.0.0.1:{port}"
    opts = [
        "BatchMode=yes",
        "ConnectTimeout=15",
        "ExitOnForwardFailure=yes",
        "IdentitiesOnly=yes",
        "UpdateHostKeys=no",
        "StrictHostKeyChecking=yes",
        "GlobalKnownHostsFile=none",
        f'UserKnownHostsFile="{known_hosts.as_posix()}"',
    ]
    args = [
        "ssh.exe",
        "-F",
        "none",
        "-N",
        "-T",
        "-n",
        "-i",
        str(key),
        *(arg for opt in opts for arg in ("-o", opt)),
        "-L",
        address + ":" + ("127.0.0.1:443" if https else address),
        f"{user}@{public_host()}",
    ]
    proc = subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError("SSH tunnel unavailable")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                time.sleep(0.2)
        yield "https://" + public_host() if https else "http://" + address
    finally:
        proc.terminate()
        proc.wait(8)


def check_iron_default(page):
    form = page.locator("#form-loadout-active")
    assert form.evaluate("""f => {
        const iron = f.querySelector('[data-field=allow_iron_sights]');
        if (!iron.checked || !iron.defaultChecked || iron.disabled) return false;
        const excluded = {
            'loadout/optimize':'excluded_category_ids',
            'loadout/preset':'exclude_category',
            'loadout/sensitivity':'excluded_category',
        }[f.dataset.command];
        const blocked = () => (TarkovApp.schema.collect(f)[excluded] || []).includes('55818ac54bdc2d5b648b456e');
        if (blocked()) return false;
        iron.checked = false;
        const manual = blocked();
        iron.checked = true;
        return manual && !blocked();
    }""")


def check_advanced_filters(page):
    report = page.locator("#form-loadout-active").evaluate("""form => {
        const u=TarkovApp.ui, root=form.querySelector('[data-field=root_item_id]').value;
        const roots=u.items.filter(x=>x.buildRoot);
        const reserved=new Set(roots.flatMap(r=>['sights','magazine'].flatMap(k=>u.build.candidates(r.id,k))));
        if(!reserved.size || u.items.some(x=>!!x.buildPolicyPart!==reserved.has(x))) throw Error('policy union');
        const policies=new Set([...form.querySelectorAll('[data-policy-category]')].map(x=>x.dataset.policyCategory));
        const ids=rows=>rows.map(x=>x.id).join();
        const parts=u.build.parts(root).filter(x=>!reserved.has(x));
        const cats=u.categories.filter(x=>x.buildEligible && !policies.has(x.id));
        const match=u.match;
        const counts={};
        try {
            for(const box of form.querySelectorAll('[data-picker]')){
                const k=box.dataset.picker;
                if(!/^(require|exclude)d?_(category|item)(_ids)?$/.test(k)) continue;
                let actual;
                u.match=rows=>{actual=rows; return [];};
                const search=box.querySelector('[type=search]');
                search.dispatchEvent(new Event('input'));
                const expected=k.includes('category') ? cats : parts;
                if(ids(actual)!==ids(expected)) throw Error(k);
                counts[k]=actual.length;
                box.resetSelection();
            }
        } finally {u.match=match;}
        if(Object.keys(counts).length!==4) throw Error('missing filters');
        return [roots.length,reserved.size,counts];
    }""")
    print("advanced filters", report, flush=True)


def check(page, base, full):
    def wait(expression, timeout=30000):
        until = time.monotonic() + timeout / 1000
        while time.monotonic() < until:
            if page.evaluate(expression):
                return
            page.wait_for_timeout(160)
        raise AssertionError((expression, bad[:6]))

    bad = []
    page.on("pageerror", lambda error: bad.append(str(error)[:240]))
    page.on(
        "response",
        lambda response: (
            bad.append([response.status, response.url.split("?")[0]]) if response.status >= 400 else None
        ),
    )
    page.goto(base + "/", wait_until="domcontentloaded", timeout=60000)
    if base.startswith("https://"):
        assert page.evaluate("isSecureContext && location.protocol === 'https:'")
    wait(
        "window.TarkovApp?.ui?.items?.length>1000 && !!document.getElementById('quick-search')", timeout=60000
    )
    print(
        "home",
        page.evaluate(
            "() => [TarkovApp.ui.items.length,TarkovApp.ui.defaultPresets.length,TarkovApp.ui.headAudio.status]"
        ),
        flush=True,
    )
    assert page.evaluate("TarkovApp.publicServer")

    def private(selector):
        rows = page.locator(selector).evaluate_all("""els=>els.map(e=>[e.getClientRects().length,e.hidden,e.inert,
                            e.hasAttribute('disabled')||e.getAttribute('aria-disabled')==='true'])""")
        assert rows and all(row == [0, True, True, True] for row in rows), (selector, rows[:4])

    def visit(route, selector):
        page.evaluate("r=>location.hash='#/'+r", route)
        page.wait_for_selector(selector, timeout=30000, state="attached")

    private(".sidebar-foot")
    private("#topbar-db-pill")
    assert page.locator("#global-mode-switch button:visible:enabled").count() == 3
    private("#btn-shutdown-server")
    private("#sidebar-nav a[data-route=data], #sidebar-nav a[data-route=results]")
    private(".content [data-local-only]")
    assert page.locator("#sidebar-nav a:visible").count() == 5
    for route in ("data", "results"):
        page.evaluate("r=>location.hash='#/'+r", route)
        wait("() => TarkovApp.store.state.route === 'home'")
        assert not page.locator(".data-form,#form-result-list").count()
    sample = "590a3efd86f77437d351a25b"
    visit("items?itemId=" + sample, "#toggle-item")
    private("#toggle-item")
    private("[data-field=profile_id]")
    page.evaluate("document.querySelector('#item-detail form').requestSubmit()")
    wait(
        "Object.values(TarkovApp.store.state.jobsByKey).some(j=>j.command==='price/route' && j.status==='succeeded')",
        timeout=35000,
    )
    visit("head", "#app-content .head-workbench")
    assert page.evaluate("TarkovApp.ui.headProtection.status==='ok' && TarkovApp.ui.headAudio.status==='ok'")
    print("head and items OK", flush=True)
    visit("market", "#market-output")
    private("[data-field=profile_id]")
    private("[data-field=export_json],[data-field=export_markdown]")
    wait(
        "['failed','succeeded'].includes(document.querySelector('#market-output')?.dataset.jobStatus)",
        timeout=130000,
    )
    assert page.locator("#market-output").get_attribute("data-job-status") == "succeeded", page.locator(
        "#market-output"
    ).inner_text()[:250]
    assert page.locator(".mk-table tbody tr").count()
    print("market OK", flush=True)
    visit("loadouts?tab=blocked", "#form-loadout-active[data-command='loadout/optimize']")
    private("[data-loadout-tab=blocked]")
    assert page.locator("[data-loadout-tab]:visible").count() == 3
    check_iron_default(page)
    check_advanced_filters(page)
    root = page.evaluate(
        "TarkovApp.ui.defaultPresets.find(p=>p.rootId==='5447a9cd4bdc2dbd208b4567')?.rootId || TarkovApp.ui.defaultPresets[0].rootId"
    )
    # The smallest catalog fixture has no quote for its only option, so no save controls are built.
    # Use an entirely priced fixture to check real disabled controls.
    small = "5580223e4bdc2d1c128b457f"
    visit("loadouts?tab=preset&rootItemId=" + root, "#form-loadout-active[data-command='loadout/preset']")
    private("[data-field=profile_id]")
    check_iron_default(page)
    check_advanced_filters(page)
    if full:
        wait("document.querySelector('#form-loadout-active').slotRows.length>0")
        page.evaluate("document.querySelector('#form-loadout-active').requestSubmit()")
        wait(
            "['succeeded','failed'].includes(document.querySelector('#loadouts-result-slot')?.dataset.jobStatus)",
            timeout=125000,
        )
        assert page.locator("#loadouts-result-slot").get_attribute("data-job-status") == "succeeded"
        wait("!document.querySelector('.variant-loading')", timeout=60000)
        private("[data-output=save]")
        print("preset OK", flush=True)
    visit(
        "loadouts?tab=sensitivity&rootItemId=" + small,
        "#form-loadout-active[data-command='loadout/sensitivity']",
    )
    private("[data-field=profile_id]")
    check_iron_default(page)
    check_advanced_filters(page)
    for name, expected in (("build_mode", "full"), ("axis", "weight")):
        field = page.locator(f"[data-field={name}]")
        assert not field.is_visible() and field.is_disabled() and field.input_value() == expected
        assert field.locator("option").count() == 1
    assert not page.locator("#sens-budget").is_visible()
    assert not page.locator("[data-field=budget_boundary_count]").count()
    assert page.evaluate("""() => {
        const args=TarkovApp.schema.collect(document.querySelector('#form-loadout-active'));
        return ['axis','build_mode','preset_id','budget_max_rub','budget_boundary_count'].every(k=>!(k in args));
    }""")
    if full:
        page.evaluate("document.querySelector('#form-loadout-active').requestSubmit()")
        wait(
            "['succeeded','failed'].includes(document.querySelector('#loadouts-result-slot')?.dataset.jobStatus)",
            timeout=125000,
        )
        assert page.locator("#loadouts-result-slot").get_attribute("data-job-status") == "succeeded"
        assert page.locator("#loadouts-result-slot table tbody tr").count() >= 201
        private("[data-point]")
        private("[data-detail-export]")
        print("weight scan OK", flush=True)
    visit("loadouts?tab=optimize&rootItemId=" + root, "#form-loadout-active[data-command='loadout/optimize']")
    private("[data-field=profile_id]")
    if full:
        page.evaluate("document.querySelector('#form-loadout-active').requestSubmit()")
        wait(
            "['succeeded','failed'].includes(document.querySelector('#loadouts-result-slot')?.dataset.jobStatus)",
            timeout=130000,
        )
        slot = page.locator("#loadouts-result-slot")
        assert slot.get_attribute("data-job-status") == "succeeded", slot.inner_text()[:200]
        wait("!document.querySelector('.variant-loading')", timeout=60000)
        private("[data-output=save]")
        private("[data-detail-export]")
        page.evaluate("document.querySelector('.build-details').open=true")
        wait("document.querySelector('.build-details pre').textContent.length>60")
        private("[data-detail-export]")
        print("solve, comparison and details OK", flush=True)
    assert page.evaluate("localStorage.length===0 && sessionStorage.length===0 && !document.cookie")
    print("browser errors", bad[:5], flush=True)
    assert not bad


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tunnel", type=int, required=True, help="SSH loopback port. 0 for the public host.")
    parser.add_argument("--full", action="store_true")
    options = parser.parse_args()
    with tunnel(options.tunnel) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)
        page = browser.new_page(viewport={"width": 2560, "height": 1440})
        try:
            check(page, base, options.full)
        except Exception:
            print("route", page.url, "body", page.locator("body").inner_text()[:320], flush=True)
            raise
        finally:
            browser.close()
