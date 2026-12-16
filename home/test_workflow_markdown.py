import pytest
from django.core.exceptions import ValidationError
from django.utils.safestring import SafeString

from . import markdown
from .models import WorkflowBlock


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("mode", "source", "expected_code"),
    [
        (
            "markdown",
            "![inline](https://example.invalid/a.png)",
            "workflow_markdown_image",
        ),
        ("markdown", "![ref][a]\n\n[a]: /media/a.png", "workflow_markdown_image"),
        (
            "markdown",
            "| a |\n| - |\n| ![ref][] |\n\n[ref]: /a.png",
            "workflow_markdown_image",
        ),
        ("image_companion", "[![a](/a.png)](/page/)", "workflow_markdown_image"),
        ("image_companion", "![ref]\n\n[ref]: /a.png", "workflow_markdown_image"),
        ("markdown", "## Disallowed", "workflow_markdown_heading"),
        ("markdown", "> ### Nested", "workflow_markdown_heading"),
        ("markdown", "Setext heading\n---", "workflow_markdown_heading"),
        ("image_companion", "###### Disallowed", "workflow_markdown_heading"),
        ("image_companion", "Setext heading\n===", "workflow_markdown_heading"),
        ("image_companion", "\u2003\t", "required"),
        pytest.param(
            "markdown", "é" * 51_201, "markdown_too_large", id="utf8-over-limit"
        ),
    ],
)
def test_save_and_preview_share_validation_and_stored_render_falls_back(
    mode, source, expected_code
):
    if mode == "markdown":
        block = WorkflowBlock(block_type="markdown", body_markdown=source)
    else:
        block = WorkflowBlock(
            block_type="image",
            image_layout="paired",
            body_markdown=source,
            image_key="workflow_images/uploads/synthetic.png",
            image_alt="Synthetic diagram",
        )
    with pytest.raises(ValidationError) as save:
        block.save()
    with pytest.raises(ValidationError) as preview:
        markdown.preview_workflow_markdown(source, mode=mode)
    model_error = save.value.error_dict["body_markdown"][0]
    assert model_error.code == preview.value.code == expected_code
    assert model_error.message == preview.value.message
    rendered = markdown.render_workflow_markdown(source, mode=mode)
    assert isinstance(rendered, SafeString)
    assert rendered == "<p>This content is unavailable.</p>"


@pytest.mark.parametrize("mode", ["markdown", "image_companion"])
def test_workflow_allows_literals_and_normal_markdown_but_disables_raw_html(mode):
    source = (
        "`![literal][ref]`\n\n"
        "```md\n# Literal heading\n![literal](/a.png)\n```\n\n"
        "    ## Indented heading\n\n"
        "[safe](/projects/) and **strong**\n\n"
        "- item\n\n| Header |\n| --- |\n| Cell |\n\n"
        '<img src="/raw.png"> <h2>Raw heading</h2>\n\n'
        "![undefined][missing]\n\n[ref]: /a.png"
    )
    rendered = markdown.preview_workflow_markdown(source, mode=mode)
    assert rendered == markdown.render_workflow_markdown(source, mode=mode)
    assert "<code>![literal][ref]</code>" in rendered
    assert "# Literal heading\n![literal](/a.png)" in rendered
    assert "## Indented heading" in rendered
    assert 'href="/projects/"' in rendered
    assert "<strong>strong</strong>" in rendered
    assert "<li>item</li>" in rendered
    assert "<td>Cell</td>" in rendered
    assert "&lt;img" in rendered
    assert "&lt;h2&gt;Raw heading&lt;/h2&gt;" in rendered
    assert "![undefined][missing]" in rendered
    assert "<img" not in rendered


def test_workflow_heading_allowlist_and_utf8_limit():
    rendered = markdown.preview_workflow_markdown(
        "#### A\n##### B\n###### C", mode="markdown"
    )
    for level, text in ((4, "A"), (5, "B"), (6, "C")):
        assert f"<h{level}>{text}</h{level}>" in rendered
    limit = "é" * (markdown.MAX_MARKDOWN_BYTES // 2)
    markdown.validate_workflow_markdown(limit, mode="markdown")
    with pytest.raises(ValidationError, match="UTF-8 bytes"):
        markdown.validate_workflow_markdown(limit + "x", mode="markdown")


def test_scoped_sanitizers_remove_images_and_restrict_headings(monkeypatch):
    def rendered_markup(*args):
        return '<h2>H2</h2><h4>H4</h4><img src="/a.png"><a href="/page/">Link</a>'

    monkeypatch.setattr(markdown._MARKDOWN_PARSER.renderer, "render", rendered_markup)
    ordinary = markdown.preview_workflow_markdown("Text", mode="markdown")
    companion = markdown.preview_workflow_markdown("Text", mode="image_companion")
    legacy = markdown.render_markdown("Text")
    assert "<h4>H4</h4>" in ordinary
    for result in (ordinary, companion):
        assert "<h2" not in result
        assert "<img" not in result
        assert 'href="/page/"' in result
    assert "<h4" not in companion
    assert "<h2>H2</h2>" in legacy
    assert 'src="/a.png"' in legacy


def test_legacy_renderer_still_demotes_h1_and_allows_reference_images():
    source = "# Legacy\n\n![Legacy image][a]\n\n[a]: /media/legacy.png"
    rendered = markdown.render_markdown(source)
    assert "<h2>Legacy</h2>" in rendered
    assert 'src="/media/legacy.png"' in rendered
    assert 'loading="lazy"' in rendered
