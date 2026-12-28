"""Tests for M2-T02 editorial content models, validation, admin, and migrations."""

from datetime import date
from unittest.mock import patch

import pytest
from django.contrib.admin.sites import site as admin_site
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse

from home.admin import ProfileAdmin, ProjectAdmin, SiteContentAdmin
from home.models import (
    DEFAULT_HOME_ABOUT_HEADING,
    DEFAULT_HOME_CONTACT_HEADING,
    DEFAULT_HOME_CONTACT_INTRO,
    DEFAULT_HOME_PROJECTS_HEADING,
    DEFAULT_HOME_PROJECTS_INTRO,
    DEFAULT_HOME_SEO_TITLE,
    DEFAULT_PROFESSIONAL_ROLE,
    DEFAULT_PROJECTS_HEADING,
    DEFAULT_PROJECTS_INTRO,
    DEFAULT_PROJECTS_SEO_TITLE,
    DEFAULT_SEO_DESCRIPTION,
    Profile,
    Project,
    SiteContent,
)

User = get_user_model()


def _make_staff_user(username: str, model, codenames: list[str]):
    user = User.objects.create_user(
        username=username, password="test-password-123", is_staff=True
    )
    ct = ContentType.objects.get_for_model(model)
    perms = Permission.objects.filter(content_type=ct, codename__in=codenames)
    user.user_permissions.set(perms)
    return user


@pytest.mark.django_db
def test_sitecontent_seeded_defaults_and_singleton_enforcement():
    assert SiteContent.objects.count() == 1
    content = SiteContent.objects.get(pk=SiteContent.SINGLETON_PK)

    assert content.home_about_heading == DEFAULT_HOME_ABOUT_HEADING
    assert content.home_projects_heading == DEFAULT_HOME_PROJECTS_HEADING
    assert content.home_projects_intro == DEFAULT_HOME_PROJECTS_INTRO
    assert content.home_contact_heading == DEFAULT_HOME_CONTACT_HEADING
    assert content.home_contact_intro == DEFAULT_HOME_CONTACT_INTRO
    assert content.projects_heading == DEFAULT_PROJECTS_HEADING
    assert content.projects_intro == DEFAULT_PROJECTS_INTRO
    assert content.default_seo_description == DEFAULT_SEO_DESCRIPTION
    assert content.home_seo_title == ""
    assert content.home_seo_description == ""
    assert content.projects_seo_title == ""
    assert content.projects_seo_description == ""

    # Second row with default PK fails PK uniqueness at DB level.
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            SiteContent.objects.create()

    # Non-1 PK fails DB CheckConstraint.
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            SiteContent.objects.create(pk=2)

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO home_sitecontent "
                    "(id, home_about_heading, home_projects_heading, home_projects_intro, "
                    "home_contact_heading, home_contact_intro, projects_heading, "
                    "projects_intro, default_seo_description, home_seo_title, "
                    "home_seo_description, projects_seo_title, projects_seo_description) "
                    "VALUES (2, 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', '', '', '', '')"
                )

    with pytest.raises(ValidationError):
        SiteContent(pk=2).full_clean()


@pytest.mark.django_db
def test_sitecontent_get_content_returns_existing_row_and_falls_back_without_writes():
    SiteContent.objects.filter(pk=SiteContent.SINGLETON_PK).update(
        home_about_heading="CUSTOM ABOUT"
    )
    existing = SiteContent.get_content()
    assert existing._state.adding is False
    assert existing.pk == SiteContent.SINGLETON_PK
    assert existing.home_about_heading == "CUSTOM ABOUT"

    SiteContent.objects.all().delete()
    assert SiteContent.objects.count() == 0

    fallback = SiteContent.get_content()
    assert fallback._state.adding is True
    assert SiteContent.objects.count() == 0
    assert fallback.home_about_heading == DEFAULT_HOME_ABOUT_HEADING
    assert fallback.home_projects_heading == DEFAULT_HOME_PROJECTS_HEADING
    assert fallback.home_projects_intro == DEFAULT_HOME_PROJECTS_INTRO
    assert fallback.home_contact_heading == DEFAULT_HOME_CONTACT_HEADING
    assert fallback.home_contact_intro == DEFAULT_HOME_CONTACT_INTRO
    assert fallback.projects_heading == DEFAULT_PROJECTS_HEADING
    assert fallback.projects_intro == DEFAULT_PROJECTS_INTRO
    assert fallback.default_seo_description == DEFAULT_SEO_DESCRIPTION
    assert fallback.effective_home_seo_title == DEFAULT_HOME_SEO_TITLE
    assert fallback.effective_home_seo_description == DEFAULT_SEO_DESCRIPTION
    assert fallback.effective_projects_seo_title == DEFAULT_PROJECTS_SEO_TITLE
    assert fallback.effective_projects_seo_description == DEFAULT_SEO_DESCRIPTION


