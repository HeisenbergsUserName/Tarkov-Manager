"""Headless submission checks on an isolated synthetic catalog and real CLI workers."""

import os
import subprocess
import tempfile
from pathlib import Path

from loadout_browser import CHROME, PROJECT, PYTHON
from playwright.sync_api import sync_playwright

server = """
import sys
sys.path.insert(0,'../core/tests')
from test_loadout_production_benchmark import (_m3_command_payload, CatalogRevisionPublisher,
    EconomyGenerationPublisher, stage_catalog, DatabaseManager)
from tarkov_optimizer_webui.server import main
from pathlib import Path
d=DatabaseManager(Path(sys.argv[1])); d.initialize()
p=_m3_command_payload()
for x in p['items']:
    if x['itemId']=='part-00-01': x['scaledAttributes']['ergonomics']=21000
CatalogRevisionPublisher(d).publish(stage_catalog(p))
q=[]
for i,r in enumerate(p['items']):
    missing=r['itemId']=='part-00-01'
    q.append(dict(itemId=r['itemId'],source='flea',unitPriceRUB=None if missing else 10000+i,
        **({'missingReason':'upstream_price_missing'} if missing else {})))
EconomyGenerationPublisher(d).publish(dict(generationId='ab',catalogRevisionId=p['revisionId'],
    mode='pve',sourceFetchedAt='2026-12-14T00:00:00Z',quotes=q))
sys.exit(main(['--db',sys.argv[1],'--port','0']))
"""


def main() -> None:
    with tempfile.TemporaryDirectory(dir=PROJECT / ".test-runs") as t, sync_playwright() as pw:
        proc = subprocess.Popen(
            [PYTHON, "-B", "-c", server, Path(t) / "test.db"],
            cwd=PROJECT,
            stdout=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"},
        )
        try:
            url = proc.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:"), url
            b = pw.chromium.launch(executable_path=CHROME, headless=True)
            page = b.new_page(viewport={"width": 2560, "height": 1440})
            page.set_default_timeout(8500)
            page.on("pageerror", lambda e: print("pageerror", str(e)))
            for tab in ["optimize", "preset"]:
                for policy, budget in [
                    ("off", ""),
                    ("off", "100000"),
                    ("unlimited", ""),
                    ("unlimited", "0"),
                    ("unlimited", "100000"),
                    ("on", "100000"),
                    ("on", ""),
                ]:
                    allow = policy == "on" or (policy == "unlimited" and budget in ("", "0"))
                    page.goto("about:blank")
                    page.goto(url + "#/loadouts?tab=" + tab + "&rootItemId=benchmark-root", wait_until="networkidle")
                    form = page.locator("#form-loadout-active")
                    assert form.get_attribute("data-command") == "loadout/" + tab
                    print(tab, policy, budget, flush=True)
                    controls = form.locator("[name=unpriced_policy]")
                    assert controls.count() == 3 and controls.first.is_checked()
                    assert controls.first.get_attribute("value") == "off"
                    controls.first.evaluate("el=>el.closest('details').open=true")
                    assert controls.first.evaluate(
                        "el=>el.closest('.policy-choices').scrollWidth<=el.closest('.policy-choices').clientWidth"
                    )
                    form.locator(f"[name=unpriced_policy][value={policy}]").evaluate(
                        'el=>{el.checked=true;el.dispatchEvent(new Event("change",{bubbles:true}))}'
                    )
                    form.locator("[data-field=budget_max_rub]").evaluate("(e,v)=>{e.value=v}", budget)
                    assert form.evaluate("f=>TarkovApp.schema.collect(f).unpriced_policy") == policy
                    with page.expect_response(
                        lambda r: (
                            "/api/jobs/" in r.url
                            and r.request.method == "GET"
                            and r.json().get("status") in ("succeeded", "failed")
                        ),
                        timeout=12000,
                    ) as done:
                        form.evaluate("f=>f.requestSubmit()")
                    job = done.value.json()
                    assert job["status"] == "succeeded", job["error"]
                    res = job["result"]
                    d = res["domain"]
                    tree = d.get("tree") or {}
                    print(res["status"], tree.get("actualCostRUB"), tree.get("knownActualCostRUB"), flush=True)
                    assert res["request"]["operation"]["constraints"]["allowUnpriced"] == allow
                    page.wait_for_function(
                        "document.querySelector('#loadouts-result-slot').dataset.jobStatus==='succeeded'"
                    )
                    page.locator("#loadouts-result-slot .variant-loading").wait_for(state="detached")
                    slot = page.locator("#loadouts-result-slot")
                    assert slot.locator(".assembly .part-node").count() >= 5, slot.inner_text()[:300]
                    assert any(i["itemId"] == "part-00-01" for i in tree["items"]) == allow
                    if allow:
                        assert ("unpriced_total_may_exceed_budget" in res["warnings"]) == bool(int(budget or "0"))
                        assert (
                            d["storage"] is None and tree["actualCostRUB"] is None and tree["unpricedBatchCount"] == 1
                        )
                        assert "缺价" in slot.locator(".assembly").first.inner_text()
                        assert ("实际总价可能超出预算" in slot.inner_text()) == bool(int(budget or "0"))
                        assert slot.get_by_text("保存结果", exact=True).first.is_disabled()
                    else:
                        assert res["status"] == "OPTIMAL" and tree["actualCostRUB"] is not None
                        assert not any(
                            s["code"].startswith(("price_gap", "procurement_price_incomplete"))
                            for s in res["diagnostics"]
                        )
            b.close()
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait()


if __name__ == "__main__":
    main()
