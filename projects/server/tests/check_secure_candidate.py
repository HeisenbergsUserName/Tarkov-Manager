"""Test the TLS listener over pinned SSH before enabling public redirects."""

import sys
from pathlib import Path

import check_browser
import check_market
import measure_web
from deployment_env import public_host
from playwright.sync_api import sync_playwright

PORT = 19443
SIZE = {"width": 2560, "height": 1440}


def run():
    folder = Path(".test-runs/https-candidate")
    folder.mkdir(parents=True, exist_ok=True)
    cases = sys.argv[1:] or ["browser", "market", "progress"]
    with check_browser.tunnel(PORT, https=True) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=check_browser.CHROME,
            headless=True,
            args=["--no-proxy-server", f"--host-resolver-rules=MAP {public_host()}:443 127.0.0.1:{PORT}"],
        )
        try:
            for case in cases:
                page = browser.new_page(viewport=SIZE, locale="zh-CN")
                if case == "browser":
                    check_browser.check(page, base, True)
                elif case == "market":
                    check_market.check(page, base, folder)
                elif case == "progress":
                    page.add_init_script(measure_web.BOOT)
                    page.goto(base + "/#/loadouts?tab=optimize&rootItemId=5447a9cd4bdc2dbd208b4567")
                    data = measure_web.progress(page)
                    print({k: v for k, v in data.items() if k != "samples"}, flush=True)
                    assert data["status"] == "succeeded" and data["events"] > 0
                    assert data["icons"]["visible"] == data["icons"]["loaded"] > 0
                else:
                    raise ValueError(case)
                page.close()
        finally:
            browser.close()


if __name__ == "__main__":
    run()
