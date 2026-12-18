"""A Linux build contains the complete frontend, but neither local storage nor analytics."""

import json
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import tomllib
import unittest
from pathlib import Path

ARCHIVE = Path("dist/tarkov-server.tar.xz")
FRONTEND = Path("../webui/src/tarkov_optimizer_webui/frontend")


class Packaging(unittest.TestCase):
    def test_entire_ui_is_shared_verbatim(self):
        expected = {
            f"frontend/{p.relative_to(FRONTEND).as_posix()}": p for p in FRONTEND.rglob("*") if p.is_file()
        }
        with tarfile.open(ARCHIVE) as archive:
            names = set(archive.getnames())
            self.assertEqual({n for n in names if n.startswith("frontend/")}, expected.keys())
            for name, path in expected.items():
                self.assertEqual(archive.extractfile(name).read(), path.read_bytes(), name)
            for member in archive:
                self.assertTrue(member.isfile())
                self.assertEqual(member.mode & 0o022, 0, member.name)
                self.assertFalse(
                    member.name.lower().endswith((".db", ".sqlite3", ".log", ".pem", ".cmd", ".ps1"))
                )
                self.assertNotIn("tarkov_windows", member.name)
                self.assertNotIn("tarkov_optimizer_webui", member.name)
                self.assertNotIn("/usage.py", member.name)
                self.assertNotIn("/report.py", member.name)
                self.assertNotIn("/__main__.py", member.name)
            self.assertTrue(
                {"deploy/tarkov-web.service", "deploy/tarkov-refresh.timer", "deploy/tarkov-refresh.service"}
                <= names
            )
            versions = json.loads(archive.extractfile("versions.json").read())
            lock = tomllib.loads(Path("uv.lock").read_text("utf8"))
            self.assertEqual(
                versions, {p["name"]: p["version"] for p in lock["package"] if "registry" in p["source"]}
            )

    def test_import_without_editable_packages(self):
        check = """
from importlib.util import find_spec
from pathlib import Path
import sys
root=Path("src").resolve()
sys.path[:0]=[str(root),*sys.argv[1:]]
from tarkov_server import refresh,worker,server
from tarkov_linux import warm_parent
from tarkov_core import choices
assert find_spec("tarkov_optimizer_webui") is None
assert find_spec("tarkov_windows") is None
assert find_spec("tarkov_optimizer_cli.__main__") is None
assert set(server.bootstrap("zh-CN")["commands"])==server.FIELDS.keys()
site=server.Site(Path("."),Path("icons"),"test")
assert b'data-runtime="server"' in site.static["/"][0]
for name in ("tarkov_core","tarkov_server","tarkov_linux","tarkov_optimizer_cli"):
    assert Path(sys.modules[name].__file__).resolve().is_relative_to(root)
"""
        with tempfile.TemporaryDirectory() as folder, tarfile.open(ARCHIVE) as archive:
            archive.extractall(folder, filter="data")
            wheels = [sysconfig.get_path(k) for k in ("purelib", "platlib")]
            subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", check, *wheels], cwd=folder, check=True, timeout=75
            )
