"""Regression coverage for the Project link model/admin validation boundary."""

from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse

from .models import Project


VALID_LINKS = [
    "/",
    "/JSON_parser/",
    "/compression_demo/",
    "/projects/?q=two%20words#demo",
    "/caf%C3%A9/",
    "https://example.com/demo?x=1#section",
    "http://example.com:8080/demo",
    "HTTPS://example.com/demo",
    "/" + "a" * 199,
]

INVALID_LINKS = [
    "//example.com/demo",
    "///example.com",
    "/%2fexample.com",
    "/%252Fexample.com",
    "/\\example.com",
    "/%5cexample.com",
    "/%255Cexample.com",
    "/demo\\path",
    "/demo%5Cpath",
    "https://example.com/a%5cb",
    "https://example.com/a\\b",
    "javascript:alert(1)",
    "data:text/html,hi",
    "ftp://example.com/demo",
    "mailto:test@example.com",
    "file:///tmp/demo",
    "example.com/demo",
    "demo/path",
    "#fragment",
    "?query=only",
    "https:///demo",
    "https://",
    "https://[broken",
    "https://example.com:99999/demo",
    "https://example.com:abc/demo",
    "https://example.com\uff0fother",
    "/bad%",
    "/bad%ZZ",
    "/bad path",
    "/bad<path",
    " /JSON_parser/",
    "/JSON_parser/ ",
    "\t",
    " \n ",
    "\n/JSON_parser/",
    "/JSON_\tparser/",
    "/demo\r\n",
    "/demo\x00",
    "/demo\x7f",
    "/demo\u0085",
    "/demo%00",
    "/demo%09",
    "/demo%0D%0A",
    "/demo%7F",
    "/demo%C2%85",
    "/demo%250A",
    "https://example.com/%0a",
    "/" + "a" * 200,
]


def project_data(link):
    return {
        "title": "Synthetic project",
        "slug": "synthetic-project",
        "date_completed": "2025-01-01",
        "link": link,
        "project_github": "https://github.com/example/project",
        "pypi_url": "https://pypi.org/project/example/",
        "detail_description": "## Edited overview\n\nNew **Markdown**.",
        "seo_title": "Edited SEO title",
        "seo_description": "Edited SEO description",
        "_save": "Save",
    }


@pytest.fixture
def admin_user(db):
    # pytest-django's admin_client uses force_login(), so the user needs no password.
    return get_user_model().objects.create_superuser(username="admin", password=None)


@pytest.mark.django_db
@pytest.mark.parametrize("value", VALID_LINKS + ["", None])
def test_model_accepts_and_preserves_supported_links(value):
    project = Project(
        title="Synthetic", date_completed=date(2025, 1, 1), link=value
    )
    project.full_clean()
    assert project.link == value
    project.save()
    project.refresh_from_db()
    assert project.link == value


@pytest.mark.django_db
@pytest.mark.parametrize("value", INVALID_LINKS)
def test_model_rejects_unsafe_and_malformed_links(value):
    project = Project(
        title="Synthetic", date_completed=date(2025, 1, 1), link=value
    )
    with pytest.raises(ValidationError) as error:
        project.full_clean()
    assert "link" in error.value.error_dict


@pytest.mark.django_db
@pytest.mark.parametrize("value", VALID_LINKS + [""])
def test_admin_add_and_change_round_trip_supported_links(admin_client, value):
    add_url = reverse("admin:home_project_add")
    add_page = admin_client.get(add_url)
    field = add_page.context["adminform"].form.fields["link"]
    assert field.widget.input_type == "text"
    assert field.max_length == 200
    assert field.clean(value) == (value or None)

    data = project_data(value)
    response = admin_client.post(add_url, data)
    assert response.status_code == 302
    project = Project.objects.get(slug=data["slug"])
    assert project.link == (value or None)

    change_url = reverse("admin:home_project_change", args=[project.pk])
    change_page = admin_client.get(change_url)
    assert change_page.context["adminform"].form.fields["link"].widget.input_type == "text"
    assert change_page.context["adminform"].form.initial["link"] == (value or None)
    data["seo_title"] = "Second edit"
    response = admin_client.post(change_url, data)
    assert response.status_code == 302
    project.refresh_from_db()
    assert project.link == (value or None)
    assert project.seo_title == "Second edit"
    assert project.project_github == data["project_github"]
    assert project.pypi_url == data["pypi_url"]


