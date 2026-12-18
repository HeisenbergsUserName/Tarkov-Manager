"""Synchronize the Markdown source embedded in the offline product report."""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs" / "architecture" / "product-requirements-and-modular-design.md"
REPORT = ROOT / "docs" / "architecture" / "product-requirements-and-modular-design-report.html"


def main() -> None:
    markdown = SOURCE.read_text(encoding="utf-8").rstrip() + "\n"
    markdown = re.sub(r"</script", r"<\\/script", markdown, flags=re.IGNORECASE)
    html = REPORT.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(<script type="text/plain" id="markdown-source">\s*\n)(.*?)(\s*</script>)',
        re.DOTALL,
    )
    match = pattern.search(html)
    if match is None:
        raise RuntimeError("markdown-source block not found")
    updated = html[: match.start()] + match.group(1) + markdown + "  </script>" + html[match.end() :]
    REPORT.write_text(updated, encoding="utf-8", newline="\n")
    print(f"synchronized {len(markdown.splitlines())} Markdown lines")


if __name__ == "__main__":
    main()
