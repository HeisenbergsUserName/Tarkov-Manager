"""Package just the HTTP ingress, counters, local reporting tool and unit."""

import json
import tarfile
import tomllib
from pathlib import Path

out = Path("dist")
out.mkdir(exist_ok=True)
lock = tomllib.loads(Path("uv.lock").read_text("utf8"))
versions = {p["name"]: p["version"] for p in lock["package"] if "registry" in p["source"]}
(out / "versions.json").write_text(json.dumps(versions, sort_keys=True), encoding="utf8")


def readonly_member(info):
    info.mode = 0o644
    return info


with tarfile.open(out / "linux-traffic.tar.xz", "w:xz") as tar:
    for name in (
        "report.py",
        "ingress.py",
        "usage.py",
        "routes.json",
        "linux-traffic.service",
        "redirect.py",
        "linux-redirect.service",
        "linux-cert-renew.service",
        "linux-cert-renew.timer",
        "apply-certificate.sh",
        "configure-host.sh",
    ):
        tar.add(name, name, filter=readonly_member)
    tar.add(out / "versions.json", "versions.json", filter=readonly_member)
    print(len(tar.getmembers()), "files")
