from datetime import date
from io import BytesIO, StringIO
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.forms.models import model_to_dict
from django.test import Client
from django.urls import reverse
from PIL import Image
from pytest_django.asserts import assertContains

from . import models
from .models import Project, SiteContent


@pytest.mark.django_db
def test_unselected_featured_tracker_does_not_render_proof(
    client, django_assert_num_queries
):
    Project.objects.create(
        title="Job Application Tracker",
        slug="job-application-tracker",
        date_completed=date(2025, 6, 1),
        is_featured=True,
    )
    with django_assert_num_queries(4):
        response = client.get("/")
    assert b"data-proof>" not in response.content
    assert b'href="#projects">See featured work' in response.content
    assert (
        b'href="/projects/job-application-tracker/" '
        b'aria-label="View project: Job Application Tracker">View project' in response.content
    )


def diagram_upload(size=(40, 30)):
    with BytesIO() as data:
        Image.new("RGB", size, "white").save(data, "PNG")
        return SimpleUploadedFile("diagram.png", data.getvalue(), "image/png")


@pytest.fixture
def project_with_diagram(db, slot):
    return Project.objects.create(
        title="Diagram caption",
        date_completed=date(2025, 6, 1),
        **{
            f"{slot}_image": "project_diagrams/uploads/saved.png",
            f"{slot}_label": "Overview",
            f"{slot}_alt": "Original description",
            f"{slot}_caption": "Original caption",
        },
    )


@pytest.mark.parametrize("slot", ["diagram_1", "diagram_2"])
def test_deferred_caption_still_validates_changed_alt(project_with_diagram, slot):
    caption_field = f"{slot}_caption"
    alt_field = f"{slot}_alt"
    project = Project.objects.defer(caption_field).get(pk=project_with_diagram.pk)
    assert project.get_deferred_fields() == {caption_field}
    setattr(project, alt_field, "")

    with pytest.raises(ValidationError) as error:
        project.save()

    assert alt_field in error.value.error_dict
    project.refresh_from_db(fields=[alt_field, caption_field])
    assert getattr(project, alt_field) == "Original description"
    assert getattr(project, caption_field) == "Original caption"


@pytest.mark.parametrize("slot", ["diagram_1", "diagram_2"])
def test_caption_only_update_skips_diagram_validation(project_with_diagram, slot):
    caption_field = f"{slot}_caption"
    image_field = f"{slot}_image"
    original_image = getattr(project_with_diagram, image_field).name
    setattr(project_with_diagram, caption_field, "Updated caption")

    with patch.object(models, "validate_diagram", wraps=models.validate_diagram) as validator:
        project_with_diagram.save(update_fields=[caption_field])

    validator.assert_not_called()
    project_with_diagram.refresh_from_db()
    assert getattr(project_with_diagram, caption_field) == "Updated caption"
    assert getattr(project_with_diagram, image_field).name == original_image


