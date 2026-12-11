"""Check governed Markdown prose for unfilled template placeholders."""

import re
from pathlib import Path

from scripts.ci.markdown import unfenced_lines

DOCS = Path("docs")
PLACEHOLDER = re.compile(r"\{\{[A-Z][A-Z0-9_]*\}\}")
INLINE_CODE = re.compile(r"(?<!\x60)(\x60+)(?!\x60).*?(?<!\x60)\1(?!\x60)")


def find_placeholders(markdown):
    for number, line in unfenced_lines(markdown):
        if line.startswith(("    ", "\t")):
            continue
        prose = INLINE_CODE.sub("", line)
        for placeholder in PLACEHOLDER.findall(prose):
            yield number, placeholder


def main():
    paths = [Path("readme.md"), Path("deployment_checklist.md"), *sorted(DOCS.rglob("*.md"))]
    findings = [
        f"{path}:{line}: unfilled documentation placeholder {placeholder}"
        for path in paths
        for line, placeholder in find_placeholders(path.read_text(encoding="utf-8"))
    ]
    if findings:
        raise SystemExit("\n".join(findings))
    print(f"Documentation placeholders checked in {len(paths)} files.")


if __name__ == "__main__":
    main()