@pytest.mark.django_db
@pytest.mark.parametrize("value", INVALID_LINKS)
def test_admin_add_and_change_reject_invalid_links_without_normalizing(admin_client, value):
    data = project_data(value)
    add_url = reverse("admin:home_project_add")
    response = admin_client.post(add_url, data)
    assert response.status_code == 200
    assert "link" in response.context["adminform"].form.errors
    assert not Project.objects.filter(slug=data["slug"]).exists()

    project = Project.objects.create(
        title=data["title"],
        slug=data["slug"],
        date_completed=date(2025, 1, 1),
        link="/JSON_parser/",
        detail_description="Original",
    )
    change_url = reverse("admin:home_project_change", args=[project.pk])
    response = admin_client.post(change_url, data)
    assert response.status_code == 200
    assert "link" in response.context["adminform"].form.errors
    project.refresh_from_db()
    assert project.link == "/JSON_parser/"
    assert project.detail_description == "Original"
    assert project.seo_title == ""


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("slug", "demo_path", "demo_heading"),
    [
        ("JSON-Parser", "/JSON_parser/", "Try the JSON Parser"),
        ("jv-compression-tool", "/compression_demo/", "JV Compression Tool"),
    ],
)
def test_staff_saves_markdown_and_seo_on_existing_legacy_demo(
    client, slug, demo_path, demo_heading
):
    project = Project.objects.create(
        title="Synthetic project",
        slug=slug,
        date_completed=date(2025, 1, 1),
        link=demo_path,
        detail_description="Original overview",
        project_github="https://github.com/example/project",
        pypi_url="https://pypi.org/project/example/",
    )
    user = get_user_model().objects.create_user(
        username="project-editor", is_staff=True, password="synthetic-only"
    )
    url = reverse("admin:home_project_change", args=[project.pk])
    client.force_login(user)
    data = project_data(demo_path)
    data["slug"] = slug

    assert client.post(url, data).status_code == 403
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="home", codename="change_project")
    )
    # A new request resolves permissions after granting change access.
    page = client.get(url)
    assert page.status_code == 200
    assert page.context["adminform"].form.initial["link"] == demo_path
    response = client.post(url, data)
    assert response.status_code == 302

    project.refresh_from_db()
    assert project.slug == slug
    assert project.link == demo_path
    for field in ("detail_description", "seo_title", "seo_description", "project_github", "pypi_url"):
        assert getattr(project, field) == data[field]

    public = Client()
    detail = public.get(project.get_absolute_url())
    assert detail.status_code == 200
    html = detail.content.decode()
    assert "<title>Edited SEO title</title>" in html
    assert 'content="Edited SEO description"' in html
    assert '<h2 id="project-section-edited-overview" tabindex="-1">Edited overview</h2>' in html
    assert "<strong>Markdown</strong>" in html
    assert f'href="{demo_path}"' in html
    demo = public.get(demo_path)
    assert demo.status_code == 200
    assert demo_heading in demo.content.decode()
    assert f'href="{project.get_absolute_url()}"' in demo.content.decode()


@pytest.mark.django_db(transaction=True)
def test_link_metadata_migration_preserves_all_project_values():
    old_target = [("home", "0020_seed_sitecontent")]
    new_target = [("home", "0021_alter_project_link")]
    try:
        executor = MigrationExecutor(connection)
        executor.migrate(old_target)
        OldProject = executor.loader.project_state(old_target).apps.get_model("home", "Project")
        for index, value in enumerate(
            ["/JSON_parser/", "/compression_demo/", "https://example.com/demo", "", None, "//legacy.example"]
        ):
            OldProject.objects.create(
                title="Legacy",
                slug=f"legacy-{index}",
                date_completed=date(2025, 1, 1),
                link=value,
                image="project_images/synthetic.png",
                detail_description="## Synthetic",
                seo_title="Old title",
                seo_description="Old description",
                project_github="https://github.com/example/project",
                pypi_url=None,
                list_summary="Summary",
                hero_text="Hero",
                skills="Python",
                is_featured=True,
            )
        before = list(OldProject.objects.order_by("pk").values())
        executor = MigrationExecutor(connection)
        executor.migrate(new_target)
        MigratedProject = executor.loader.project_state(new_target).apps.get_model("home", "Project")
        assert list(MigratedProject.objects.order_by("pk").values()) == before

        executor = MigrationExecutor(connection)
        executor.migrate(old_target)
        RevertedProject = executor.loader.project_state(old_target).apps.get_model("home", "Project")
        assert list(RevertedProject.objects.order_by("pk").values()) == before
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
