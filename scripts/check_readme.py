"""README gate: required sections, live image/link targets and diagram pairs.

Run: `uv run python scripts/check_readme.py`
Exits 0 with `readme check: ok`; prints every finding and exits 1 otherwise.
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
DIAGRAMS = ROOT / "docs" / "diagrams"
REQUIRED = (
    "## Overview",
    "## Architecture",
    "## Request and data flow",
    "## Quickstart",
    "## Tests and gates",
    "## Extension recipe",
    "## Use recommendations",
    "## Troubleshooting",
    "## License",
)
LINK = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
EMBED = re.compile(r"!\[[^\]]*\]\((docs/diagrams/[^)]+\.svg)\)")


def check_sections(text: str) -> list[str]:
    return [f"missing section: {heading}" for heading in REQUIRED if heading not in text]


def check_links(text: str) -> list[str]:
    findings: list[str] = []
    for target in LINK.findall(text):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        path = (ROOT / target.split("#")[0]).resolve()
        if not path.exists():
            findings.append(f"broken link: {target}")
    return findings


def check_diagrams(text: str) -> list[str]:
    findings: list[str] = []
    embedded = set(EMBED.findall(text))
    for source in sorted(DIAGRAMS.glob("*.drawio")):
        export = source.with_name(source.name + ".svg")
        if not export.is_file():
            findings.append(f"missing export: {export.relative_to(ROOT)}")
            continue
        if not export.stat().st_mtime > source.stat().st_mtime:
            findings.append(f"stale export: {export.relative_to(ROOT)}")
        svg = export.read_text(encoding="utf-8")
        if svg.count("<svg") != 1 or " content=" not in svg:
            findings.append(f"export lacks embedded source: {export.relative_to(ROOT)}")
        relative = str(export.relative_to(ROOT))
        if relative not in embedded:
            findings.append(f"diagram not embedded in README: {relative}")
    return findings


def main() -> int:
    text = README.read_text(encoding="utf-8")
    findings = check_sections(text) + check_links(text) + check_diagrams(text)
    if findings:
        for finding in findings:
            print(f"README VIOLATION: {finding}", file=sys.stderr)
        return 1
    print("readme check: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