@pytest.mark.django_db
def test_profile_remains_non_singleton():
    p1 = Profile.objects.create(name="First", email="first@example.invalid", bio="Bio 1")
    p2 = Profile.objects.create(name="Second", email="second@example.invalid", bio="Bio 2")
    assert p1.pk != p2.pk
    assert Profile.objects.count() == 2


@pytest.mark.django_db
def test_editorial_field_lengths_nullability_whitespace_and_fallbacks():
    expected_lengths = [
        (Profile, "professional_role", 100),
        (Profile, "hero_headline", 150),
        (SiteContent, "home_about_heading", 80),
        (SiteContent, "home_projects_heading", 80),
        (SiteContent, "home_projects_intro", 500),
        (SiteContent, "home_contact_heading", 80),
        (SiteContent, "home_contact_intro", 500),
        (SiteContent, "projects_heading", 80),
        (SiteContent, "projects_intro", 500),
        (SiteContent, "default_seo_description", 160),
        (SiteContent, "home_seo_title", 120),
        (SiteContent, "home_seo_description", 160),
        (SiteContent, "projects_seo_title", 120),
        (SiteContent, "projects_seo_description", 160),
        (Project, "seo_title", 120),
        (Project, "seo_description", 160),
    ]
    for model, field_name, max_length in expected_lengths:
        field = model._meta.get_field(field_name)
        assert field.max_length == max_length
        assert field.null is False

    # Outer whitespace normalization on clean + save, including exact max length after trim.
    profile = Profile(
        name="Jesse",
        email="jesse@example.invalid",
        bio="Bio",
        professional_role="  " + ("R" * 100) + "  ",
        hero_headline="   ",
    )
    profile.full_clean()
    assert profile.professional_role == "R" * 100
    assert profile.hero_headline == ""
    assert profile.effective_professional_role == "R" * 100

    # Whitespace-only professional_role normalizes to blank and falls back.
    profile.professional_role = "   \t\n  "
    profile.full_clean()
    profile.save()
    profile.refresh_from_db()
    assert profile.professional_role == ""
    assert profile.effective_professional_role == DEFAULT_PROFESSIONAL_ROLE

    # Over-limit fails validation.
    profile.professional_role = "R" * 101
    with pytest.raises(ValidationError) as exc:
        profile.full_clean()
    assert "professional_role" in exc.value.error_dict

    # Required SiteContent fields reject whitespace-only values.
    content = SiteContent.objects.get(pk=SiteContent.SINGLETON_PK)
    for required_field in (
        "home_about_heading",
        "home_projects_heading",
        "home_projects_intro",
        "home_contact_heading",
        "home_contact_intro",
        "projects_heading",
        "projects_intro",
        "default_seo_description",
    ):
        original = getattr(content, required_field)
        setattr(content, required_field, "   ")
        with pytest.raises(ValidationError) as exc:
            content.full_clean()
        assert required_field in exc.value.error_dict
        setattr(content, required_field, original)

    # Optional SiteContent SEO overrides normalize whitespace and resolve fallbacks.
    content.default_seo_description = "  Custom default description.  "
    content.home_seo_title = "   "
    content.home_seo_description = "  " + ("D" * 160) + "  "
    content.projects_seo_title = "  Custom Projects  "
    content.projects_seo_description = "   "
    content.full_clean()
    content.save()
    content.refresh_from_db()

    assert content.default_seo_description == "Custom default description."
    assert content.home_seo_title == ""
    assert content.effective_home_seo_title == DEFAULT_HOME_SEO_TITLE
    assert content.effective_home_seo_description == "D" * 160
    assert content.effective_projects_seo_title == "Custom Projects"
    assert content.projects_seo_description == ""
    assert content.effective_projects_seo_description == "Custom default description."

    # Project SEO fields normalize whitespace and preserve legacy relative URLs/slugs on save.
    project = Project.objects.create(
        title="JSON Parser",
        slug="JSON-Parser",
        date_completed=date(2025, 1, 1),
        link="/JSON_parser/",
        seo_title="  Custom Project Title  ",
        seo_description="   ",
    )
    project.refresh_from_db()
    assert project.seo_title == "Custom Project Title"
    assert project.seo_description == ""
    assert project.slug == "JSON-Parser"
    assert project.link == "/JSON_parser/"

    clean_project = Project(
        title="Clean Project",
        date_completed=date(2025, 1, 2),
        link="https://example.com/demo",
        seo_title="  " + ("T" * 120) + "  ",
        seo_description="  " + ("D" * 160) + "  ",
    )
    clean_project.full_clean()
    assert clean_project.seo_title == "T" * 120
    assert clean_project.seo_description == "D" * 160


