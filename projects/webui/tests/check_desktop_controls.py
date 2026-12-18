"""Ensure the very same templates still expose local actions on the Windows host."""

import http.client
import json
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

SERVER = """
import sys
from pathlib import Path
from test_webui import ServerTest
from tarkov_optimizer_webui.server import main
p=Path(sys.argv[1])
ServerTest.publish_solver_data(p)
raise SystemExit(main(["--db",str(p),"--port","0"]))
"""


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        process = subprocess.Popen(
            [ROOT / ".venv/Scripts/python.exe", "-B", "-c", SERVER, Path(directory) / "checks.db"],
            cwd=ROOT / "tests",
            stdout=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert process.stdout is not None
        url = process.stdout.readline().strip()
        address = urlsplit(url)
        assert address.hostname == "127.0.0.1" and address.port
        conn = http.client.HTTPConnection(address.hostname, address.port, timeout=8)
        conn.request("GET", "/api/bootstrap")
        token = json.loads(conn.getresponse().read())["csrfToken"]
        conn.close()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    headless=True, executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe"
                )
                try:
                    page = browser.new_page(viewport={"width": 2560, "height": 1440})
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_selector("#quick-search")
                    assert not page.evaluate("TarkovApp.publicServer")
                    assert page.locator("#sidebar-nav a:visible").count() == 7
                    assert page.locator(".sidebar-foot").is_visible()
                    assert page.locator("#topbar-db-pill").is_visible()
                    assert page.locator("#btn-shutdown-server").is_enabled()
                    assert page.locator("#btn-shutdown-server").is_visible()
                    page.evaluate("location.hash='#/data'")
                    page.wait_for_selector('form[data-command="profile/set"]')
                    page.evaluate("location.hash='#/results'")
                    page.wait_for_selector("#form-result-list")
                    page.evaluate("location.hash='#/items?itemId=box'")
                    page.wait_for_selector("#toggle-item")
                    assert page.locator("#toggle-item").is_enabled()
                    for tab in ("preset", "sensitivity", "optimize"):
                        page.evaluate("tab => location.hash='#/loadouts?tab='+tab+'&rootItemId=box'", tab)
                        page.wait_for_selector(f'form[data-command="loadout/{tab}"]')
                        assert page.locator("[data-field=allow_iron_sights]").is_checked()
                        if tab == "sensitivity":
                            assert page.locator("#field-build_mode:visible:enabled").count() == 1
                            assert page.locator("#field-axis:visible:enabled").count() == 1
                            assert page.locator("#field-axis").input_value() == "budget"
                            assert page.locator("#field-build_mode option[value=incremental]").count() == 1
                            assert page.locator("#field-axis option[value=both]").count() == 1
                    page.wait_for_selector("[data-loadout-tab=blocked]")
                    assert page.locator("[data-loadout-tab=blocked]").is_enabled()
                    assert page.locator("[data-field=profile_id]").is_enabled()
                    page.evaluate("document.querySelector('#form-loadout-active').requestSubmit()")
                    page.wait_for_selector(
                        "#loadouts-result-slot[data-job-status=succeeded] [data-output=save]:enabled", timeout=30000
                    )
                    page.evaluate("document.querySelector('.build-details').open=true")
                    page.wait_for_selector("[data-detail-export]:enabled")
                    assert not errors, errors
                    print("Local profile, item, saved results, preferences, save, export and shutdown controls OK")
                finally:
                    browser.close()
        finally:
            conn.request(
                "POST",
                "/api/shutdown",
                b"{}",
                {"Origin": url.rstrip("/"), "X-CSRF-Token": token, "Content-Type": "application/json"},
            )
            assert conn.getresponse().status == 202
            conn.close()
            assert process.wait(timeout=15) == 0


if __name__ == "__main__":
    main()
