"""Real 5+3 FIFO candidate. Browser-only rejection simulation on the public page."""

import argparse
import http.client
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from check_browser import CHROME, tunnel
from playwright.sync_api import sync_playwright

MESSAGE = "当前服务器负载已满，请稍后再试"
ENDPOINT = "/api/run/loadout/optimize"
ROOT = "5447a9cd4bdc2dbd208b4567"


def submit(base, i):
    url = urlsplit(base)
    assert url.hostname == "127.0.0.1" and url.port > 1024
    conn = http.client.HTTPConnection(url.hostname, url.port, timeout=120)
    headers = {"Origin": base, "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest"}
    body = {
        "args": {"mode": "pve", "root_item_id": ROOT, "allow_sights": True, "unpriced_policy": "off"},
        "progressId": f"{i:032x}",
    }
    start = time.monotonic()
    try:
        if i > 5:
            body["args"] = {"query": "water", "limit": 1}
        conn.request("POST", ENDPOINT if i <= 5 else "/api/run/data/search", json.dumps(body), headers)
        response = conn.getresponse()
        assert response.status == 200, response.status
        lines = [json.loads(line) for line in response.read().splitlines()]
        if i > 5:
            assert lines[0]["queue"]["state"] == "waiting"
            assert lines[-2]["queue"]["state"] == "running" and "result" in lines[-1]
            return "search promoted"
        stages = [line["progress"]["sequence"] for line in lines if "progress" in line]
        assert stages and stages == list(range(1, len(stages) + 1))
        result = lines[-1]["result"]
        assert result["domain"]["solution"]
        return round(time.monotonic() - start, 2), result["status"], len(stages)
    finally:
        conn.close()


def check(browser, base, real):
    page = browser.new_page(viewport={"width": 2560, "height": 1440}, locale="zh-CN")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/#/loadouts?tab=optimize&rootItemId=" + ROOT, wait_until="domcontentloaded")
    form = page.locator("#form-loadout-active")
    form.locator('[type="submit"]').wait_for(timeout=60000)
    assert form.locator("[data-field=time_limit_seconds]").input_value() == "40"
    slot = page.locator("#loadouts-result-slot")
    dialog = page.get_by_role("alertdialog", name=MESSAGE, exact=True)
    folder = Path(".test-runs/queue")
    folder.mkdir(exist_ok=True, parents=True)
    pattern = "**" + ENDPOINT

    def overload(route):
        route.fulfill(status=503, json={"error": {"code": "capacity_full", "message": MESSAGE}})

    def attempt(close, screenshot=False):
        start = time.monotonic()
        with page.expect_response(lambda response: response.url.endswith(ENDPOINT), timeout=7000) as received:
            form.evaluate("f=>f.requestSubmit()")
        response = received.value
        assert response.status == 503 and response.json()["error"]["code"] == "capacity_full"
        dialog.wait_for(timeout=3500)
        assert dialog.get_by_role("button").count() == 2
        assert dialog.locator("p").inner_text() == MESSAGE
        assert slot.locator(".danger,.solve-progress").count() == 0 and MESSAGE not in slot.inner_text()
        print("capacity_full", close, round(time.monotonic() - start, 3), flush=True)
        if screenshot:
            page.screenshot(
                path=folder / ("candidate.png" if real else "live-ui.png"),
                clip={"x": 930, "y": 500, "width": 700, "height": 440},
            )
        dialog.get_by_role("button", name=close, exact=True).evaluate("b=>b.click()")
        dialog.wait_for(state="detached", timeout=3000)
        assert form.locator('[type="submit"]').is_enabled()

    def wait_for_load(n):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            h = page.request.get(base + "/health").json()
            if h["active"] == h["capacity"] == 5 and h["waiting"] == n:
                return
            page.wait_for_timeout(100)
        raise AssertionError(h)

    if real:
        waiting = browser.new_page(viewport={"width": 2560, "height": 1440}, locale="zh-CN")
        waiting.on("pageerror", lambda e: errors.append(str(e)))
        waiting.goto(base + "/#/loadouts?tab=optimize&rootItemId=" + ROOT, wait_until="domcontentloaded")
        trigger = waiting.locator("#form-loadout-active")
        trigger.locator('[type="submit"]').wait_for()
        queue = waiting.get_by_role("dialog", name="等待计算")

    with ThreadPoolExecutor(max_workers=7) as jobs:
        tasks = []
        if real:
            tasks = [jobs.submit(submit, base, i) for i in range(1, 6)]
            wait_for_load(0)
            for label in ("取消", "关闭"):
                trigger.evaluate("f=>f.requestSubmit()")
                queue.wait_for(timeout=6000)
                assert queue.get_by_role("button").count() == 2
                with waiting.expect_response(lambda r: r.url.endswith("/api/queue/cancel"), timeout=5000):
                    queue.get_by_role("button", name=label, exact=True).evaluate("b=>b.click()")
                queue.wait_for(state="detached")
                wait_for_load(0)
                assert not waiting.locator("#loadouts-result-slot .danger").count()
                print("queue cancelled", label, flush=True)
            trigger.evaluate("f=>f.requestSubmit()")
            queue.wait_for(timeout=6000)
            first = float(queue.get_by_role("timer").inner_text())
            waiting.wait_for_timeout(450)
            second = float(queue.get_by_role("timer").inner_text())
            assert 0 < second < first
            assert re.fullmatch(
                r"当前服务器并发已满，计算预计将在\d+\.\d秒后开始", queue.locator("p").text_content()
            )
            waiting.screenshot(
                path=folder / "waiting.png", clip={"x": 930, "y": 500, "width": 700, "height": 440}
            )
            print("countdown", first, second, flush=True)
            tasks.extend(jobs.submit(submit, base, i) for i in (6, 7))
            wait_for_load(3)
        else:
            page.route(pattern, overload)
        attempt("确认", True)
        attempt("关闭")
        if real:
            queue.wait_for(state="detached", timeout=40000)
            waiting.locator(".solve-progress").wait_for(timeout=3000)
            print("started automatically", waiting.locator(".solve-time").inner_text(), flush=True)
            waiting.locator("#loadouts-result-slot .assembly").wait_for(timeout=50000)
            waiting.locator(".variant-loading").wait_for(state="detached")
        print("five streams", [task.result() for task in tasks], flush=True)
    if real:
        status = page.request.get(base + "/health").json()
        assert status["active"] == status["waiting"] == 0
        form.evaluate("f=>f.requestSubmit()")
        slot.locator(".assembly").wait_for(timeout=60000)
        page.locator(".variant-loading").wait_for(state="detached", timeout=30000)
        old = slot.get_attribute("data-job-id")
        page.route(pattern, overload)
        attempt("确认")
        assert slot.get_attribute("data-job-id") == old and slot.locator(".assembly").count()
    page.unroute(pattern)
    page.route(
        pattern,
        lambda route: route.fulfill(status=503, json={"error": {"code": "refresh", "message": "刷新测试"}}),
    )
    form.evaluate("f=>f.requestSubmit()")
    slot.locator(".danger").wait_for(timeout=5000)
    assert not dialog.count() and "刷新测试" in slot.inner_text()
    assert not errors, errors
    print("other errors remain distinct, no page errors", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tunnel", required=True, type=int)
    port = parser.parse_args().tunnel
    assert port == 0 or port > 1024
    with tunnel(port) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)
        try:
            check(browser, base, bool(port))
        finally:
            browser.close()