@pytest.mark.django_db
def test_admin_groupings_and_sitecontent_restrictions(admin_client):
    profile_admin = admin_site._registry[Profile]
    assert isinstance(profile_admin, ProfileAdmin)
    assert [name for name, _ in profile_admin.fieldsets] == [
        "Identity",
        "Homepage hero",
        "About me",
        "Contact & social",
    ]
    assert "rendered_markdown_preview" in profile_admin.fieldsets[2][1]["fields"]

    site_admin = admin_site._registry[SiteContent]
    assert isinstance(site_admin, SiteContentAdmin)
    assert [name for name, _ in site_admin.fieldsets] == [
        "Homepage sections",
        "Projects listing page",
        "SEO",
    ]
    assert site_admin.actions is None

    project_admin = admin_site._registry[Project]
    assert isinstance(project_admin, ProjectAdmin)
    assert [name for name, _ in project_admin.fieldsets] == [
        "Basic information",
        "Project card",
        "Project detail",
        "Diagram 1",
        "Diagram 2",
        "External links",
        "SEO",
    ]
    assert project_admin.list_display == ("title", "date_completed", "is_featured")
    assert project_admin.list_editable == ("is_featured",)
    assert project_admin.list_filter == ("is_featured", "date_completed")
    assert project_admin.search_fields == ("title",)

    # Superuser cannot add or delete SiteContent via admin, even via bulk action.
    changelist_url = reverse("admin:home_sitecontent_changelist")
    add_url = reverse("admin:home_sitecontent_add")
    change_url = reverse("admin:home_sitecontent_change", args=[SiteContent.SINGLETON_PK])
    delete_url = reverse("admin:home_sitecontent_delete", args=[SiteContent.SINGLETON_PK])

    assert admin_client.get(changelist_url).status_code == 200
    assert admin_client.get(add_url).status_code == 403
    assert admin_client.post(add_url, data={}).status_code == 403
    assert admin_client.get(delete_url).status_code == 403
    assert admin_client.post(delete_url, data={"post": "yes"}).status_code == 403

    bulk_resp = admin_client.post(
        changelist_url,
        data={
            "action": "delete_selected",
            "_selected_action": [str(SiteContent.SINGLETON_PK)],
        },
    )
    assert bulk_resp.status_code in (200, 302, 403)
    assert SiteContent.objects.filter(pk=SiteContent.SINGLETON_PK).exists()

    # Superuser can change SiteContent via admin.
    change_get = admin_client.get(change_url)
    assert change_get.status_code == 200
    update_resp = admin_client.post(
        change_url,
        data={
            "home_about_heading": "  ABOUT JESSE  ",
            "home_projects_heading": DEFAULT_HOME_PROJECTS_HEADING,
            "home_projects_intro": DEFAULT_HOME_PROJECTS_INTRO,
            "home_contact_heading": DEFAULT_HOME_CONTACT_HEADING,
            "home_contact_intro": DEFAULT_HOME_CONTACT_INTRO,
            "projects_heading": DEFAULT_PROJECTS_HEADING,
            "projects_intro": DEFAULT_PROJECTS_INTRO,
            "default_seo_description": DEFAULT_SEO_DESCRIPTION,
            "home_seo_title": "   ",
            "home_seo_description": "",
            "projects_seo_title": "",
            "projects_seo_description": "",
        },
    )
    assert update_resp.status_code == 302
    content = SiteContent.objects.get(pk=SiteContent.SINGLETON_PK)
    assert content.home_about_heading == "ABOUT JESSE"
    assert content.home_seo_title == ""

    # Staff without change_sitecontent permission is denied.
    no_perm_staff = _make_staff_user("sitecontent_none", SiteContent, [])
    no_perm_client = Client()
    no_perm_client.force_login(no_perm_staff)
    assert no_perm_client.get(change_url).status_code == 403

    # Non-superuser staff with change_sitecontent can edit, but add/delete grants still get 403.
    editor_staff = _make_staff_user(
        "sitecontent_editor",
        SiteContent,
        ["add_sitecontent", "change_sitecontent", "delete_sitecontent"],
    )
    editor_client = Client()
    editor_client.force_login(editor_staff)
    assert editor_client.get(change_url).status_code == 200
    editor_post = editor_client.post(
        change_url,
        data={
            "home_about_heading": "ABOUT BY STAFF",
            "home_projects_heading": DEFAULT_HOME_PROJECTS_HEADING,
            "home_projects_intro": DEFAULT_HOME_PROJECTS_INTRO,
            "home_contact_heading": DEFAULT_HOME_CONTACT_HEADING,
            "home_contact_intro": DEFAULT_HOME_CONTACT_INTRO,
            "projects_heading": DEFAULT_PROJECTS_HEADING,
            "projects_intro": DEFAULT_PROJECTS_INTRO,
            "default_seo_description": DEFAULT_SEO_DESCRIPTION,
            "home_seo_title": "",
            "home_seo_description": "",
            "projects_seo_title": "",
            "projects_seo_description": "",
        },
    )
    assert editor_post.status_code == 302
    assert SiteContent.objects.get(pk=SiteContent.SINGLETON_PK).home_about_heading == "ABOUT BY STAFF"
    assert editor_client.get(add_url).status_code == 403
    assert editor_client.post(add_url, data={}).status_code == 403
    assert editor_client.get(delete_url).status_code == 403
    assert editor_client.post(delete_url, data={"post": "yes"}).status_code == 403

    # Missing row is NOT recreated on admin GET.
    SiteContent.objects.all().delete()
    assert SiteContent.objects.count() == 0
    missing_list_resp = admin_client.get(changelist_url)
    assert missing_list_resp.status_code == 200
    assert SiteContent.objects.count() == 0


