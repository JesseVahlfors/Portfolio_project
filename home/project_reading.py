"""Build project contents from the shared, sanitized Markdown output."""

import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser

from django.utils.safestring import mark_safe
from django.utils.text import slugify

from .markdown import render_markdown

_HEADINGS = {"h2", "h3", "h4", "h5", "h6"}


@dataclass(frozen=True)
class ProjectSection:
    anchor: str
    heading_text: str
    heading_level: int


class _ProjectHeadings(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.line_starts = [0, *(match.end() for match in re.finditer("\n", source))]
        self.sections = []
        self.insertions = []
        self.occurrences = Counter()
        self.parts = None

    def handle_starttag(self, tag, attrs):
        if tag in _HEADINGS:
            line, column = self.getpos()
            self.heading_offset = self.line_starts[line - 1] + column + len(tag) + 1
            self.parts = []
        elif self.parts is not None:
            if tag == "img":
                self.parts.append(dict(attrs).get("alt") or "")
            elif tag == "br":
                self.parts.append(" ")

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag not in _HEADINGS or self.parts is None:
            return
        label = " ".join("".join(self.parts).split())
        self.parts = None
        if not label:
            return

        slug = slugify(label, allow_unicode=True) or "heading"
        self.occurrences[slug] += 1
        occurrence = self.occurrences[slug]
        # slugify collapses adjacent hyphens, reserving "--" for duplicate suffixes.
        anchor = f"project-section-{slug}"
        if occurrence > 1:
            anchor += f"--{occurrence}"
        self.sections.append(ProjectSection(anchor, label, int(tag[1])))
        self.insertions.append((self.heading_offset, anchor))


def render_project_reading(value):
    """Keep the original sanitized markup and insert only generated attributes."""
    html = render_markdown(value)
    headings = _ProjectHeadings(html)
    headings.feed(html)
    headings.close()

    parts = []
    start = 0
    for offset, anchor in headings.insertions:
        parts.extend((html[start:offset], f' id="{anchor}" tabindex="-1"'))
        start = offset
    parts.append(html[start:])
    return mark_safe("".join(parts)), headings.sections
