"""Configuration for operator-run checks, never imported by the server."""

import os
import re
from ipaddress import IPv4Address
from pathlib import Path


def public_host() -> str:
    return str(IPv4Address(os.environ["PUBLIC_HOST"]))


def ssh_target() -> tuple[str, Path, Path]:
    user = os.environ["TARKOV_SSH_USER"]
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]*", user):
        raise ValueError("Invalid TARKOV_SSH_USER")
    key = Path(os.environ["TARKOV_SSH_KEY"])
    known = Path(os.environ["TARKOV_SSH_KNOWN_HOSTS"])
    if not key.is_file() or not known.is_file():
        raise ValueError("Expected SSH key and pinned known_hosts files")
    return user, key.resolve(), known.resolve()
