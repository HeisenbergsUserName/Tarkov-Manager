"""Validate M0 documentation links, decision coverage, embedded source and golden hashes."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]


def git_text_bytes(path: Path) -> bytes:
    """Hash text fixtures independently of Git's Windows CRLF checkout policy."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def markdown_files() -> list[Path]:
    files = list((ROOT / "docs").rglob("*.md"))
    files.extend([ROOT / "README.md", ROOT / "AGENTS.md"])
    return sorted(path for path in files if path.exists())


def validate_links() -> list[str]:
    errors: list[str] = []
    link_pattern = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
    for source in markdown_files():
        for raw in link_pattern.findall(source.read_text(encoding="utf-8")):
            target = raw.strip().split()[0].strip("<>")
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path_part = unquote(target.split("#", 1)[0])
            if not path_part:
                continue
            resolved = (source.parent / path_part).resolve()
            if not resolved.exists():
                errors.append(f"broken link: {source.relative_to(ROOT)} -> {target}")
    return errors


def validate_golden() -> list[str]:
    errors: list[str] = []
    directory = ROOT / "docs" / "development" / "golden"
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1:
        errors.append("golden manifest schema_version is not 1")
    entries = manifest.get("fixtures", [])
    required_keys = {
        "path",
        "sha256",
        "requirement_ids",
        "acceptance_id",
        "oracle",
        "normalization",
    }
    manifest_paths = {entry.get("path") for entry in entries}
    disk_paths = {
        path.name for path in directory.glob("*.json") if path.name != "manifest.json"
    }
    if manifest_paths != disk_paths:
        errors.append(
            f"golden file set mismatch: manifest={sorted(manifest_paths)} disk={sorted(disk_paths)}"
        )
    acceptance_ids: set[str] = set()
    for entry in entries:
        missing = required_keys - set(entry)
        if missing:
            errors.append(
                f"golden metadata missing for {entry.get('path')}: {sorted(missing)}"
            )
            continue
        if (
            not entry["requirement_ids"]
            or not entry["acceptance_id"]
            or not entry["oracle"]
        ):
            errors.append(f"golden metadata empty for {entry['path']}")
        if entry["acceptance_id"] in acceptance_ids:
            errors.append(f"duplicate golden acceptance id: {entry['acceptance_id']}")
        acceptance_ids.add(entry["acceptance_id"])
        if not set(entry["normalization"]).issubset(
            {"exact", "set_equivalent", "ignored", "approved_difference"}
        ):
            errors.append(f"unknown normalization class for {entry['path']}")
        path = directory / entry["path"]
        actual = hashlib.sha256(git_text_bytes(path)).hexdigest()
        if actual != entry["sha256"]:
            errors.append(f"golden hash mismatch: {entry['path']}")
        json.loads(path.read_text(encoding="utf-8"))
    return errors


def issue_data(report: Path) -> list[dict[str, object]]:
    html = report.read_text(encoding="utf-8")
    match = re.search(
        r'<script type="application/json" id="issue-data">(.*?)</script>',
        html,
        re.DOTALL,
    )
    if match is None:
        raise RuntimeError("issue-data block missing")
    return json.loads(match.group(1))


def validate_decisions() -> list[str]:
    errors: list[str] = []
    report = (
        ROOT / "docs" / "decisions" / "modular-refactor-decision-agenda-report.html"
    )
    issues = issue_data(report)
    ids = [str(issue["id"]) for issue in issues]
    if len(ids) != 100 or len(set(ids)) != 100:
        errors.append(
            f"interactive report decision count is {len(ids)}/{len(set(ids))} unique"
        )
    selected = (ROOT / "docs" / "decisions" / "selected-decisions.md").read_text(
        encoding="utf-8"
    )
    selected_ids = re.findall(r"^\| ([A-Z]-\d{2}) \|", selected, re.MULTILINE)
    if len(selected_ids) != 100 or set(selected_ids) != set(ids):
        errors.append(f"selected decision coverage is {len(selected_ids)} rows")
    readiness = (ROOT / "docs" / "decisions" / "decision-readiness.md").read_text(
        encoding="utf-8"
    )
    ready_ids = re.findall(r"^\| ([A-Z]-\d{2}) \|", readiness, re.MULTILINE)
    if len(ready_ids) != 100 or set(ready_ids) != set(ids):
        errors.append(f"readiness decision coverage is {len(ready_ids)} rows")
    report_text = report.read_text(encoding="utf-8")
    if "PENDING" in readiness or "PENDING" in report_text:
        errors.append("unexpected PENDING marker in decision artifacts")
    return errors


def validate_embedded_markdown() -> list[str]:
    source = (
        (ROOT / "docs" / "architecture" / "product-requirements-and-modular-design.md")
        .read_text(encoding="utf-8")
        .rstrip()
    )
    html = (
        ROOT
        / "docs"
        / "architecture"
        / "product-requirements-and-modular-design-report.html"
    ).read_text(encoding="utf-8")
    match = re.search(
        r'<script type="text/plain" id="markdown-source">\s*\n(.*?)\s*</script>',
        html,
        re.DOTALL,
    )
    if match is None:
        return ["embedded product Markdown block missing"]
    embedded = match.group(1).rstrip().replace("<\\/script", "</script")
    return [] if embedded == source else ["embedded product Markdown is stale"]


def main() -> None:
    errors = (
        validate_links()
        + validate_golden()
        + validate_decisions()
        + validate_embedded_markdown()
    )
    if errors:
        for error in errors:
            print(f"FAIL: {error}")
        raise SystemExit(1)
    print("PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown")


if __name__ == "__main__":
    main()
