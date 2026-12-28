import re
from datetime import date

import pytest

from .markdown import render_markdown
from .models import Project
from .project_reading import render_project_reading


@pytest.mark.django_db
def test_project_contents_matches_stable_heading_targets_and_preserves_media(client):
    source = (
        "# Same\n\n"
        "### **Same**\n\n"
        "## Same--2\n\n"
        "## !!!\n\n"
        "## &nbsp;\n\n"
        "## ![](/media/empty.png)\n\n"
        "> #### ![Diagram](/media/diagram.png) &amp; notes\n\n"
        "## \u65e5\u672c\u8a9e\n\n"
        '## <i id="main-content">Literal</i>\n\n'
        "[Local](/projects/) [Blocked](javascript:alert(1))\n\n"
        '```html\n<h2 id="fake">Example</h2>\n```'
    )
    project = Project.objects.create(
        title="Tracker",
        slug="reading-example",
        date_completed=date(2025, 6, 1),
        detail_description=source,
        image="project_images/local.png",
        link="/JSON_parser/",
        project_github="https://example.test/source",
        pypi_url="https://example.test/package",
        diagram_1_image="home/diagrams/application-architecture.png",
        diagram_1_label="Architecture",
        diagram_1_alt="Application architecture",
        diagram_2_image="home/diagrams/automated-verification.png",
        diagram_2_label="Verification",
        diagram_2_alt="Automated verification",
    )
    response = client.get(project.get_absolute_url())
    assert response.status_code == 200
    html = response.content.decode()
    assert 'aria-label="Project sections"' in html
    targets = [
        "same",
        "same--2",
        "same-2",
        "heading",
        "diagram-notes",
        "\u65e5\u672c\u8a9e",
        "i-idmain-contentliterali",
    ]
    for suffix in targets:
        anchor = f"project-section-{suffix}"
        assert html.count(f'href="#{anchor}"') == 2
        assert html.count(f'id="{anchor}" tabindex="-1"') == 1
    body = response.context["project_body"]
    assert re.sub(r' id="project-section-[^"]+" tabindex="-1"', "", body) == render_markdown(
        source
    )
    assert body == client.get(project.get_absolute_url()).context["project_body"]
    assert 'href="javascript:' not in html
    assert html.count('<main id="main-content"') == 1
    assert '<i id="main-content">' not in body
    assert '<h2 id="fake">' not in body
    assert '/media/project_images/local.png' in html
    assert '/JSON_parser/' in html
    assert 'https://example.test/source' in html
    assert 'https://example.test/package' in html
    assert "application-architecture.png" in html
    assert "automated-verification.png" in html
    assert "project-section-" not in render_markdown(source)


@pytest.mark.django_db
@pytest.mark.parametrize("description", ["", "A short introduction.", "## &nbsp;"])
def test_project_detail_omits_contents_without_labeled_headings(client, description):
    project = Project.objects.create(
        title="Short project",
        date_completed=date(2025, 6, 1),
        detail_description=description,
    )
    response = client.get(project.get_absolute_url())
    assert response.status_code == 200
    assert b"Project sections" not in response.content
    assert b"Jump to section" not in response.content
    assert b"reading-contents.js" not in response.content


def test_long_project_contents_keeps_every_repeated_heading():
    body, sections = render_project_reading("## Repeat\n\nParagraph.\n\n" * 100)
    assert len({section.anchor for section in sections}) == 100
    assert sections[-1].anchor == "project-section-repeat--100"
    assert body.count('tabindex="-1"') == 100
