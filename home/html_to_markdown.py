"""Narrow, auditable stdlib HTML-to-Markdown converter for one-time migration."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser

from django.utils.html import strip_tags

from .markdown import (
    CODE_LANGUAGE_CLASS_RE,
    is_markdown_oversized,
    is_safe_image_url,
    is_safe_link_url,
    markdown_byte_length,
    render_markdown,
    render_markdown_plain_text,
)

VOID_TAGS = frozenset({"br", "hr", "img", "area", "base", "col", "embed", "input", "link", "meta", "param", "source", "track", "wbr"})
ACTIVE_UNSUPPORTED_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "svg", "math"})
SUPPORTED_TAGS = frozenset(
    {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "br",
        "hr",
        "blockquote",
        "strong",
        "b",
        "em",
        "i",
        "s",
        "del",
        "strike",
        "code",
        "pre",
        "ul",
        "ol",
        "li",
        "a",
        "img",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
    }
)
ALLOWED_SOURCE_ATTRS: dict[str, frozenset[str]] = {
    "a": frozenset({"href", "title"}),
    "img": frozenset({"src", "alt", "title"}),
    "ol": frozenset({"start"}),
    "code": frozenset({"class"}),
}
BLOCK_TAGS = frozenset(
    {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "hr",
        "blockquote",
        "pre",
        "ul",
        "ol",
        "table",
    }
)


def hash_field_value(value: str | None) -> str:
    """Compute a deterministic SHA-256 digest distinguishing None from empty string."""
    prefix = "null:" if value is None else "str:"
    payload = prefix if value is None else f"{prefix}{value}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class _Node:
    tag: str  # "#root", "#text", or lowercase tag name
    attrs: dict[str, str] = field(default_factory=dict)
    text: str = ""
    children: list[_Node] = field(default_factory=list)


@dataclass
class ConversionFlag:
    code: str
    detail: str
    tag: str | None = None
    attribute: str | None = None

    def to_dict(self) -> dict[str, str]:
        data: dict[str, str] = {"code": self.code, "detail": self.detail}
        if self.tag is not None:
            data["tag"] = self.tag
        if self.attribute is not None:
            data["attribute"] = self.attribute
        return data


@dataclass
class ConversionResult:
    original: str | None
    converted: str | None
    original_sha256: str
    converted_sha256: str
    flags: list[ConversionFlag]
    rendered_html: str
    original_plain_text: str
    converted_plain_text: str
    links: list[str]
    images: list[str]
    code_blocks: int

    def to_plan_record(self, *, model: str, pk: int, field_name: str, identifier: str) -> dict:
        return {
            "model": model,
            "pk": pk,
            "field": field_name,
            "identifier": identifier,
            "original": self.original,
            "original_sha256": self.original_sha256,
            "converted": self.converted,
            "converted_sha256": self.converted_sha256,
            "converted_bytes": markdown_byte_length(self.converted),
            "flags": [flag.to_dict() for flag in self.flags],
            "reviewed": False,
            "summary": {
                "original_plain_text": self.original_plain_text,
                "converted_plain_text": self.converted_plain_text,
                "plain_text_matches": self.original_plain_text == self.converted_plain_text,
                "links": self.links,
                "images": self.images,
                "code_blocks": self.code_blocks,
            },
        }


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root")
        self.stack: list[_Node] = [self.root]
        self.flags: list[ConversionFlag] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_name = tag.lower()
        # Implicitly close sibling <p> or <li> when a new block/item opens.
        if tag_name in BLOCK_TAGS and self.stack[-1].tag == "p":
            self.stack.pop()
        if tag_name == "li" and self.stack[-1].tag == "li":
            self.stack.pop()

        attr_map = {k.lower(): (v or "") for k, v in attrs}
        node = _Node(tag=tag_name, attrs=attr_map)
        self.stack[-1].children.append(node)
        if tag_name not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_name = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        node = _Node(tag=tag_name, attrs=attr_map)
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_name = tag.lower()
        if tag_name in VOID_TAGS:
            return
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == tag_name:
                if idx != len(self.stack) - 1:
                    unclosed = [n.tag for n in self.stack[idx + 1 :]]
                    self.flags.append(
                        ConversionFlag(
                            code="malformed_html",
                            tag=tag_name,
                            detail=f"Closing </{tag_name}> implicitly closed unclosed tag(s): {', '.join(unclosed)}.",
                        )
                    )
                del self.stack[idx:]
                return
        self.flags.append(
            ConversionFlag(
                code="malformed_html",
                tag=tag_name,
                detail=f"Unexpected closing tag </{tag_name}> with no matching opener.",
            )
        )

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(_Node(tag="#text", text=data))

    def handle_comment(self, data: str) -> None:
        self.flags.append(
            ConversionFlag(
                code="html_comment",
                detail="Removed HTML comment during conversion; verify no needed notes were lost.",
            )
        )

    def finish(self) -> _Node:
        self.close()
        if len(self.stack) > 1:
            unclosed = [n.tag for n in self.stack[1:]]
            self.flags.append(
                ConversionFlag(
                    code="malformed_html",
                    detail=f"Unclosed HTML tag(s) at end of input: {', '.join(unclosed)}.",
                )
            )
        return self.root


class _LinkAndImageExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.images: list[str] = []
        self.code_blocks = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag == "a" and attr_map.get("href"):
            self.links.append(attr_map["href"])
        elif tag == "img" and attr_map.get("src"):
            self.images.append(attr_map["src"])
        elif tag == "pre":
            self.code_blocks += 1


def _collapse_inline_ws(text: str) -> str:
    return re.sub(r"[ \t\r\n]+", " ", text)


def _format_inline_code(text: str) -> str:
    runs = re.findall(r"`+", text)
    fence = "`" * (max((len(r) for r in runs), default=0) + 1)
    if text.startswith("`") or text.endswith("`") or (text.startswith(" ") and text.endswith(" ") and text.strip()):
        return f"{fence} {text} {fence}"
    return f"{fence}{text}{fence}"


def _format_fenced_code(text: str, language: str = "") -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    if cleaned.startswith("\n"):
        cleaned = cleaned[1:]
    if cleaned.endswith("\n"):
        cleaned = cleaned[:-1]
    runs = re.findall(r"`{3,}", cleaned)
    fence = "`" * max(3, max((len(r) for r in runs), default=2) + 1)
    return f"{fence}{language}\n{cleaned}\n{fence}"


def _escape_link_text(text: str) -> str:
    return text.replace("[", r"\[").replace("]", r"\]")


def _escape_title(title: str) -> str:
    return title.replace("\\", r"\\").replace('"', r"\"")


def _escape_table_cell(text: str) -> str:
    return text.replace("|", r"\|").replace("\n", " ").strip()


def _extract_raw_text(node: _Node) -> str:
    if node.tag == "#text":
        return node.text
    if node.tag == "br":
        return "\n"
    return "".join(_extract_raw_text(child) for child in node.children)


def _audit_attributes(node: _Node, flags: list[ConversionFlag]) -> None:
    allowed = ALLOWED_SOURCE_ATTRS.get(node.tag, frozenset())
    for attr_name in sorted(node.attrs):
        if attr_name not in allowed:
            flags.append(
                ConversionFlag(
                    code="dropped_attribute",
                    tag=node.tag,
                    attribute=attr_name,
                    detail=f"Dropped unsupported attribute '{attr_name}' on <{node.tag}>.",
                )
            )


class _Converter:
    def __init__(self, flags: list[ConversionFlag]) -> None:
        self.flags = flags

    def convert_root(self, root: _Node) -> str:
        blocks = self._render_blocks(root.children)
        return "\n\n".join(block for block in blocks if block.strip()).strip()

    def _render_blocks(self, nodes: list[_Node], *, list_indent: int = 0) -> list[str]:
        blocks: list[str] = []
        inline_buf: list[_Node] = []

        def flush_inline() -> None:
            if not inline_buf:
                return
            text = self._render_inline_nodes(inline_buf).strip()
            if text:
                blocks.append(text)
            inline_buf.clear()

        for node in nodes:
            if node.tag in BLOCK_TAGS:
                flush_inline()
                rendered = self._render_block_node(node, list_indent=list_indent)
                if rendered:
                    blocks.append(rendered)
            elif node.tag in ACTIVE_UNSUPPORTED_TAGS:
                flush_inline()
                self.flags.append(
                    ConversionFlag(
                        code="unsupported_active_tag",
                        tag=node.tag,
                        detail=f"Removed unsupported active tag <{node.tag}>; review manually.",
                    )
                )
            elif node.tag not in SUPPORTED_TAGS and node.tag != "#text":
                # Preserve inner content of unknown container tags while flagging them.
                has_block_child = any(c.tag in BLOCK_TAGS for c in node.children)
                if has_block_child:
                    flush_inline()
                    self.flags.append(
                        ConversionFlag(
                            code="unsupported_tag",
                            tag=node.tag,
                            detail=f"Unsupported container tag <{node.tag}> unwrapped; review formatting.",
                        )
                    )
                    _audit_attributes(node, self.flags)
                    blocks.extend(self._render_blocks(node.children, list_indent=list_indent))
                else:
                    inline_buf.append(node)
            else:
                inline_buf.append(node)

        flush_inline()
        return blocks

    def _render_block_node(self, node: _Node, *, list_indent: int = 0) -> str:
        tag = node.tag
        _audit_attributes(node, self.flags)

        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            level = int(tag[1])
            if level == 1:
                level = 2
                self.flags.append(
                    ConversionFlag(
                        code="legacy_h1",
                        tag="h1",
                        detail="Converted legacy <h1> to H2 (##) because page template owns H1; review heading hierarchy.",
                    )
                )
            content = self._render_inline_nodes(node.children).strip()
            return f"{'#' * level} {content}" if content else ""

        if tag == "p":
            return self._render_inline_nodes(node.children).strip()

        if tag == "hr":
            return "---"

        if tag == "blockquote":
            inner_blocks = self._render_blocks(node.children)
            if not inner_blocks:
                return ""
            joined = "\n\n".join(inner_blocks)
            return "\n".join(f"> {line}" if line else ">" for line in joined.splitlines())

        if tag == "pre":
            language = ""
            code_children = [c for c in node.children if c.tag == "code"]
            if len(code_children) == 1 and all(
                c is code_children[0] or (c.tag == "#text" and not c.text.strip())
                for c in node.children
            ):
                code_node = code_children[0]
                _audit_attributes(code_node, self.flags)
                raw_class = code_node.attrs.get("class", "").strip()
                if raw_class:
                    normalized = raw_class.lower()
                    if CODE_LANGUAGE_CLASS_RE.fullmatch(normalized):
                        language = normalized.removeprefix("language-")
                    else:
                        self.flags.append(
                            ConversionFlag(
                                code="dropped_attribute",
                                tag="code",
                                attribute="class",
                                detail=f"Dropped invalid code class '{raw_class}' on <pre><code>.",
                            )
                        )
                raw_code = _extract_raw_text(code_node)
            else:
                raw_code = _extract_raw_text(node)
            return _format_fenced_code(raw_code, language=language)

        if tag in {"ul", "ol"}:
            return self._render_list(node, list_indent=list_indent)

        if tag == "table":
            return self._render_table(node)

        return ""

    def _render_list(self, node: _Node, *, list_indent: int = 0) -> str:
        ordered = node.tag == "ol"
        start = 1
        if ordered and "start" in node.attrs:
            raw_start = node.attrs["start"].strip()
            if raw_start.isascii() and raw_start.isdigit() and 1 <= int(raw_start) <= 10_000:
                start = int(raw_start)
            else:
                self.flags.append(
                    ConversionFlag(
                        code="dropped_attribute",
                        tag="ol",
                        attribute="start",
                        detail=f"Dropped invalid start attribute '{raw_start}' on <ol>.",
                    )
                )

        lines: list[str] = []
        index = start
        prefix_spaces = " " * list_indent
        for child in node.children:
            if child.tag == "#text" and not child.text.strip():
                continue
            if child.tag != "li":
                self.flags.append(
                    ConversionFlag(
                        code="malformed_html",
                        tag=child.tag,
                        detail=f"Unexpected <{child.tag}> directly inside <{node.tag}>.",
                    )
                )
                continue
            _audit_attributes(child, self.flags)
            marker = f"{index}. " if ordered else "- "
            index += 1
            item_lines = self._render_list_item(child, list_indent=list_indent + len(marker))
            if not item_lines:
                lines.append(f"{prefix_spaces}{marker.rstrip()}")
                continue
            lines.append(f"{prefix_spaces}{marker}{item_lines[0]}")
            cont_indent = " " * (list_indent + len(marker))
            for extra_line in item_lines[1:]:
                if extra_line == "":
                    lines.append("")
                elif extra_line.startswith(" " * (list_indent + len(marker))):
                    lines.append(extra_line)
                else:
                    lines.append(f"{cont_indent}{extra_line}")
        return "\n".join(lines)

    def _render_list_item(self, item: _Node, *, list_indent: int) -> list[str]:
        parts: list[str] = []
        inline_buf: list[_Node] = []

        def flush_inline() -> None:
            if not inline_buf:
                return
            text = self._render_inline_nodes(inline_buf).strip()
            if text:
                parts.append(text)
            inline_buf.clear()

        for child in item.children:
            if child.tag in {"ul", "ol"}:
                flush_inline()
                nested = self._render_list(child, list_indent=list_indent)
                if nested:
                    parts.append(nested)
            elif child.tag in BLOCK_TAGS:
                flush_inline()
                rendered = self._render_block_node(child, list_indent=list_indent)
                if rendered:
                    parts.append(rendered)
            else:
                inline_buf.append(child)
        flush_inline()

        lines: list[str] = []
        for idx, part in enumerate(parts):
            if idx > 0 and not part.startswith(" " * list_indent):
                lines.append("")
            lines.extend(part.splitlines())
        return lines

    def _render_table(self, table: _Node) -> str:
        rows: list[tuple[list[str], bool]] = []

        def collect_rows(container: _Node, *, in_head: bool) -> None:
            for child in container.children:
                if child.tag == "thead":
                    _audit_attributes(child, self.flags)
                    collect_rows(child, in_head=True)
                elif child.tag == "tbody":
                    _audit_attributes(child, self.flags)
                    collect_rows(child, in_head=False)
                elif child.tag == "tr":
                    _audit_attributes(child, self.flags)
                    cells: list[str] = []
                    all_th = True
                    for cell in child.children:
                        if cell.tag in {"th", "td"}:
                            _audit_attributes(cell, self.flags)
                            if cell.tag != "th":
                                all_th = False
                            if any(c.tag in BLOCK_TAGS for c in cell.children):
                                self.flags.append(
                                    ConversionFlag(
                                        code="complex_table_cell",
                                        tag=cell.tag,
                                        detail="Table cell contains block-level markup flattened for GFM table; review manually.",
                                    )
                                )
                            cells.append(_escape_table_cell(self._render_inline_nodes(cell.children)))
                    if cells:
                        rows.append((cells, in_head or all_th))
                elif child.tag != "#text" or child.text.strip():
                    self.flags.append(
                        ConversionFlag(
                            code="unsupported_tag",
                            tag=child.tag,
                            detail=f"Unsupported element <{child.tag}> inside <table>; review manually.",
                        )
                    )

        collect_rows(table, in_head=False)
        if not rows:
            return ""

        col_count = max(len(r[0]) for r in rows)
        header_cells, first_is_header = rows[0]
        if not first_is_header:
            self.flags.append(
                ConversionFlag(
                    code="table_header_inferred",
                    tag="table",
                    detail="HTML table had no <thead>/<th> header row; first row promoted to GFM header.",
                )
            )

        def fmt_row(cells: list[str]) -> str:
            padded = cells + [""] * (col_count - len(cells))
            return "| " + " | ".join(padded) + " |"

        output = [
            fmt_row(header_cells),
            "| " + " | ".join(["---"] * col_count) + " |",
        ]
        for row_cells, _ in rows[1:]:
            output.append(fmt_row(row_cells))
        return "\n".join(output)

    def _render_inline_nodes(self, nodes: list[_Node]) -> str:
        parts = [self._render_inline_node(node) for node in nodes]
        return "".join(parts)

    def _render_inline_node(self, node: _Node) -> str:
        tag = node.tag
        if tag == "#text":
            return _collapse_inline_ws(node.text)

        if tag in ACTIVE_UNSUPPORTED_TAGS:
            self.flags.append(
                ConversionFlag(
                    code="unsupported_active_tag",
                    tag=tag,
                    detail=f"Removed unsupported active tag <{tag}>; review manually.",
                )
            )
            return ""

        _audit_attributes(node, self.flags)

        if tag == "br":
            return "\\\n"

        if tag in {"strong", "b"}:
            inner = self._render_inline_nodes(node.children).strip()
            return f"**{inner}**" if inner else ""

        if tag in {"em", "i"}:
            inner = self._render_inline_nodes(node.children).strip()
            return f"*{inner}*" if inner else ""

        if tag in {"s", "del", "strike"}:
            inner = self._render_inline_nodes(node.children).strip()
            return f"~~{inner}~~" if inner else ""

        if tag == "code":
            raw_class = node.attrs.get("class", "").strip()
            if raw_class:
                self.flags.append(
                    ConversionFlag(
                        code="dropped_attribute",
                        tag="code",
                        attribute="class",
                        detail=f"Dropped class '{raw_class}' on inline <code> (Markdown inline code has no class syntax).",
                    )
                )
            return _format_inline_code(_extract_raw_text(node))

        if tag == "a":
            inner = self._render_inline_nodes(node.children).strip()
            href = node.attrs.get("href", "").strip()
            title = node.attrs.get("title", "").strip()
            if not href:
                self.flags.append(
                    ConversionFlag(
                        code="missing_link_href",
                        tag="a",
                        detail="Anchor tag has no href; preserved text without link.",
                    )
                )
                return inner
            if not is_safe_link_url(href):
                self.flags.append(
                    ConversionFlag(
                        code="disallowed_link_url",
                        tag="a",
                        attribute="href",
                        detail=f"Disallowed link URL '{href}' omitted; preserved text for review.",
                    )
                )
                return inner
            label = _escape_link_text(inner or href)
            if title:
                return f'[{label}]({href} "{_escape_title(title)}")'
            return f"[{label}]({href})"

        if tag == "img":
            src = node.attrs.get("src", "").strip()
            alt = _escape_link_text(node.attrs.get("alt", "").strip())
            title = node.attrs.get("title", "").strip()
            if not src:
                self.flags.append(
                    ConversionFlag(
                        code="missing_image_src",
                        tag="img",
                        detail="Image tag has no src; review manually.",
                    )
                )
                return alt
            if not is_safe_image_url(src):
                self.flags.append(
                    ConversionFlag(
                        code="disallowed_image_url",
                        tag="img",
                        attribute="src",
                        detail=f"Disallowed image URL '{src}' (must be HTTPS or root-relative); review manually.",
                    )
                )
                return alt
            if title:
                return f'![{alt}]({src} "{_escape_title(title)}")'
            return f"![{alt}]({src})"

        if tag == "u":
            self.flags.append(
                ConversionFlag(
                    code="unsupported_tag",
                    tag="u",
                    detail="Unsupported <u> tag has no Markdown equivalent; text preserved without underline for manual review.",
                )
            )
            return self._render_inline_nodes(node.children)

        # Any other unknown tag: preserve inner content and flag for review.
        self.flags.append(
            ConversionFlag(
                code="unsupported_tag",
                tag=tag,
                detail=f"Unsupported tag <{tag}> unwrapped; inner text preserved for manual review.",
            )
        )
        return self._render_inline_nodes(node.children)


def convert_html_to_markdown(value: str | None) -> ConversionResult:
    """Convert a legacy HTML description to restricted Markdown with full flag reporting."""
    original_hash = hash_field_value(value)
    if value is None:
        return ConversionResult(
            original=None,
            converted=None,
            original_sha256=original_hash,
            converted_sha256=original_hash,
            flags=[],
            rendered_html="",
            original_plain_text="",
            converted_plain_text="",
            links=[],
            images=[],
            code_blocks=0,
        )

    if not value.strip():
        converted = ""
        return ConversionResult(
            original=value,
            converted=converted,
            original_sha256=original_hash,
            converted_sha256=hash_field_value(converted),
            flags=[],
            rendered_html="",
            original_plain_text="",
            converted_plain_text="",
            links=[],
            images=[],
            code_blocks=0,
        )

    builder = _TreeBuilder()
    builder.feed(value)
    root = builder.finish()

    converter = _Converter(builder.flags)
    converted = converter.convert_root(root)

    if is_markdown_oversized(converted):
        builder.flags.append(
            ConversionFlag(
                code="markdown_too_large",
                detail=(
                    f"Converted Markdown is {markdown_byte_length(converted)} UTF-8 bytes, "
                    "exceeding the 100 KiB limit."
                ),
            )
        )

    rendered_html = str(render_markdown(converted))
    extractor = _LinkAndImageExtractor()
    extractor.feed(rendered_html)

    # Normalize plain text on both sides for review diffing.
    original_plain = " ".join(
        unescape(strip_tags(re.sub(r"</?(?:p|div|li|h[1-6]|br|tr|blockquote|pre)\b[^>]*>", " ", value))).split()
    )
    converted_plain = render_markdown_plain_text(converted)

    return ConversionResult(
        original=value,
        converted=converted,
        original_sha256=original_hash,
        converted_sha256=hash_field_value(converted),
        flags=builder.flags,
        rendered_html=rendered_html,
        original_plain_text=original_plain,
        converted_plain_text=converted_plain,
        links=extractor.links,
        images=extractor.images,
        code_blocks=extractor.code_blocks,
    )


def render_review_report_markdown(plan: dict) -> str:
    """Format a human-readable private Markdown review report from a conversion plan."""
    lines = [
        "# HTML-to-Markdown Conversion Audit Report",
        "",
        f"- Total records: {len(plan['records'])}",
        f"- Unreviewed records: {sum(1 for r in plan['records'] if r.get('reviewed') is not True)}",
        f"- Flagged records: {sum(1 for r in plan['records'] if r['flags'])}",
        "",
    ]
    for record in plan["records"]:
        status = "REVIEWED" if record.get("reviewed") is True else "NEEDS REVIEW"
        lines.extend(
            [
                f"## {record['model']} #{record['pk']} ({record['identifier']}) — {record['field']} [{status}]",
                "",
                f"- Original SHA-256: `{record['original_sha256']}`",
                f"- Converted SHA-256: `{record['converted_sha256']}`",
                f"- Converted size: {record['converted_bytes']} UTF-8 bytes",
                f"- Plain text matches: {record['summary']['plain_text_matches']}",
                f"- Links: {json.dumps(record['summary']['links'])}",
                f"- Images: {json.dumps(record['summary']['images'])}",
                f"- Code blocks: {record['summary']['code_blocks']}",
                "",
            ]
        )
        if record["flags"]:
            lines.append("### Flags")
            lines.append("")
            for flag in record["flags"]:
                lines.append(f"- `{flag['code']}`: {flag['detail']}")
            lines.append("")
        lines.extend(
            [
                "### Original",
                "",
                "~~~~html",
                record["original"] if record["original"] is not None else "<NULL>",
                "~~~~",
                "",
                "### Proposed Markdown",
                "",
                "~~~~markdown",
                record["converted"] if record["converted"] is not None else "<NULL>",
                "~~~~",
                "",
            ]
        )
    return "\n".join(lines)