@pytest.mark.django_db
@pytest.mark.parametrize("mobile_state", ["available", "blank", "missing", "storage_error", "legacy"])
def test_shared_picture_uses_resolvable_mobile_variant(
    client, django_assert_num_queries, mobile_state,
):
    project = Project.objects.create(
        title="Responsive case study",
        date_completed=date(2025, 6, 1),
        is_featured=True,
        diagram_1_image=diagram_upload(),
        diagram_1_mobile_image=(
            diagram_upload((28, 48)) if mobile_state not in {"blank", "legacy"} else ""
        ),
        diagram_1_label="Deployment",
        diagram_1_alt="A build artifact flows to the host",
        diagram_1_caption="How the service deploys",
    )
    SiteContent.objects.filter(pk=1).update(home_proof_project=project)
    if mobile_state == "legacy":
        Project.objects.filter(pk=project.pk).update(diagram_1_image_geometry={})
    desktop, mobile = project.diagram_1_image, project.diagram_1_mobile_image
    expected_checks = [desktop.name] + ([mobile.name] if mobile else [])
    desktop_dimensions = '' if mobile_state == "legacy" else 'width="40" height="30" '

    storage_exists = desktop.storage.exists

    def check_file(name):
        if mobile and name == mobile.name:
            if mobile_state == "storage_error":
                raise OSError("mobile storage unavailable")
            return mobile_state == "available" and storage_exists(name)
        return storage_exists(name)

    for path, budget, loadings in (
        ("/", 4, ("eager", "lazy")),
        (project.get_absolute_url(), 3, ("lazy",)),
    ):
        with patch.object(desktop.storage, "exists", side_effect=check_file) as check:
            with django_assert_num_queries(budget):
                response = client.get(path)
        source = ""
        if mobile_state == "available":
            source = (
                f'<source media="(max-width: 639px)" srcset="{mobile.url}" '
                'width="28" height="48">'
            )
        for loading in set(loadings):
            assertContains(
                response,
                f'<figure class="mt-6"><picture>{source}'
                f'<img src="{desktop.url}" alt="{project.diagram_1_alt}" '
                f'{desktop_dimensions}loading="{loading}" class="block h-auto max-w-full">'
                '</picture><figcaption class="mt-2">How the service deploys</figcaption>'
                '</figure>',
                count=loadings.count(loading),
                html=True,
            )
        assert [call.args[0] for call in check.call_args_list] == expected_checks


@pytest.mark.django_db
def test_nonfeatured_selection_shares_one_figure_with_detail(
    client, django_assert_num_queries
):
    project = Project.objects.create(
        title="Independent case study",
        date_completed=date(2025, 6, 1),
        diagram_2_label="Deployment",
        diagram_2_image=diagram_upload(),
        diagram_2_caption="How the service deploys",
        diagram_2_alt="A build artifact flows to the host",
    )
    SiteContent.objects.filter(pk=1).update(home_proof_project=project)
    with django_assert_num_queries(4):
        home = client.get("/").content.decode()
    detail = client.get(project.get_absolute_url()).content.decode()
    assert f'href="{project.get_absolute_url()}">Read the case study' in home
    assert (
        f'src="{project.diagram_2_image.url}"' in home
        and project.diagram_2_image.url in detail
    )
    assert (
        'alt="A build artifact flows to the host"' in home
        and 'alt="A build artifact flows to the host"' in detail
    )
    assert "How the service deploys" in home and "How the service deploys" in detail
    assert "data-proof-tabs" not in home

    project.delete()
    assert b"data-proof>" not in client.get("/").content
    assert SiteContent.get_content().home_proof_project_id is None


@pytest.mark.django_db
def test_missing_image_storage_error_and_invalid_project_url_fall_back(
    client, monkeypatch
):
    project = Project.objects.create(
        title="Broken diagram example",
        date_completed=date(2025, 6, 1),
        is_featured=True,
        diagram_1_image="project_diagrams/uploads/missing.png",
        diagram_1_label="Missing diagram",
        diagram_1_alt="A missing diagram",
        diagram_2_image=diagram_upload(),
        diagram_2_label="Verification",
        diagram_2_alt="Verification diagram",
    )
    SiteContent.objects.filter(pk=1).update(home_proof_project=project)
    response = client.get("/")
    assert b"Missing diagram" not in response.content
    assert b"data-proof-tabs" not in response.content
    assert b'class="home-project-diagram"' in response.content
    assert response.content.count(project.diagram_2_image.url.encode()) == 2

    Project.objects.filter(pk=project.pk).update(image="project_images/thumbnail.png")
    response = client.get("/")
    assert b'class="home-project-diagram"' not in response.content
    assert b"/media/project_images/thumbnail.png" in response.content
    assert response.content.count(project.diagram_2_image.url.encode()) == 1

    def storage_unavailable(_storage, _name):
        raise OSError("storage unavailable")

    monkeypatch.setattr(FileSystemStorage, "exists", storage_unavailable)
    response = client.get("/")
    assert b"data-proof>" not in response.content
    assert b"Read the case study" in response.content
    assert b"Verification diagram" not in client.get(project.get_absolute_url()).content

    Project.objects.filter(pk=project.pk).update(slug=None)
    response = client.get("/")
    assert b"data-proof>" not in response.content
    assert b'href="#projects">See featured work' in response.content


