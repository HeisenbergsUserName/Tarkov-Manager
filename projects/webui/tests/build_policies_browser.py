"""Headless round trip against two fresh service processes sharing one temporary database."""

import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from loadout_browser import CHROME, PROJECT, PYTHON, choose_part
from playwright.sync_api import Page, sync_playwright

SERVER = """
import sys
from pathlib import Path
from tests.test_webui import ServerTest
from tarkov_optimizer_webui.server import main
db = Path(sys.argv[1])
if not db.exists():
    ServerTest.publish_solver_data(db, optics=True)
sys.exit(main(["--db", str(db), "--port", "0"]))
"""


@contextmanager
def service(db: Path, server: str = SERVER) -> Iterator[str]:
    with subprocess.Popen(
        [PYTHON, "-B", "-c", server, db],
        cwd=PROJECT,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdout
            url = process.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:")
            yield url
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=8)


def open_form(page: Page, url: str, tab: str) -> None:
    page.goto(f"{url}#/loadouts?tab={tab}&rootItemId=box", wait_until="networkidle")
    page.locator(f'form[data-command="loadout/{tab}"]').wait_for()
    assert page.locator("[data-policy-category]").count() == 3


def selected(page: Page) -> list[str]:
    return page.locator("[data-policy-category] input:checked").evaluate_all("els => els.map(el => el.value)")


def run(page: Page, db: Path) -> None:
    auto = ["auto"] * 3
    saved = ["exclude", "exclude", "require"]
    with service(db) as url:
        open_form(page, url, "optimize")
        assert selected(page) == auto
        form = page.locator("#form-loadout-active")
        assert form.evaluate("f => TarkovApp.schema.collect(f).allow_sights") is True
        change = """(form, values) => {
            for (const [i, name] of ['silencer','sights','magazine'].entries()) {
                const el = form.querySelector('[name='+name+'][value='+values[i]+']');
                el.checked=true;
                el.dispatchEvent(new Event('change',{bubbles:true}));
            }
        }"""
        form.evaluate(change, saved)
        page.reload(wait_until="networkidle")
        assert selected(page) == auto
        form.evaluate(change, saved)
        assert form.locator("[data-field=allow_iron_sights]").is_checked()
        choose_part(page, "magazine", "token")
        submit(page)
        assert page.evaluate("TarkovApp.ui.buildPolicies.revision") == 1
        open_form(page, url, "preset")
        assert selected(page) == saved
        assert form.locator("[data-field=allow_iron_sights]").is_checked()
        assert form.locator("[data-part-policy=magazine] output").inner_text() == "不限制"
        assert form.locator("[data-part-policy=magazine] [data-open-parts]").is_visible()
        form.evaluate(change, auto)
        open_form(page, url, "sensitivity")
        assert selected(page) == saved
        page.reload(wait_until="networkidle")
        assert selected(page) == saved
        page.goto("about:blank")
    with service(db) as url:
        open_form(page, url, "optimize")
        assert selected(page) == saved
        page.evaluate("TarkovApp.store.setState({mode:'pvps'}, 'mode')")
        page.evaluate("TarkovApp.views.loadouts.modeChanged(document.getElementById('app-content'))")
        assert selected(page) == saved
        page.reload(wait_until="networkidle")
        form.evaluate(change, auto)
        form.locator("[data-field=allow_iron_sights]").evaluate("el=>el.checked=false")
        submit(page)
        page.reload(wait_until="networkidle")
        assert selected(page) == auto
        assert form.locator("[data-field=allow_iron_sights]").is_checked()
        assert page.evaluate("TarkovApp.ui.buildPolicies.revision") == 2


def submit(page: Page) -> None:
    with page.expect_response(lambda response: response.url.endswith("/equivalents")) as pending:
        page.locator("#form-loadout-active").evaluate("f => f.requestSubmit()")
        page.locator('[data-job-status="succeeded"]').wait_for()
    assert pending.value.ok
    pending.value.finished()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=PROJECT / ".test-runs") as temp, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROME, headless=True)
        try:
            page = browser.new_page(viewport={"width": 2560, "height": 1440})
            page.set_default_timeout(12000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            run(page, Path(temp) / "preferences.db")
            assert not errors, errors
            print("PASS defaults, unsolved edits, three forms, refresh, restart, mode switch, automatic reset")
        finally:
            browser.close()
