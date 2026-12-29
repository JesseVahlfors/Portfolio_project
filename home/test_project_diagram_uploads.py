from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from io import BytesIO
from threading import Barrier
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from PIL import Image
from pytest_django.asserts import assertContains

from . import project_diagrams
from .models import Project
from .test_project_diagrams import diagram_upload

SVG_NAMESPACE = "http://www.w3.org/2000/svg"


def svg_upload(body="", *, geometry='viewBox="0 0 31.5 63"', prefix=""):
    svg = f'{prefix}<svg xmlns="{SVG_NAMESPACE}" {geometry}>{body}</svg>'
    return SimpleUploadedFile("diagram.svg", svg.encode(), "text/html")


STATIC_DIAGRAM = """
<defs>
  <marker id="arrow" viewBox="0 0 10 10" markerWidth="6" markerHeight="6"
          refX="8" refY="5" orient="auto-start-reverse"><path d="M 0 0 L 9 5 Z"/></marker>
  <filter id="shadow" x="-4%" width="108%">
    <feDropShadow dx="0" dy="1.5" stdDeviation="2" flood-opacity="0.06"/>
  </filter>
</defs>
<line x2="31" y2="62" stroke="#1d4e3e" marker-start="url(#arrow)"
      marker-end="url(#arrow)" filter="url(#shadow)"/>
<rect x="3" y="12" width="10" height="10" fill="rgba(210,230,240,0.2)"/>
<text x="1" y="12" font-family='"Segoe UI", sans-serif' font-weight="700">A &amp; B</text>
"""


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("geometry", "width", "height"),
    [('viewBox="0 0 400 499.5"', 400, 500), ('viewBox="0 0 1.5 1"', 3, 2)],
)
def test_fractional_viewbox_reserves_intrinsic_size(client, geometry, width, height):
    project = Project.objects.create(
        title="Fractional viewBox",
        date_completed=date(2025, 6, 1),
        diagram_1_image=svg_upload(geometry=geometry),
        diagram_1_mobile_image=svg_upload(geometry=geometry),
        diagram_1_label="Overview",
        diagram_1_alt="Diagram overview",
    )
    response = client.get(project.get_absolute_url())
    assertContains(
        response,
        f'<picture><source media="(max-width: 639px)" '
        f'srcset="{project.diagram_1_mobile_image.url}" width="{width}" height="{height}">'
        f'<img src="{project.diagram_1_image.url}" alt="Diagram overview" '
        f'width="{width}" height="{height}" loading="lazy" class="block h-auto max-w-full">'
        '</picture>',
        count=1,
        html=True,
    )


@pytest.mark.django_db
@pytest.mark.parametrize("slot", ["diagram_1", "diagram_2"])
def test_admin_pairs_variants_and_captures_geometry(client, django_user_model, slot):
    client.force_login(django_user_model.objects.create_superuser("owner"))
    project = Project.objects.create(title="Variants", date_completed=date(2025, 6, 1))
    url = reverse("admin:home_project_change", args=[project.pk])
    desktop, mobile = f"{slot}_image", f"{slot}_mobile_image"
    label, alt = f"{slot}_label", f"{slot}_alt"
    data = {"title": project.title, "slug": project.slug, "date_completed": "2025-06-01"}
    assert f'name="{mobile}"'.encode() in client.get(url).content

    response = client.post(url, data | {mobile: svg_upload(STATIC_DIAGRAM)})
    assert set(response.context["adminform"].form.errors) == {desktop, label, alt}

    data.update({label: "Overview", alt: "Diagram overview"})
    assert client.post(
        url, data | {desktop: diagram_upload(), mobile: svg_upload(
            STATIC_DIAGRAM, geometry='width="200" height="200" viewBox="0 0 31.5 63"'
        )}
    ).status_code == 302
    project.refresh_from_db()
    desktop_file = getattr(project, desktop)
    mobile_file = getattr(project, mobile)
    assert (desktop_file.width, desktop_file.height) == (40, 30)
    assert (mobile_file.width, mobile_file.height) == (31.5, 63)
    assert mobile_file.aspect_ratio == 0.5
    assert mobile_file.name.endswith(".svg")
    (figure,) = project.diagrams
    assert (figure.width, figure.height) == (40, 30)
    assert (figure.mobile.width, figure.mobile.height) == (32, 64)

    setattr(project, mobile, svg_upload(geometry='width="90px" height="60"'))
    project.save(update_fields=[mobile])
    project.refresh_from_db()
    replacement = getattr(project, mobile)
    assert (replacement.width, replacement.height, replacement.aspect_ratio) == (90, 60, 1.5)
    assert replacement.name != mobile_file.name
    assert mobile_file.storage.exists(mobile_file.name)

    response = client.post(url, data | {f"{desktop}-clear": "on"})
    assert desktop in response.context["adminform"].form.errors
    assert client.post(url, data | {f"{mobile}-clear": "on"}).status_code == 302
    project.refresh_from_db()
    cleared = getattr(project, mobile)
    assert (cleared.name, cleared.width, cleared.height, cleared.aspect_ratio) == (
        "", None, None, None
    )
    assert replacement.storage.exists(replacement.name)