@pytest.mark.django_db
def test_rendered_admin_forms_have_no_unescaped_title_tags_and_preserve_controls(
    admin_client,
):
    profile = Profile.objects.create(
        name="Jesse", email="jesse@example.invalid", bio="Bio"
    )
    project = Project.objects.create(
        title="Rendered Project", date_completed=date(2025, 3, 1)
    )

    urls_and_expected_ids = [
        (
            reverse("admin:home_sitecontent_change", args=[SiteContent.SINGLETON_PK]),
            [
                "id_home_seo_title",
                "id_home_seo_description",
                "id_projects_seo_title",
                "id_projects_seo_description",
                'class="vLargeTextField"',
                'rows="3"',
            ],
        ),
        (
            reverse("admin:home_project_add"),
            [
                "id_seo_title",
                "id_seo_description",
                'class="vLargeTextField"',
                'data-markdown-preview-output="detail_description"',
            ],
        ),
        (
            reverse("admin:home_project_change", args=[project.pk]),
            [
                "id_seo_title",
                "id_seo_description",
                'class="vLargeTextField"',
                'data-markdown-preview-output="detail_description"',
            ],
        ),
        (
            reverse("admin:home_profile_add"),
            [
                "id_professional_role",
                "id_hero_headline",
                'data-markdown-preview-output="bio"',
            ],
        ),
        (
            reverse("admin:home_profile_change", args=[profile.pk]),
            [
                "id_professional_role",
                "id_hero_headline",
                'data-markdown-preview-output="bio"',
            ],
        ),
    ]

    for url, expected_markers in urls_and_expected_ids:
        response = admin_client.get(url)
        assert response.status_code == 200
        html = response.content.decode("utf-8")
        assert "<body" in html
        body_html = html.split("<body", 1)[1]
        assert "<title" not in body_html.lower()
        assert '<div class="submit-row">' in body_html
        assert 'name="_save"' in body_html
        for marker in expected_markers:
            assert marker in body_html


