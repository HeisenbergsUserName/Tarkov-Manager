"""Exercise the real Windows launcher in the background with a browser-open recorder."""

import http.client
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[3]


def check() -> None:
    with tempfile.TemporaryDirectory() as folder:
        probe = Path(folder)
        marker = probe / "browser.txt"
        # Use a private port and database. Keep the real CLI entry point and service loop.
        (probe / "sitecustomize.py").write_text(
            """
import sys, webbrowser
from pathlib import Path
if Path(sys.argv[0]).stem == 'tarkov-webui':
    folder = Path(__file__).parent
    def record(url):
        temp = folder / 'browser.tmp'
        temp.write_text(url, encoding='utf8')
        temp.replace(folder / 'browser.txt')
        return True
    webbrowser.open = record
    if '--open-browser' in sys.argv:
        sys.argv.extend(['--port','0','--db',str(folder / 'test.db')])
    else:
        (folder / 'armed').touch()
""",
            encoding="utf8",
        )
        env = {**os.environ, "PYTHONPATH": folder, "PYTHONDONTWRITEBYTECODE": "1"}
        subprocess.run(
            ["uv", "run", "--frozen", "tarkov-webui", "--help"],
            env=env,
            cwd=ROOT / "projects/webui",
            check=True,
            timeout=40,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,
        )
        if not (probe / "armed").exists():
            raise RuntimeError("Browser recorder unavailable")

        def headless(*args: str) -> dict[str, object]:
            command = ["tarkov.cmd", "--format", "json", "--db", str(probe / "test.db"), *args]
            output = subprocess.check_output(
                [os.environ["COMSPEC"], "/d", "/c", *command],
                env=env,
                cwd=ROOT,
                timeout=35,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            return dict(json.loads(output))

        headless("db", "init")
        headless(
            "profile", "set", "sample", "--mode", "pve", "--name", "Sample User", "--level", "12", "--no-flea-access"
        )
        assert not marker.exists()
        process = subprocess.Popen(
            [os.environ["COMSPEC"], "/d", "/c", "启动WebUI.cmd"],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        deadline = time.monotonic() + 35
        while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        url = urlsplit(marker.read_text("utf8"))
        assert url.hostname == "127.0.0.1" and url.port and url.query == "launcher=1"
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
        conn.request("GET", "/api/bootstrap")
        token = json.loads(conn.getresponse().read())["csrfToken"]
        headers = {"Content-Type": "application/json", "Origin": f"http://{url.netloc}", "X-CSRF-Token": token}
        try:
            conn.request("GET", "/?launcher=1")
            page = conn.getresponse()
            assert page.status == 200 and b"btn-shutdown-server" in page.read()
            conn.request("GET", "/api/choices")
            profiles = json.loads(conn.getresponse().read())["profiles"]
            assert profiles[0]["name"] == "Sample User" and profiles[0]["level"] == 12
            args = {"profile_id": "sample", "name": "Updated", "mode": "pve", "level": 13, "flea_access": False}
            conn.request("POST", "/api/jobs", json.dumps({"command": "profile/set", "args": args}), headers)
            job_id = json.loads(conn.getresponse().read())["id"]
            deadline = time.monotonic() + 20
            while True:
                conn.request("GET", f"/api/jobs/{job_id}")
                job = json.loads(conn.getresponse().read())
                if job["status"] not in {"queued", "running"}:
                    assert job["status"] == "succeeded", job
                    break
                assert time.monotonic() < deadline
                time.sleep(0.1)
        finally:
            conn.close()
            conn.request("POST", "/api/shutdown", b"{}", headers)
            assert conn.getresponse().status == 202
            conn.close()
        assert process.wait(timeout=15) == 0
        saved = headless("profile", "show", "sample", "--mode", "pve")
        assert saved["playerLevel"] == 13 and saved["displayName"] == "Updated"
        print("CLI -> WebUI -> shutdown -> CLI persistence and launcher exit passed.")


if __name__ == "__main__":
    check()