@pytest.mark.django_db
def test_partial_save_validates_persisted_pair_and_updates_deferred_geometry():
    project = Project.objects.create(
        title="Variants", date_completed=date(2025, 6, 1),
        diagram_1_label="Overview", diagram_1_alt="Overview",
    )
    project.diagram_1_image = diagram_upload()
    project.diagram_1_mobile_image = svg_upload()
    # A pending desktop upload excluded from the save cannot satisfy the mobile requirement.
    with patch.object(project.diagram_1_image.storage, "save") as save:
        with pytest.raises(ValidationError, match="Add a desktop diagram"):
            project.save(update_fields=["diagram_1_mobile_image"])
    save.assert_not_called()
    project.save()

    deferred = Project.objects.only("diagram_1_mobile_image").get(pk=project.pk)
    deferred.diagram_1_mobile_image = svg_upload(geometry='viewBox="0 0 15 35"')
    deferred.save()
    project.refresh_from_db()
    assert project.diagram_1_mobile_image.dimensions == (15, 35)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("slot", ["diagram_1", "diagram_2"])
def test_concurrent_partial_saves_cannot_leave_mobile_without_desktop(slot):
    desktop, mobile = f"{slot}_image", f"{slot}_mobile_image"
    desktop_path = "project_diagrams/uploads/saved.png"
    project = Project.objects.create(
        title="Concurrent variants", date_completed=date(2025, 6, 1),
        **{desktop: desktop_path, f"{slot}_label": "Overview", f"{slot}_alt": "Overview"},
    )
    after_validation = Barrier(2, timeout=15)

    def validate_then_wait(instance, slot_name, saved_values):
        errors = project_diagrams.validate_diagram(instance, slot_name, saved_values)
        assert not errors
        # Both sessions have validated against the original pair before either UPDATE.
        after_validation.wait()
        return errors

    def save_variant(field):
        try:
            instance = Project.objects.get(pk=project.pk)
            setattr(instance, field, "" if field == desktop else svg_upload())
            instance.save(update_fields=[field])
            return field, "saved"
        except IntegrityError as error:
            return field, error.__cause__.diag.constraint_name
        finally:
            connections.close_all()

    with patch("home.models.validate_diagram", side_effect=validate_then_wait):
        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = dict(executor.map(save_variant, (desktop, mobile)))

    assert sorted(outcomes.values()) == [f"project_{slot}_mobile_requires_desktop", "saved"]
    project.refresh_from_db()
    if outcomes[desktop] == "saved":
        assert not getattr(project, desktop)
        assert not getattr(project, mobile)
    else:
        assert getattr(project, desktop).name == desktop_path
        assert getattr(project, mobile).name.endswith(".svg")