@pytest.mark.django_db
def test_owner_can_edit_project_diagram_and_switch_or_clear_selection(
    client, django_user_model
):
    owner = django_user_model.objects.create_superuser("owner")
    client.force_login(owner)
    project = Project.objects.create(
        title="First project", date_completed=date(2025, 6, 1), is_featured=True
    )
    other = Project.objects.create(
        title="Second project",
        date_completed=date(2025, 6, 2),
        diagram_1_image=diagram_upload(),
        diagram_1_label="Second diagram",
        diagram_1_alt="Second diagram alt text",
    )
    edit_project = reverse("admin:home_project_change", args=[project.pk])
    edit_site = reverse("admin:home_sitecontent_change", args=[1])
    data = model_to_dict(
        project, fields=("title", "date_completed", "slug", "is_featured")
    )
    data.update(diagram_1_image=diagram_upload(), diagram_1_label="Owner diagram")
    assert (
        b"Enter this text for the diagram." in client.post(edit_project, data).content
    )
    upload = diagram_upload()
    expected_content = upload.read()
    upload.seek(0)
    data.update(diagram_1_image=upload, diagram_1_alt="Diagram alt text")
    assert client.post(edit_project, data).status_code == 302
    project.refresh_from_db()
    assert project.diagram_1_image.name.startswith("project_diagrams/uploads/")
    with project.diagram_1_image.open("rb") as stored:
        assert stored.read() == expected_content

    site_data = {
        key: value or ""
        for key, value in model_to_dict(SiteContent.get_content()).items()
    }
    for selected in (project, other, None):
        selected_id = selected.pk if selected else ""
        assert (
            client.post(
                edit_site, site_data | {"home_proof_project": selected_id}
            ).status_code
            == 302
        )
        assert SiteContent.get_content().home_proof_project_id == (selected_id or None)

        homepage = client.get("/")
        assert homepage.status_code == 200
        hero = homepage.content.decode().split('id="projects"', 1)[0]
        if selected:
            assert f'href="{selected.get_absolute_url()}">Read the case study' in hero
            assert f'id="proof-heading">{selected.title}</h2>' in hero
            assert f'src="{selected.diagram_1_image.url}"' in hero
            unselected = other if selected == project else project
            assert unselected.diagram_1_image.url not in hero
        else:
            assert 'href="#projects">See featured work' in hero
            assert 'id="proof-heading"' not in hero
        assert homepage.context["projects"] == [project]

    bot = django_user_model.objects.create_user("workflow-bot", is_staff=True)
    bot.user_permissions.set(
        Permission.objects.filter(
            codename__in=(
                "view_workflowblock",
                "add_workflowblock",
                "change_workflowblock",
            )
        )
    )
    client.force_login(bot)
    for path in (edit_site, edit_project):
        assert client.get(path).status_code == 403
        assert client.post(path, {"home_proof_project": project.pk}).status_code == 403


