"""Shared restricted Markdown rendering and sanitization boundary."""

from __future__ import annotations

import re
from enum import StrEnum
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

import nh3
from django.core.exceptions import ValidationError
from django.utils.safestring import SafeString, mark_safe
from markdown_it import MarkdownIt
from markdown_it.token import Token

MAX_MARKDOWN_BYTES = 102_400  # 100 KiB UTF-8
MAX_NESTING = 20

OVERSIZED_MARKDOWN_MESSAGE = (
    f"Markdown content must be {MAX_MARKDOWN_BYTES:,} UTF-8 bytes (100 KiB) or smaller."
)
OVERSIZED_FALLBACK_HTML = (
    "<p>This content is unavailable because it exceeds the maximum supported size.</p>"
)

ALLOWED_TAGS: frozenset[str] = frozenset(
    {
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
        "em",
        "s",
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

CLEAN_CONTENT_TAGS: frozenset[str] = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "embed",
        "svg",
        "math",
    }
)

ALLOWED_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title"},
    "ol": {"start"},
    "code": {"class"},
}

ALLOWED_URL_SCHEMES: frozenset[str] = frozenset({"http", "https", "mailto"})

CODE_LANGUAGE_CLASS_RE = re.compile(r"^language-[a-z0-9][a-z0-9_+-]{0,30}$")


def markdown_byte_length(value: str | None) -> int:
    """Return the UTF-8 byte length of a Markdown value."""
    if not value:
        return 0
    return len(value.encode("utf-8"))


def is_markdown_oversized(value: str | None) -> bool:
    """Return True when a Markdown value exceeds the 100 KiB UTF-8 byte limit."""
    return markdown_byte_length(value) > MAX_MARKDOWN_BYTES


def validate_markdown_size(value: str | None) -> None:
    """Reject Markdown values larger than MAX_MARKDOWN_BYTES UTF-8 bytes."""
    if is_markdown_oversized(value):
        raise ValidationError(OVERSIZED_MARKDOWN_MESSAGE, code="markdown_too_large")


def _has_disallowed_url_chars(value: str) -> bool:
    """Reject control chars, leading/trailing whitespace, and literal/encoded backslashes."""
    if not value or value != value.strip():
        return True
    for candidate in (value, unquote(value)):
        for ch in candidate:
            code = ord(ch)
            if code <= 0x1F or code == 0x7F or ch == "\\":
                return True
    return False


def is_safe_root_relative_url(value: str) -> bool:
    """Allow root-relative /path URLs while rejecting protocol-relative and backslash forms."""
    if _has_disallowed_url_chars(value):
        return False
    if not value.startswith("/") or value.startswith("//"):
        return False
    if any(ch.isspace() for ch in value):
        return False
    parsed = urlsplit(value)
    return parsed.scheme == "" and parsed.netloc == ""


def is_safe_fragment_url(value: str) -> bool:
    """Allow same-page #fragment URLs without whitespace or control characters."""
    if _has_disallowed_url_chars(value):
        return False
    if not value.startswith("#"):
        return False
    return not any(ch.isspace() for ch in value)


def is_safe_http_url(value: str, *, allow_http: bool) -> bool:
    """Allow https:// (and optionally http://) absolute URLs with a non-empty host."""
    if _has_disallowed_url_chars(value):
        return False
    if any(ch.isspace() for ch in value):
        return False
    parsed = urlsplit(value)
    allowed = {"https", "http"} if allow_http else {"https"}
    return parsed.scheme.lower() in allowed and bool(parsed.netloc)


def is_safe_mailto_url(value: str) -> bool:
    """Allow mailto: URLs with a non-empty recipient path."""
    if _has_disallowed_url_chars(value):
        return False
    parsed = urlsplit(value)
    return parsed.scheme.lower() == "mailto" and bool(parsed.path.strip())


def is_safe_link_url(value: str) -> bool:
    """Validate an <a href> URL against the approved link policy."""
    return (
        is_safe_http_url(value, allow_http=True)
        or is_safe_mailto_url(value)
        or is_safe_root_relative_url(value)
        or is_safe_fragment_url(value)
    )


def is_safe_image_url(value: str) -> bool:
    """Validate an <img src> URL against the approved image policy (HTTPS or root-relative)."""
    return is_safe_http_url(value, allow_http=False) or is_safe_root_relative_url(value)


def _filter_relative_url(url: str) -> str | None:
    """Allow only safe root-relative paths or fragments; reject protocol-relative URLs."""
    if is_safe_root_relative_url(url) or is_safe_fragment_url(url):
        return url
    return None


def _filter_attribute(element: str, attribute: str, value: str) -> str | None:
    """Enforce per-tag URL schemes, strict code language classes, and numeric list starts."""
    if element == "a" and attribute == "href":
        return value if is_safe_link_url(value) else None

    if element == "a" and attribute == "rel":
        return "noopener noreferrer"

    if element == "img" and attribute == "src":
        return value if is_safe_image_url(value) else None

    if element == "img" and attribute == "loading":
        return "lazy"

    if element == "code" and attribute == "class":
        normalized = value.strip().lower()
        return normalized if CODE_LANGUAGE_CLASS_RE.fullmatch(normalized) else None

    if element == "ol" and attribute == "start":
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            start = int(stripped)
            if 1 <= start <= 10_000:
                return str(start)
        return None

    if attribute in {"alt", "title"}:
        return value

    return None


def _build_parser() -> MarkdownIt:
    return (
        MarkdownIt(
            "commonmark",
            {
                "html": False,
                "linkify": False,
                "typographer": False,
                "breaks": False,
                "maxNesting": MAX_NESTING,
            },
        )
        .enable("table")
        .enable("strikethrough")
    )


