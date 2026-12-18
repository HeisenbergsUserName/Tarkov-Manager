"""Build the Linux distribution from the current shared source and the full desktop frontend."""

import argparse
import io
import json
import re
import sqlite3
import subprocess
import tarfile
import tomllib
from contextlib import closing
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT.parent / "webui/src/tarkov_optimizer_webui"
OUT = ROOT / "dist"
SOURCES = (
    ROOT / "src/tarkov_server",
    ROOT.parent / "backends/linux/src/tarkov_linux",
    ROOT.parent / "core/src/tarkov_core",
    ROOT.parent / "core/src/tarkov_optimizer_cli",
)


def audio_template():
    # Publish the validated public mix parameters, never copy a desktop database.
    spec = spec_from_file_location("audio_source", WEB / "head_audio.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    with closing(sqlite3.connect(module.AUDIO_DB.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        revision, digest = db.execute("SELECT revision,content_digest FROM snapshot").fetchone()
    template = module.audio_options(revision, digest)
    if template["status"] != "ok":
        raise ValueError("Missing or invalid public audio mix data")
    return template


def public_member(info):
    info.mode = 0o644
    return info


def package(icons=False):
    OUT.mkdir(exist_ok=True)
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf8"))
    versions = {pkg["name"]: pkg["version"] for pkg in lock["package"] if "registry" in pkg["source"]}
    assets = {}
    for pkg in SOURCES:
        for path in sorted(pkg.iterdir()):
            if path.name == "__main__.py" or path.suffix not in (".py", ".json", ".typed"):
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError(path.name)
            assets[f"src/{pkg.name}/{path.name}"] = path
    for path in sorted((WEB / "frontend").rglob("*")):
        if path.suffix not in (".js", ".css", ".html", ".png"):
            continue
        if path.is_symlink() or not path.is_file() or WEB not in path.resolve().parents:
            raise ValueError("Unexpected asset location")
        if path.suffix == ".js":
            subprocess.run(["node", "--check", str(path)], check=True)
        assets[path.relative_to(WEB).as_posix()] = path
    for path in sorted((ROOT.parent / "deploy/server").glob("tarkov-*")):
        if path.suffix in (".service", ".timer", ".sh"):
            assets["deploy/" + path.name] = path
    with tarfile.open(OUT / "tarkov-server.tar.xz", "w:xz") as package:
        for name, path in assets.items():
            package.add(path, name, recursive=False, filter=public_member)
        for name, content in [("versions", versions), ("head-audio", audio_template())]:
            data = json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
            info = tarfile.TarInfo(name + ".json")
            info.size = len(data)
            package.addfile(info, io.BytesIO(data))
        print("Linux runtime", len(package.getnames()), "files")
    if icons:
        with tarfile.open(OUT / "tarkov-icons.tar.gz", "w:gz", compresslevel=1) as package:
            for path in sorted((ROOT.parent / "webui/var/item-icons").glob("*.webp")):
                if (
                    not re.fullmatch(r"(?:[0-9a-f]{24}|customdogtags12345678910)\.webp", path.name)
                    or path.is_symlink()
                    or path.stat().st_size > 512000
                ):
                    raise ValueError("Invalid icon")
                data = path.read_bytes()
                if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
                    raise ValueError("Not a WebP")
                package.add(path, "icons/" + path.name, filter=public_member)
            print("Public icons", len(package.getnames()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--icons", action="store_true")
    package(parser.parse_args().icons)