@pytest.mark.django_db(transaction=True)
def test_postgres_migration_from_0018_preserves_synthetic_records_without_hooks():
    executor = MigrationExecutor(connection)
    migrate_from = [("home", "0018_alter_profile_bio_alter_project_detail_description")]
    migrate_to = [("home", "0020_seed_sitecontent")]

    try:
        executor.migrate(migrate_from)
        old_apps = executor.loader.project_state(migrate_from).apps
        OldProfile = old_apps.get_model("home", "Profile")
        OldProject = old_apps.get_model("home", "Project")

        profile = OldProfile.objects.create(
            name="Jesse Vahlfors",
            profile_image="profile_images/uploads/existing-avatar.jpg",
            bio="<p>Legacy <strong>HTML</strong> bio</p>\n\n## Markdown Heading",
            introduction="Hero intro text",
            about_me_intro="About section intro",
            skills="Python, Django, PostgreSQL",
            email="jesse@example.invalid",
            phone=None,
            linkedin="https://linkedin.com/in/example",
            github="",
        )
        project = OldProject.objects.create(
            title="JSON Parser",
            slug="JSON-Parser",
            date_completed=date(2025, 2, 14),
            is_featured=True,
            list_summary="Short card summary",
            image="project_images/json-thumb.png",
            hero_text="Parse JSON safely",
            detail_description="## Overview\n\nSupports **strict** parsing.",
            skills="Python, Django",
            link="/JSON_parser/",
            project_github="https://github.com/example/json-parser",
            pypi_url=None,
        )

        executor = MigrationExecutor(connection)
        with (
            patch.object(
                Profile, "save", side_effect=AssertionError("unexpected Profile.save")
            ),
            patch.object(
                Project, "save", side_effect=AssertionError("unexpected Project.save")
            ),
            patch.object(
                default_storage,
                "save",
                side_effect=AssertionError("unexpected storage.save"),
            ),
            patch.object(
                default_storage,
                "delete",
                side_effect=AssertionError("unexpected storage.delete"),
            ),
            patch.object(
                default_storage,
                "open",
                side_effect=AssertionError("unexpected storage.open"),
            ),
            patch(
                "home.validators.Image.open",
                side_effect=AssertionError("unexpected Pillow decode"),
            ),
        ):
            executor.migrate(migrate_to)

        migrated_profile = Profile.objects.get(pk=profile.pk)
        assert migrated_profile.name == "Jesse Vahlfors"
        assert (
            migrated_profile.profile_image.name
            == "profile_images/uploads/existing-avatar.jpg"
        )
        assert (
            migrated_profile.bio
            == "<p>Legacy <strong>HTML</strong> bio</p>\n\n## Markdown Heading"
        )
        assert migrated_profile.introduction == "Hero intro text"
        assert migrated_profile.about_me_intro == "About section intro"
        assert migrated_profile.skills == "Python, Django, PostgreSQL"
        assert migrated_profile.email == "jesse@example.invalid"
        assert migrated_profile.phone is None
        assert migrated_profile.linkedin == "https://linkedin.com/in/example"
        assert migrated_profile.github == ""
        assert migrated_profile.professional_role == DEFAULT_PROFESSIONAL_ROLE
        assert migrated_profile.hero_headline == ""

        migrated_apps = executor.loader.project_state(migrate_to).apps
        MigratedProject = migrated_apps.get_model("home", "Project")
        migrated_project = MigratedProject.objects.get(pk=project.pk)
        assert migrated_project.title == "JSON Parser"
        assert migrated_project.slug == "JSON-Parser"
        assert migrated_project.date_completed == date(2025, 2, 14)
        assert migrated_project.is_featured is True
        assert migrated_project.list_summary == "Short card summary"
        assert migrated_project.image.name == "project_images/json-thumb.png"
        assert migrated_project.hero_text == "Parse JSON safely"
        assert (
            migrated_project.detail_description
            == "## Overview\n\nSupports **strict** parsing."
        )
        assert migrated_project.skills == "Python, Django"
        assert migrated_project.link == "/JSON_parser/"
        assert (
            migrated_project.project_github
            == "https://github.com/example/json-parser"
        )
        assert migrated_project.pypi_url is None
        assert migrated_project.seo_title == ""
        assert migrated_project.seo_description == ""

        MigratedSiteContent = migrated_apps.get_model("home", "SiteContent")
        seeded = MigratedSiteContent.objects.get(pk=SiteContent.SINGLETON_PK)
        assert seeded.home_about_heading == DEFAULT_HOME_ABOUT_HEADING
        assert seeded.home_contact_intro == DEFAULT_HOME_CONTACT_INTRO
        assert seeded.projects_intro == DEFAULT_PROJECTS_INTRO
        assert seeded.default_seo_description == DEFAULT_SEO_DESCRIPTION

        # Verify reverse migration cleanly removes new fields/table while preserving 0018 rows.
        executor = MigrationExecutor(connection)
        executor.migrate(migrate_from)
        reverted_apps = executor.loader.project_state(migrate_from).apps
        RevertedProfile = reverted_apps.get_model("home", "Profile")
        RevertedProject = reverted_apps.get_model("home", "Project")
        assert RevertedProfile.objects.get(pk=profile.pk).bio == migrated_profile.bio
        assert RevertedProject.objects.get(pk=project.pk).slug == "JSON-Parser"
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