@pytest.mark.django_db
def test_admin_diagram_replacement_and_clear_reach_both_public_pages(admin_client):
    public = Client()
    project = Project.objects.create(
        title="Synthetic telemetry case study", date_completed=date(2025, 6, 1)
    )
    site = SiteContent.get_content()
    site_data = {key: value or "" for key, value in model_to_dict(site).items()}
    site_data["home_proof_project"] = project.pk
    edit_site = reverse("admin:home_sitecontent_change", args=[site.pk])
    assert admin_client.post(edit_site, site_data).status_code == 302

    edit_project = reverse("admin:home_project_change", args=[project.pk])
    data = model_to_dict(project, fields=("title", "date_completed", "slug"))
    paths = ("/", project.get_absolute_url())
    previous_url = previous_caption = previous_alt = None
    for label, caption, alt in (
        ("Quartz intake", "Quartz routes to the intake queue.", "Quartz queue diagram"),
        ("Copper relay", "Copper now routes to the relay.", "Copper relay diagram"),
    ):
        data.update(diagram_1_label=label, diagram_1_caption=caption, diagram_1_alt=alt)
        assert admin_client.post(
            edit_project, data | {"diagram_1_image": diagram_upload()}
        ).status_code == 302
        project.refresh_from_db()
        image_url = project.diagram_1_image.url
        for path in paths:
            response = public.get(path)
            assert response.status_code == 200
            body = response.content.decode()
            assert f'src="{image_url}"' in body
            assert f'alt="{alt}"' in body
            assert f">{caption}</figcaption>" in body
            if previous_url:
                assert previous_url not in body
                assert previous_caption not in body
                assert previous_alt not in body
            if path == "/":
                assert f"data-proof-heading>{label}</h3>" in body
        previous_url, previous_caption, previous_alt = image_url, caption, alt

    second_label = "Indigo verification"
    data.update(diagram_2_label=second_label, diagram_2_alt="Indigo verification diagram")
    assert admin_client.post(
        edit_project, data | {"diagram_2_image": diagram_upload()}
    ).status_code == 302
    homepage = public.get("/")
    for slot, tab_label in enumerate((data["diagram_1_label"], second_label), start=1):
        assertContains(
            homepage,
            f'<button id="proof-tab-{slot}" type="button" '
            f'data-panel="proof-panel-{slot}">{tab_label}</button>',
            count=1,
            html=True,
        )

    assert admin_client.post(
        edit_project, data | {"diagram_1_image-clear": "on", "diagram_2_image-clear": "on"}
    ).status_code == 302
    project.refresh_from_db()
    assert not project.diagram_1_image
    assert not project.diagram_2_image
    assert SiteContent.get_content().home_proof_project_id == project.pk
    for path in paths:
        response = public.get(path)
        assert response.status_code == 200
        assert previous_url.encode() not in response.content
        assert previous_alt.encode() not in response.content
        assert previous_caption.encode() not in response.content
        if path == "/":
            assert b"data-proof>" not in response.content
            assert (
                f'href="{project.get_absolute_url()}">Read the case study'.encode()
                in response.content
            )


@pytest.mark.django_db
def test_upload_validation_and_rollback_preserve_the_referenced_image():
    project = Project.objects.create(
        title="Diagram lifecycle",
        date_completed=date(2025, 6, 1),
        diagram_1_image=diagram_upload(),
        diagram_1_label="Architecture",
        diagram_1_alt="Architecture overview",
    )
    original = project.diagram_1_image.name
    storage = project.diagram_1_image.storage
    project.diagram_1_image = SimpleUploadedFile("invalid.png", b"not an image")
    with pytest.raises(
        ValidationError, match="Upload a valid JPEG, PNG, or WebP image"
    ):
        project.save()
    project.refresh_from_db()
    assert project.diagram_1_image.name == original

    with transaction.atomic():
        project.diagram_1_image = diagram_upload()
        project.save()
        rolled_back = project.diagram_1_image.name
        assert rolled_back != original
        transaction.set_rollback(True)
    project.refresh_from_db()
    assert project.diagram_1_image.name == original
    assert storage.exists(original)
    inventory = StringIO()
    call_command("list_orphaned_project_diagram_uploads", stdout=inventory)
    assert rolled_back in inventory.getvalue().splitlines()
    assert original not in inventory.getvalue().splitlines()
    assert storage.exists(rolled_back)
    project.diagram_1_image = ""
    project.save(update_fields=["diagram_1_image"])
    project.refresh_from_db()
    assert not project.diagrams
    assert storage.exists(original)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("tracker_exists", [True, False])