@pytest.mark.django_db
def test_staff_without_project_change_permission_cannot_upload_variant(client, django_user_model):
    staff = django_user_model.objects.create_user("reader", is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename="view_project"))
    client.force_login(staff)
    project = Project.objects.create(title="Variants", date_completed=date(2025, 6, 1))
    url = reverse("admin:home_project_change", args=[project.pk])
    with patch.object(Project._meta.get_field("diagram_1_image").storage, "save") as save:
        assert client.post(url, {"diagram_1_mobile_image": svg_upload()}).status_code == 403
    save.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body,geometry,prefix",
    [
        ("<script/>", 'viewBox="0 0 10 10"', ""),
        ("<foreignObject/>", 'viewBox="0 0 10 10"', ""),
        ('<rect onload="handler()"/>', 'viewBox="0 0 10 10"', ""),
        ('<image href="https://example.invalid/x.png"/>', 'viewBox="0 0 10 10"', ""),
        ("<style>.shape { fill: red }</style>", 'viewBox="0 0 10 10"', ""),
        ('<rect style="fill:red"/>', 'viewBox="0 0 10 10"', ""),
        ('<rect filter="url(https://example.invalid/a#shadow)"/>', 'viewBox="0 0 10 10"', ""),
        ('<rect filter="url(#missing)"/>', 'viewBox="0 0 10 10"', ""),
        ('<rect fill="url(#paint)"/>', 'viewBox="0 0 10 10"', ""),
        ('<rect xml:base="https://example.invalid/"/>', 'viewBox="0 0 10 10"', ""),
        ('<rect xmlns="http://www.w3.org/1999/xhtml"/>', 'viewBox="0 0 10 10"', ""),
        ("", 'viewBox="0 0 10 10"', '<?xml-stylesheet href="other.css"?>'),
        ("<title>&custom;</title>", 'viewBox="0 0 10 10"', '<!DOCTYPE svg [<!ENTITY custom "test">]>'),
        ("", 'viewBox="0 0 0 10"', ""),
        ("", 'viewBox="0 0 1e99 10"', ""),
        ("<g>" * 40 + "</g>" * 40, 'viewBox="0 0 10 10"', ""),
        pytest.param("<path/>" * 2500, 'viewBox="0 0 10 10"', "", id="element-limit"),
        pytest.param(
            "<!--" + " " * (256 * 1024) + "-->", 'viewBox="0 0 10 10"', "", id="byte-limit"
        ),
    ],
)
def test_invalid_svg_rejected_before_any_variant_writes(body, geometry, prefix):
    project = Project(
        title="Variants", date_completed=date(2025, 6, 1),
        diagram_1_image=diagram_upload(), diagram_1_label="Overview", diagram_1_alt="Overview",
        diagram_1_mobile_image=svg_upload(body, geometry=geometry, prefix=prefix),
    )
    with patch.object(project.diagram_1_image.storage, "save") as save:
        with pytest.raises(ValidationError) as error:
            project.save()
        assert "diagram_1_mobile_image" in error.value.message_dict
    save.assert_not_called()


@pytest.mark.parametrize(
    "reference",
    [
        "URL(#shadow)",
        "url( #shadow )",
        "url(/* note */#shadow)",
        "url('#shadow')",
        r"url(\#shadow)",
    ],
)
def test_svg_filter_requires_exact_local_reference_syntax(reference):
    body = (
        '<defs><filter id="shadow"><feDropShadow/></filter></defs>'
        f'<rect filter="{reference}"/>'
    )
    with pytest.raises(ValidationError) as error:
        project_diagrams.validated_diagram_upload(svg_upload(body))
    assert error.value.code == "invalid_diagram_svg"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            '<defs><marker id="arrow"/></defs><rect filter="url(#arrow)"/>',
            id="filter-reference-to-marker",
        ),
        pytest.param(
            '<defs><filter id="shadow"/></defs><line marker-end="url(#shadow)"/>',
            id="marker-reference-to-filter",
        ),
        pytest.param(
            '<defs><filter id="shadow"/><marker id="arrow">'
            '<rect filter="url(#shadow)"/></marker></defs>',
            id="reference-inside-definition",
        ),
        pytest.param(
            '<defs><marker id="duplicate"/><filter id="duplicate"/></defs>',
            id="duplicate-id-across-elements",
        ),
        pytest.param(
            '<defs><filter id="shadow"><feDropShadow/><feDropShadow/></filter></defs>',
            id="multiple-shadows",
        ),
    ],
)
def test_svg_local_references_and_definitions_are_bounded(body):
    with pytest.raises(ValidationError) as error:
        project_diagrams.validated_diagram_upload(svg_upload(body))
    assert error.value.code == "invalid_diagram_svg"


