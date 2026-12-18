from __future__ import annotations

import ast
from pathlib import Path


def test_new_project_has_no_legacy_runtime_dependency() -> None:
    project = Path(__file__).resolve().parents[1]
    forbidden = (
        "projects.legacy",
        "projects/legacy",
        "projects\\legacy",
        "legacy.src",
        "legacy/src",
        "legacy\\src",
    )
    checked = [project / "pyproject.toml", project / "uv.lock", *sorted((project / "src").rglob("*.py"))]
    for path in checked:
        content = path.read_text(encoding="utf-8").lower()
        assert not any(marker in content for marker in forbidden), path


def test_new_project_has_no_legacy_import_or_source_symlink() -> None:
    project = Path(__file__).resolve().parents[1]
    source = project / "src"
    assert not [path for path in source.rglob("*") if path.is_symlink()]
    for path in source.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = [
            name
            for node in ast.walk(tree)
            for name in (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
        ]
        assert not [name for name in imported if name == "legacy" or name.startswith("legacy.")], path


def test_cli_tree_contains_no_web_or_gui_assets() -> None:
    project = Path(__file__).resolve().parents[1]
    forbidden_suffixes = {".html", ".css", ".js", ".tsx", ".jsx"}
    source_paths = [project / "src", project / "tests"]
    assert not [
        path
        for source_path in source_paths
        for path in source_path.rglob("*")
        if path.suffix.lower() in forbidden_suffixes
    ]
