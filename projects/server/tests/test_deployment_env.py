import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deployment_env import public_host, ssh_target


class DeploymentEnvironment(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_no_implicit_host_or_login(self):
        with self.assertRaises(KeyError):
            public_host()
        with self.assertRaises(KeyError):
            ssh_target()

    @patch.dict(os.environ, {"PUBLIC_HOST": "192.0.2.10"})
    def test_public_host_only(self):
        self.assertEqual(public_host(), "192.0.2.10")
        for value in ("", "https://example.test", "192.0.2.1:80", "127.0.0.1\noption"):
            os.environ["PUBLIC_HOST"] = value
            with self.assertRaises(ValueError):
                public_host()

    def test_pinned_ssh_files(self):
        with tempfile.TemporaryDirectory(prefix="deploy checks ") as folder:
            key = Path(folder) / "key"
            known = Path(folder) / "known_hosts"
            values = dict(
                TARKOV_SSH_USER="deploy", TARKOV_SSH_KEY=str(key), TARKOV_SSH_KNOWN_HOSTS=str(known)
            )
            with patch.dict(os.environ, values):
                key.touch()
                with self.assertRaises(ValueError):
                    ssh_target()
                known.touch()
                self.assertEqual(ssh_target(), ("deploy", key.resolve(), known.resolve()))
                os.environ["TARKOV_SSH_USER"] = "-option"
                with self.assertRaises(ValueError):
                    ssh_target()
