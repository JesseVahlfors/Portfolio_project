"""Security, formatting, Unicode size-limit, and persistence tests for Markdown rendering."""

from datetime import date
from html.parser import HTMLParser

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.safestring import SafeString

from home.markdown import (
    MAX_MARKDOWN_BYTES,
    OVERSIZED_FALLBACK_HTML,
    markdown_byte_length,
    render_markdown,
    render_markdown_plain_text,
    validate_markdown_size,
)
from home.models import Profile, Project


class _TagCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def test_raw_html_is_escaped_and_never_rendered_as_active_markup():
    payload = (
        '<script>alert("xss")</script>\n\n'
        '<img src="x" onerror="alert(1)">\n\n'
        '<svg onload="alert(2)"><a href="javascript:alert(3)">x</a></svg>\n\n'
        '<math><mi>x</mi></math>\n\n'
        '<iframe src="https://evil.example"></iframe>\n\n'
        '<style>body { display: none; }</style>\n\n'
        '<div class="evil" style="color:red">block</div>\n\n'
        "<!-- secret comment -->"
    )
    rendered = render_markdown(payload)
    assert isinstance(rendered, SafeString)
    collector = _TagCollector()
    collector.feed(rendered)
    assert {tag for tag, _ in collector.tags} == {"p"}
    assert all(attrs == {} for _, attrs in collector.tags)
    assert "<!--" not in rendered
    assert '&lt;script&gt;alert("xss")&lt;/script&gt;' in rendered


@pytest.mark.parametrize(
    "payload",
    [
        "[click](javascript:alert(1))",
        "[click](JaVaScRiPt:alert(1))",
        "[click](&#x6a;avascript:alert(1))",
        "[click](&#106;avascript:alert(1))",
        "[click](java\tscript:alert(1))",
        "[click](vbscript:msgbox(1))",
        "[click](data:text/html,<script>alert(1)</script>)",
        "[click](file:///etc/passwd)",
        "[click](//evil.example/phish)",
        "[click](/\\evil.example/phish)",
        "[click](/%5Cevil.example/phish)",
        "[click](relative/path.html)",
    ],
)
def test_disallowed_and_obfuscated_link_schemes_are_rejected(payload):
    rendered = render_markdown(payload)
    assert "href=" not in rendered.lower()


@pytest.mark.parametrize(
    "payload",
    [
        "![img](http://insecure.example/a.png)",
        "![img](data:image/png;base64,iVBORw0KGgo=)",
        "![img](javascript:alert(1))",
        "![img](mailto:owner@example.invalid)",
        "![img](#section)",
        "![img](//evil.example/a.png)",
        "![img](/\\evil.example/a.png)",
        "![img](/%5Cevil.example/a.png)",
        "![img](relative/image.png)",
    ],
)
def test_disallowed_image_urls_strip_src(payload):
    rendered = render_markdown(payload)
    assert "src=" not in rendered.lower()


def test_allowed_links_and_images_apply_expected_security_attributes():
    source = (
        '[HTTPS](https://example.com/docs "Docs") '
        "[HTTP](http://example.com) "
        "[Mail](mailto:dev@example.invalid) "
        "[Internal](/JSON_parser/) "
        "[Anchor](#about)\n\n"
        '![Remote](https://cdn.example.com/pic.png "Caption") '
        "![Local](/media/project_images/demo.png)"
    )
    rendered = render_markdown(source)
    assert '<a href="https://example.com/docs" title="Docs" rel="noopener noreferrer">HTTPS</a>' in rendered
    assert '<a href="http://example.com" rel="noopener noreferrer">HTTP</a>' in rendered
    assert '<a href="mailto:dev@example.invalid" rel="noopener noreferrer">Mail</a>' in rendered
    assert '<a href="/JSON_parser/" rel="noopener noreferrer">Internal</a>' in rendered
    assert '<a href="#about" rel="noopener noreferrer">Anchor</a>' in rendered
    assert "target=" not in rendered
    assert (
        '<img src="https://cdn.example.com/pic.png" alt="Remote" title="Caption" loading="lazy">'
        in rendered
    )
    assert '<img src="/media/project_images/demo.png" alt="Local" loading="lazy">' in rendered