def test_svg_rejects_repeated_id_attribute_on_one_element():
    upload = svg_upload('<rect id="first" id="second"/>')
    with pytest.raises(ValidationError) as error:
        project_diagrams.validated_diagram_upload(upload)
    assert error.value.code == "invalid_diagram_xml"


def test_svg_accepts_matching_local_marker_and_filter_references():
    upload = svg_upload(STATIC_DIAGRAM)
    content, extension, width, height = project_diagrams.validated_diagram_upload(upload)
    assert (extension, width, height) == ("svg", 31.5, 63)
    assert content.read() == upload.read()


@pytest.mark.django_db
def test_raster_storage_receives_rewound_validated_bytes(monkeypatch):
    upload = diagram_upload()
    expected = upload.read()
    upload.seek(0)
    project = Project(
        title="Raster snapshot", date_completed=date(2025, 6, 1),
        diagram_1_image=upload, diagram_1_label="Overview", diagram_1_alt="Overview",
    )
    storage = project.diagram_1_image.storage
    store = storage.save
    validate = project_diagrams.open_validated_image

    @contextmanager
    def validate_and_leave_at_end(content, *, strict):
        with validate(content, strict=strict) as image:
            yield image
        content.seek(0, 2)

    def store_from_start(name, content, **kwargs):
        assert content.tell() == 0
        return store(name, content, **kwargs)

    monkeypatch.setattr(project_diagrams, "open_validated_image", validate_and_leave_at_end)
    monkeypatch.setattr(storage, "save", store_from_start)
    project.save()
    with project.diagram_1_image.open("rb") as stored:
        assert stored.read() == expected


@pytest.mark.django_db
@pytest.mark.parametrize("size,frames", [((4097, 1), 1), ((20, 20), 2)])
def test_raster_dimensions_and_single_frame_are_enforced(size, frames):
    with BytesIO() as data:
        image = Image.new("RGB", size)
        if frames > 1:
            image.save(data, "PNG", save_all=True, append_images=[Image.new("RGB", size, "red")])
        else:
            image.save(data, "PNG")
        upload = SimpleUploadedFile("diagram.png", data.getvalue())
    project = Project(diagram_1_label="Overview", diagram_1_alt="Overview", diagram_1_image=upload)
    with patch.object(project.diagram_1_image.storage, "save") as save:
        with pytest.raises(ValidationError):
            project.save()
    save.assert_not_called()


@pytest.mark.django_db
def test_raster_byte_limit():
    project = Project(
        diagram_1_label="Overview", diagram_1_alt="Overview",
        diagram_1_image=SimpleUploadedFile("large.png", b" " * (5 * 1024 * 1024 + 1)),
    )
    with patch.object(project.diagram_1_image.storage, "save") as save:
        with pytest.raises(ValidationError, match="5 MiB"):
            project.save()
    save.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_prior_schema_project_insert_and_existing_paths_survive_additive_migration():
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    previous = [("home", "0026_workflow_overview")]
    try:
        old_project = executor.migrate(previous).apps.get_model("home", "Project")
        fields = {
            "date_completed": date(2025, 6, 1),
            "diagram_1_image": "project_diagrams/uploads/saved.png",
            "diagram_2_image": "home/diagrams/application-architecture.png",
        }
        existing = old_project.objects.create(title="Existing", slug="existing", **fields)
        MigrationExecutor(connection).migrate(latest)
        inserted = old_project.objects.create(title="Prior release", slug="prior-release", **fields)
        for pk in (existing.pk, inserted.pk):
            project = Project.objects.get(pk=pk)
            assert project.diagram_1_image.name == fields["diagram_1_image"]
            assert project.diagram_1_image.width is None
            assert (project.diagram_2_image.width, project.diagram_2_image.height) == (960, 720)
            assert not project.diagram_1_mobile_image
            assert not project.diagram_2_mobile_image
    finally:
        MigrationExecutor(connection).migrate(latest)