def test_cutover_preserves_projects_and_site_copy(client, tracker_exists, monkeypatch):
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    previous = [("home", "0024_sitecontent_workflows_seo_description_and_more")]
    executor.migrate(previous)
    apps = executor.loader.project_state(previous).apps
    old_project = apps.get_model("home", "Project")
    old_site = apps.get_model("home", "SiteContent")
    project = old_project.objects.create(
        title="Job Application Tracker" if tracker_exists else "Other project",
        slug="job-application-tracker" if tracker_exists else "other",
        date_completed=date(2025, 6, 1),
        is_featured=False,
        detail_description="Existing content.",
        image="project_images/existing.png",
    )
    old_site.objects.update_or_create(
        pk=1, defaults={"home_projects_heading": "Existing heading"}
    )

    def forbid_storage_write(*args, **kwargs):
        pytest.fail("The cutover must not write to media storage.")

    monkeypatch.setattr(FileSystemStorage, "save", forbid_storage_write)
    try:
        MigrationExecutor(connection).migrate(latest)
        current = Project.objects.get(pk=project.pk)
        assert current.detail_description == "Existing content."
        assert current.image.name == "project_images/existing.png"
        assert not current.is_featured
        site = SiteContent.get_content()
        assert site.home_projects_heading == "Existing heading"
        assert site.home_proof_project_id == (current.pk if tracker_exists else None)
        if tracker_exists:
            assert [diagram.label for diagram in current.diagrams] == [
                "Architecture",
                "Verification",
            ]
            assert [diagram.caption for diagram in current.diagrams] == [
                "Conceptual application architecture and session authentication boundary.",
                "Conceptual automated verification flow for a code change.",
            ]
            for name in ("application-architecture.png", "automated-verification.png"):
                assert name.encode() in client.get("/").content
                assert name.encode() in client.get(current.get_absolute_url()).content
        else:
            assert current.diagrams == []
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
def test_reversing_seeded_proof_preserves_previous_rows_and_storage(monkeypatch):
    before = [("home", "0024_sitecontent_workflows_seo_description_and_more")]
    seeded = [("home", "0025_project_proof")]
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()

    def forbid_media_change(*args, **kwargs):
        pytest.fail("Project proof migrations must not write or delete media files.")

    monkeypatch.setattr(FileSystemStorage, "save", forbid_media_change)
    monkeypatch.setattr(FileSystemStorage, "delete", forbid_media_change)
    try:
        state = executor.migrate(before)
        old_projects = state.apps.get_model("home", "Project").objects
        old_site = state.apps.get_model("home", "SiteContent").objects
        tracker = old_projects.create(
            title="Published tracker",
            slug="job-application-tracker",
            date_completed=date(2025, 6, 1),
            detail_description="Published case study",
            image="project_images/tracker.png",
            is_featured=True,
        )
        old_site.update_or_create(
            pk=1, defaults={"home_projects_heading": "Published work"}
        )
        project_before = old_projects.values().get(pk=tracker.pk)
        site_before = old_site.values().get(pk=1)

        state = MigrationExecutor(connection).migrate(seeded)
        seeded_project = state.apps.get_model("home", "Project").objects.get(
            pk=tracker.pk
        )
        seeded_site = state.apps.get_model("home", "SiteContent").objects.get(pk=1)
        assert seeded_project.diagram_1_image and seeded_project.diagram_2_image
        assert seeded_site.home_proof_project_id == tracker.pk

        state = MigrationExecutor(connection).migrate(before)
        reverted_projects = state.apps.get_model("home", "Project").objects
        reverted_site = state.apps.get_model("home", "SiteContent").objects
        assert reverted_projects.values().get(pk=tracker.pk) == project_before
        assert reverted_site.values().get(pk=1) == site_before
        with connection.cursor() as cursor:
            project_columns = connection.introspection.get_table_description(
                cursor, "home_project"
            )
            site_columns = connection.introspection.get_table_description(
                cursor, "home_sitecontent"
            )
        assert not any(column.name.startswith("diagram_") for column in project_columns)
        assert "home_proof_project_id" not in {column.name for column in site_columns}
    finally:
        MigrationExecutor(connection).migrate(latest)
