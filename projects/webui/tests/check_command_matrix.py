"""Submit every public UI command against an isolated database using the HTTP API."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

WEB = Path(__file__).resolve().parents[1]
INPUTS = WEB / ".test-runs/market-fixture"
PM = "5448bd6b4bdc2dfc2f8b4569"
GRIP = "648afce7ec6bb25b2608defb"
TACTIC = "637b6d610aef6cfc5e02dd14"
MAG = "5448c12b4bdc2d02308b456f"
SIGHT = "63c6adcfb4ba094317063742"
DRUM = "55d485be4bdc2d962f8b456f"
UNPRICED_OPTIC = "6a675e25dfb2de5e320d454e"


class Harness:
    def __init__(self, url: str, directory: Path) -> None:
        self.url = url.rstrip("/")
        self.directory = directory
        self.bootstrap = self.request("/api/bootstrap")
        self.receipts: dict[str, dict[str, Any]] = {}

    def request(self, part: str, payload: dict[str, object] | None = None) -> dict[str, Any]:
        headers = {}
        body = None
        if payload is not None:
            headers = {
                "Origin": self.url,
                "X-CSRF-Token": self.bootstrap["csrfToken"],
                "Content-Type": "application/json",
            }
            body = json.dumps(payload).encode()
        with urlopen(Request(self.url + part, data=body, headers=headers), timeout=25) as response:
            return dict(json.load(response))

    def command(self, key: str, **args: object) -> dict[str, Any]:
        created = self.request("/api/jobs", {"command": key, "args": args})
        self.last_job_id = created["id"]
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            job = self.request("/api/jobs/" + created["id"])
            if job["status"] in {"succeeded", "failed", "cancelled"}:
                self.receipts[key] = {"status": job["status"], "exitCode": job["exitCode"], "error": job["error"]}
                print(key, self.receipts[key], flush=True)
                assert job["status"] == "succeeded", (key, job["error"])
                return dict(job["result"])
            time.sleep(0.06)
        raise AssertionError(f"Timed out: {key}")


def exercise(h: Harness) -> None:
    root = h.directory
    h.command("about")
    h.command("doctor")
    h.command("db/init")
    h.command("db/status")
    h.command("db/migrate")
    backup = root / "test-backup.sqlite3"
    h.command("db/backup", output=str(backup))
    assert h.command("db/restore", backup=str(backup))["wouldWrite"] is False
    h.command("db/restore", backup=str(backup), apply=True)
    imported = root / "synthetic-import"
    (imported / "items").mkdir(parents=True)
    (imported / "items" / "synthetic-item.json").write_text(
        json.dumps({"id": "synthetic-item", "name": "Import sample", "width": 1, "height": 1, "basePrice": 20}),
        encoding="utf-8",
    )
    assert h.command("data/import-legacy", source=str(imported))["status"] == "dry_run"
    h.command("data/refresh/catalog", input_file=str(INPUTS / "tarkov-dev-live-catalog.json"))
    for mode in ("pve", "pvp", "pvps"):
        h.command("data/refresh/economy", mode=mode, input_file=str(INPUTS / f"tarkov-dev-live-economy-{mode}.json"))
    assert h.command("data/reload")["activeItemCount"] == 5498
    assert any(item["itemId"] == PM for item in h.command("data/search", query=PM, limit=5)["results"])
    h.command("data/disable", item_id=PM)
    h.command("data/enable", item_id=PM)
    h.command("profile/list")
    h.command("profile/set", profile_id="acceptance-only", name="API fixture", mode="pve", level=40, flea_access=False)
    h.command("profile/show", profile_id="acceptance-only", mode="pve")
    assert h.command("price/route", item_id=PM, mode="pve", quantity=1)["best"]["costRUB"] == 23206
    h.command("price/sell", item_id=PM, mode="pve", quantity=1)

    h.command(
        "loadout/head", helmet_id="5645bc214bdc2d363b8b4571", selected_item_ids=["5b46238386f7741a693bcf9c"], mode="pve"
    )
    optimized = h.command(
        "loadout/optimize",
        root_item_id=PM,
        mode="pve",
        budget_max_rub=79_000,
        required_item_ids=[MAG, SIGHT],
        allow_sights=True,
        excluded_item_ids=[DRUM, UNPRICED_OPTIC],
    )
    result_id = h.request(f"/api/jobs/{h.last_job_id}/output", {"action": "save"})["persistence"]["resultId"]
    assert result_id
    h.command("loadout/preset", root_item_id=PM, preset_id="58414967245977598f1ad391", mode="pve", budget_max_rub=9000)
    repriced = h.command("loadout/reprice", source_result_id=result_id, mode="pve")
    assert repriced["domain"]["tree"]["actualCostRUB"] == optimized["domain"]["tree"]["actualCostRUB"]
    target = next(row["path"] for row in optimized["domain"]["tree"]["items"] if row["itemId"] == TACTIC)
    h.command(
        "loadout/substitute", source_result_id=result_id, target_path=target, candidate_item_ids=[GRIP], mode="pve"
    )
    h.command(
        "loadout/sensitivity",
        root_item_id=PM,
        mode="pve",
        build_mode="full",
        axis="budget",
        budget_max_rub=80_000,
        budget_boundary_count=1,
        required_item=[MAG, SIGHT],
        allow_sights=True,
        time_limit_seconds=20,
    )
    radar = h.command("market/radar", mode="pve", query="Makarov")
    assert radar["request"]["basis"] == "last_low"
    h.command("market/price-gap", mode="pve", query="Makarov", quantity=1)
    h.command("result/list", module="loadout", limit=10)
    assert h.command("result/show", result_id=result_id)["summary"]["resultId"] == result_id
    exported = root / "export.json"
    h.command("result/export", result_id=result_id, output=str(exported), export_format="json")
    assert exported.is_file()

    assert h.receipts.keys() == h.bootstrap["commands"].keys(), h.bootstrap["commands"].keys() - h.receipts.keys()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="command-matrix-", dir=WEB / ".test-runs") as temporary:
        root = Path(temporary)
        database = root / "matrix.sqlite3"
        worker = subprocess.Popen(
            [sys.executable, "-B", "-m", "tarkov_optimizer_webui", "--port", "0", "--db", str(database)],
            cwd=WEB,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        assert worker.stdout is not None
        harness = Harness(worker.stdout.readline().strip(), root)
        try:
            exercise(harness)
            if "--browser" in sys.argv:
                for test in ("browser-smoke.cjs", "sidebar-browser.cjs"):
                    subprocess.run(
                        ["node", str(WEB / "tests" / test)],
                        cwd=WEB,
                        env={**os.environ, "WEBUI_URL": harness.url + "/", "TEST_FOLDER": str(root)},
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        check=True,
                    )
        finally:
            (WEB / ".test-runs/command-matrix.json").write_text(
                json.dumps(harness.receipts, indent=2), encoding="utf-8"
            )
            harness.request("/api/shutdown", {})
            worker.wait(timeout=10)


if __name__ == "__main__":
    main()