def _build_cleaner(tags: frozenset[str] = ALLOWED_TAGS) -> nh3.Cleaner:
    return nh3.Cleaner(
        tags=set(tags),
        clean_content_tags=set(CLEAN_CONTENT_TAGS),
        attributes={
            tag: set(attrs) for tag, attrs in ALLOWED_ATTRIBUTES.items() if tag in tags
        },
        attribute_filter=_filter_attribute,
        strip_comments=True,
        link_rel="noopener noreferrer",
        set_tag_attribute_values={"img": {"loading": "lazy"}} if "img" in tags else {},
        url_schemes=set(ALLOWED_URL_SCHEMES),
        url_relative=_filter_relative_url,
    )


_MARKDOWN_PARSER = _build_parser()
_HTML_CLEANER = _build_cleaner()


def _demote_h1_tokens(tokens) -> None:
    """Map H1 heading tokens to H2 before HTML rendering so page templates own H1."""
    for token in tokens:
        if token.type in {"heading_open", "heading_close"} and token.tag == "h1":
            token.tag = "h2"
        if token.children:
            _demote_h1_tokens(token.children)


def render_markdown(value: str | None) -> SafeString:
    """Render restricted Markdown to sanitized SafeString HTML.

    Only output sanitized by nh3 is marked safe. Oversized stored values render a
    safe generic fallback without exposing raw content or raising an error.
    """
    if not value or not value.strip():
        return mark_safe("")

    if is_markdown_oversized(value):
        return mark_safe(OVERSIZED_FALLBACK_HTML)

    env: dict = {}
    tokens = _MARKDOWN_PARSER.parse(value, env)
    _demote_h1_tokens(tokens)
    rendered_html = _MARKDOWN_PARSER.renderer.render(
        tokens, _MARKDOWN_PARSER.options, env
    )
    sanitized_html = _HTML_CLEANER.clean(rendered_html)
    return mark_safe(sanitized_html)


class WorkflowMarkdownMode(StrEnum):
    MARKDOWN = "markdown"
    IMAGE_COMPANION = "image_companion"


_WORKFLOW_HEADINGS = {
    WorkflowMarkdownMode.MARKDOWN: frozenset({"h4", "h5", "h6"}),
    WorkflowMarkdownMode.IMAGE_COMPANION: frozenset(),
}
_WORKFLOW_BASE_TAGS = ALLOWED_TAGS - {"img", "h2", "h3", "h4", "h5", "h6"}
_WORKFLOW_CLEANERS = {
    mode: _build_cleaner(_WORKFLOW_BASE_TAGS | headings)
    for mode, headings in _WORKFLOW_HEADINGS.items()
}
WORKFLOW_MARKDOWN_FALLBACK_HTML = "<p>This content is unavailable.</p>"


def _validate_workflow_tokens(
    tokens: list[Token], allowed_headings: frozenset[str]
) -> None:
    for token in tokens:
        if token.type == "image":
            raise ValidationError(
                "Use a separate image block to add an image.",
                code="workflow_markdown_image",
            )
        if token.type == "heading_open" and token.tag not in allowed_headings:
            message = (
                "Use only H4, H5, or H6 headings in a Markdown block."
                if allowed_headings
                else "Image companion Markdown cannot contain headings."
            )
            raise ValidationError(message, code="workflow_markdown_heading")
        if token.children:
            _validate_workflow_tokens(token.children, allowed_headings)


def _parse_workflow_markdown(
    value: str | None, mode: WorkflowMarkdownMode
) -> tuple[list[Token], dict]:
    try:
        validate_markdown_size(value)
    except UnicodeEncodeError as error:
        raise ValidationError(
            "Enter valid UTF-8 Markdown.", code="invalid_unicode"
        ) from error
    if not value or not value.strip():
        raise ValidationError("Enter Markdown content.", code="required")
    if "\x00" in value:
        raise ValidationError(
            "Markdown cannot contain null characters.", code="null_characters"
        )

    env: dict = {}
    tokens = _MARKDOWN_PARSER.parse(value, env)
    _validate_workflow_tokens(tokens, _WORKFLOW_HEADINGS[mode])
    return tokens, env


def validate_workflow_markdown(
    value: str | None, *, mode: WorkflowMarkdownMode | str
) -> None:
    """Validate the shared WorkflowBlock body against its authoring policy."""
    _parse_workflow_markdown(value, WorkflowMarkdownMode(mode))


def preview_workflow_markdown(
    value: str | None, *, mode: WorkflowMarkdownMode | str
) -> SafeString:
    """Render a preview or raise the same validation errors as authoring."""
    mode = WorkflowMarkdownMode(mode)
    tokens, env = _parse_workflow_markdown(value, mode)
    rendered_html = _MARKDOWN_PARSER.renderer.render(
        tokens, _MARKDOWN_PARSER.options, env
    )
    return mark_safe(_WORKFLOW_CLEANERS[mode].clean(rendered_html))


def render_workflow_markdown(
    value: str | None, *, mode: WorkflowMarkdownMode | str
) -> SafeString:
    """Render stored Workflow Markdown with a generic fallback for invalid content."""
    try:
        return preview_workflow_markdown(value, mode=mode)
    except ValidationError:
        return mark_safe(WORKFLOW_MARKDOWN_FALLBACK_HTML)


_BLOCK_TAGS = frozenset(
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
        "pre",
        "ul",
        "ol",
        "li",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
    }
)


class _PlainTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data):
        self.parts.append(data)


def render_markdown_plain_text(value: str | None) -> str:
    """Extract plain text with block separators from sanitized Markdown HTML."""
    if not value or not value.strip() or is_markdown_oversized(value):
        return ""
    extractor = _PlainTextExtractor()
    extractor.feed(render_markdown(value))
    extractor.close()
    return " ".join("".join(extractor.parts).split())