def test_h1_is_mapped_to_h2_and_h2_to_h6_are_preserved():
    source = "# Main\n\n## Two\n\n### Three\n\n#### Four\n\n##### Five\n\n###### Six"
    rendered = render_markdown(source)
    assert "<h1" not in rendered
    assert "</h1>" not in rendered
    assert "<h2>Main</h2>" in rendered
    assert "<h2>Two</h2>" in rendered
    assert "<h3>Three</h3>" in rendered
    assert "<h4>Four</h4>" in rendered
    assert "<h5>Five</h5>" in rendered
    assert "<h6>Six</h6>" in rendered


def test_supported_formatting_tables_code_classes_and_disabled_extensions():
    source = (
        "Paragraph with **bold**, *italic*, ~~strike~~, `inline <code/>`, "
        "plain https://example.com, \"straight\" -- quotes, and hard\\\nbreak.\n\n"
        "> Quoted text\n\n"
        "- bullet one\n"
        "  - nested bullet\n\n"
        "3. third item\n"
        "4. fourth item\n\n"
        "---\n\n"
        "```Python\n"
        "if a < b and c > d:\n"
        "    print('&amp;')\n"
        "```\n\n"
        "```bad;class\n"
        "noop()\n"
        "```\n\n"
        "| Col A | Col B |\n"
        "| :--- | ---: |\n"
        "| 1 | 2 |\n"
    )
    rendered = render_markdown(source)
    assert "<strong>bold</strong>" in rendered
    assert "<em>italic</em>" in rendered
    assert "<s>strike</s>" in rendered
    assert "<code>inline &lt;code/&gt;</code>" in rendered
    # Linkification and typographer substitutions remain disabled.
    assert 'href="https://example.com"' not in rendered
    assert "“" not in rendered
    assert "—" not in rendered
    assert "<br>" in rendered
    assert "<blockquote>" in rendered
    assert "<ul>" in rendered and "<li>nested bullet</li>" in rendered
    assert '<ol start="3">' in rendered
    assert "<hr>" in rendered
    assert '<pre><code class="language-python">' in rendered
    assert "if a &lt; b and c &gt; d:" in rendered
    assert 'class="language-bad;class"' not in rendered
    assert "<table>" in rendered and "<thead>" in rendered and "<tbody>" in rendered
    # Inline CSS alignment from GFM tables must be stripped.
    assert "style=" not in rendered


def test_entities_backslash_escapes_and_malformed_deep_nesting():
    source = (
        "Copyright &copy; &amp; \\*literal\\* and [unclosed(link\n\n"
        + ("> " * 40)
        + "deeply nested quote"
    )
    rendered = render_markdown(source)
    assert "©" in rendered
    assert "&amp;" in rendered
    assert "*literal*" in rendered
    assert "<em>literal</em>" not in rendered
    assert rendered.count("<blockquote>") <= 20


def test_exact_and_over_limit_utf8_byte_boundaries_with_multibyte_unicode():
    # Exact 102,400 bytes with 4-byte emoji characters (25,600 chars == 102,400 UTF-8 bytes).
    exact_unicode = "🚀" * (MAX_MARKDOWN_BYTES // 4)
    assert len(exact_unicode) == 25_600
    assert markdown_byte_length(exact_unicode) == MAX_MARKDOWN_BYTES
    validate_markdown_size(exact_unicode)
    rendered_exact = render_markdown(exact_unicode)
    assert rendered_exact != OVERSIZED_FALLBACK_HTML
    assert "🚀" in rendered_exact

    # 102,401 bytes (25,600 emoji + 1 ASCII byte): fewer chars than 102,400, but over byte budget.
    over_unicode = exact_unicode + "a"
    assert markdown_byte_length(over_unicode) == MAX_MARKDOWN_BYTES + 1
    with pytest.raises(ValidationError) as exc_info:
        validate_markdown_size(over_unicode)
    assert exc_info.value.code == "markdown_too_large"

    # Stored oversized value renders safe generic fallback with no raw content.
    over_with_secret = ("é" * (MAX_MARKDOWN_BYTES // 2)) + "SECRET_SHOULD_NOT_APPEAR"
    fallback = render_markdown(over_with_secret)
    assert fallback == OVERSIZED_FALLBACK_HTML
    assert "SECRET_SHOULD_NOT_APPEAR" not in fallback
    assert render_markdown_plain_text(over_with_secret) == ""


@pytest.mark.django_db
def test_models_clean_rejects_oversized_markdown_and_repeated_saves_are_idempotent():
    markdown_source = (
        "## Overview\n\n"
        "> Quoted **line** & more\n\n"
        "```python\n"
        "assert 1 < 2 and 3 > 2\n"
        "print('<div>literal</div>')\n"
        "```"
    )
    profile = Profile.objects.create(
        name="Tester", email="tester@example.invalid", bio=markdown_source
    )
    project = Project.objects.create(
        title="Markdown Project",
        date_completed=date(2025, 6, 1),
        detail_description=markdown_source,
    )

    for _ in range(3):
        profile.save()
        project.save()
        profile.refresh_from_db()
        project.refresh_from_db()
        assert profile.bio == markdown_source
        assert project.detail_description == markdown_source

    over_unicode = ("ä" * (MAX_MARKDOWN_BYTES // 2)) + "!"
    profile.bio = over_unicode
    with pytest.raises(ValidationError) as profile_err:
        profile.clean()
    assert "bio" in profile_err.value.error_dict

    project.detail_description = over_unicode
    with pytest.raises(ValidationError) as project_err:
        project.clean()
    assert "detail_description" in project_err.value.error_dict


@pytest.mark.django_db
def test_public_pages_render_safe_markdown_and_oversized_stored_fallback(client):
    Profile.objects.create(
        name="Portfolio Owner",
        email="owner@example.invalid",
        bio="# Heading\n\nHello **world** <script>alert(1)</script> [demo](/JSON_parser/)",
    )
    project = Project.objects.create(
        title="Safe Markdown Demo",
        slug="safe-markdown-demo",
        date_completed=date(2025, 6, 1),
        is_featured=True,
        detail_description="## Summary\n\nBuilt with **Django** & [docs](https://example.com).",
    )

    home_resp = client.get(reverse("home/main_page"))
    assert home_resp.status_code == 200
    home_html = home_resp.content.decode("utf-8")
    assert "<h2>Heading</h2>" in home_html
    assert "<script>alert(1)</script>" not in home_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in home_html
    assert '<a href="/JSON_parser/" rel="noopener noreferrer">demo</a>' in home_html

    detail_resp = client.get(project.get_absolute_url())
    assert detail_resp.status_code == 200
    detail_html = detail_resp.content.decode("utf-8")
    assert '<h2 id="project-section-summary" tabindex="-1">Summary</h2>' in detail_html
    assert "<strong>Django</strong>" in detail_html
    # Interim meta description uses safe rendered text, not raw Markdown syntax.
    assert "**Django**" not in detail_resp.context["meta_description"]
    assert "https://example.com" not in detail_resp.context["meta_description"]
    assert "Built with Django & docs." in detail_resp.context["meta_description"]

    # Oversized stored value must not fail the page or leak raw content.
    oversized = "x" * (MAX_MARKDOWN_BYTES + 10) + "LEAK_MARKER"
    Project.objects.filter(pk=project.pk).update(detail_description=oversized)
    over_resp = client.get(project.get_absolute_url())
    assert over_resp.status_code == 200
    over_html = over_resp.content.decode("utf-8")
    assert OVERSIZED_FALLBACK_HTML in over_html
    assert "LEAK_MARKER" not in over_html
    assert "Project sections" not in over_html
    assert over_resp.context["meta_description"] == project.title
