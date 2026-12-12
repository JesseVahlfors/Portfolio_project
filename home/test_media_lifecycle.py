from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.forms import modelform_factory
from PIL import Image

from home.models import Profile, Project
from home.profile_images import PROFILE_UPLOAD_DIRECTORY
from home.validators import MAX_IMAGE_BYTES, validate_image_upload

PROFILE_DATA = {"name": "Jesse", "email": "jesse@example.invalid", "bio": "Original"}
PROJECT_DATA = {"title": "Project", "date_completed": "2025-01-01"}


def image_bytes(format="PNG", size=(600, 300), color="blue"):
    buffer = BytesIO()
    with Image.new("RGB", size, color) as image:
        image.save(buffer, format)
    return buffer.getvalue()


def mpo_bytes():
    buffer = BytesIO()
    with Image.new("RGB", (4, 4)) as image:
        image.save(buffer, "MPO", save_all=True, append_images=[image])
    return buffer.getvalue()


def upload(color="green"):
    return SimpleUploadedFile("portrait.png", image_bytes(color=color))


@pytest.fixture
def profile(tmp_path, settings, transactional_db):
    settings.MEDIA_ROOT = tmp_path
    return Profile.objects.create(profile_image=upload("blue"), **PROFILE_DATA)


def media_files(storage):
    return {
        path.relative_to(storage.location).as_posix()
        for path in Path(storage.location).rglob("*")
        if path.is_file()
    }


def orphaned_uploads():
    stdout = StringIO()
    call_command("list_orphaned_profile_uploads", stdout=stdout)
    return stdout.getvalue().splitlines()


def test_copy_only_preserves_legacy_name_without_storage_or_pillow(profile):
    storage = profile.profile_image.storage
    legacy_name = storage.save("profile_images/legacy.jpg", ContentFile(b"legacy"))
    Profile.objects.filter(pk=profile.pk).update(profile_image=legacy_name)
    profile.refresh_from_db()

    with (
        patch.object(storage, "open", side_effect=AssertionError("unexpected read")),
        patch.object(
            storage, "size", side_effect=AssertionError("unexpected size check")
        ),
        patch.object(
            storage, "exists", side_effect=AssertionError("unexpected lookup")
        ),
        patch.object(storage, "save", side_effect=AssertionError("unexpected write")),
        patch.object(
            storage, "delete", side_effect=AssertionError("unexpected delete")
        ),
        patch(
            "home.validators.Image.open",
            side_effect=AssertionError("unexpected decode"),
        ),
    ):
        profile.bio = "<p>Updated</p>"
        profile.clean()
        profile.save()
        # A partial copy save must also ignore a pending image entirely.
        profile.profile_image = SimpleUploadedFile("invalid.png", b"invalid")
        profile.bio = "Updated again"
        profile.save(update_fields=["bio"])

    profile.refresh_from_db()
    assert profile.bio == "Updated again"
    assert profile.profile_image.name == legacy_name
    assert Path(storage.path(legacy_name)).read_bytes() == b"legacy"


def test_replacement_uses_storage_returned_name_and_deletes_only_after_commit(profile):
    old_name = profile.profile_image.name
    storage = profile.profile_image.storage
    fixed_uuid = UUID("a6351afb-6c2b-437d-bb7f-d8eb5ccdb997")
    requested = f"{PROFILE_UPLOAD_DIRECTORY}/{fixed_uuid.hex}.png"
    assert storage.save(requested, ContentFile(b"existing file")) == requested
    original = upload()
    profile.profile_image = original

    with (
        patch("home.profile_images.uuid4", return_value=fixed_uuid),
        transaction.atomic(),
    ):
        profile.save()
        returned = profile.profile_image.name
        assert returned != old_name
        assert returned != requested
        assert returned.startswith(f"{PROFILE_UPLOAD_DIRECTORY}/{fixed_uuid.hex}_")
        assert Profile.objects.get(pk=profile.pk).profile_image.name == returned
        assert storage.exists(old_name)
        with storage.open(returned, "rb") as file, Image.open(file) as image:
            assert image.size == (240, 120)
            assert image.format == "PNG"
            assert image.getpixel((0, 0)) == (0, 128, 0)

    assert media_files(storage) == {requested, returned}
    assert Path(storage.path(requested)).read_bytes() == b"existing file"
    assert not original.closed


def test_stale_copy_edit_preserves_a_more_recent_replacement(profile):
    stale = Profile.objects.get(pk=profile.pk)
    storage = profile.profile_image.storage
    profile.profile_image = upload()
    profile.save()
    new_name = profile.profile_image.name

    stale.bio = "Copy edit from earlier form"
    stale.save()
    profile.refresh_from_db()
    assert profile.bio == stale.bio
    assert profile.profile_image.name == new_name
    assert media_files(storage) == {new_name}


@pytest.mark.parametrize("roll_back", [False, True])
def test_clear_obeys_outer_transaction(profile, roll_back):
    old_name = profile.profile_image.name
    storage = profile.profile_image.storage

    with transaction.atomic():
        profile.profile_image = None
        profile.save(update_fields=["profile_image"])
        assert not Profile.objects.get(pk=profile.pk).profile_image
        assert storage.exists(old_name)
        if roll_back:
            transaction.set_rollback(True)

    profile.refresh_from_db()
    assert profile.profile_image.name == (old_name if roll_back else "")
    assert storage.exists(old_name) is roll_back
    assert orphaned_uploads() == []


def test_db_write_error_cleans_new_upload_and_preserves_old_file(profile):
    old_name = profile.profile_image.name
    storage = profile.profile_image.storage
    stored_keys = []
    actual_save = storage.save

    def observe_save(*args, **kwargs):
        name = actual_save(*args, **kwargs)
        assert storage.exists(name)
        stored_keys.append(name)
        return name

    profile.profile_image = upload()
    profile.name = None  # PostgreSQL rejects the actual UPDATE.
    with (
        patch.object(storage, "save", side_effect=observe_save),
        pytest.raises(IntegrityError),
    ):
        profile.save()

    assert len(stored_keys) == 1
    assert media_files(storage) == {old_name}
    assert Profile.objects.get(pk=profile.pk).profile_image.name == old_name
    assert not profile.profile_image.file.closed

    profile.name = PROFILE_DATA["name"]
    profile.save()
    assert media_files(storage) == {profile.profile_image.name}


def test_storage_error_preserves_old_file_and_database_value(profile):
    old_name = profile.profile_image.name
    storage = profile.profile_image.storage
    profile.profile_image = upload()

    with patch.object(storage, "_save", side_effect=OSError("write failed")):
        with pytest.raises(OSError, match="write failed"):
            profile.save()

    assert media_files(storage) == {old_name}
    assert Profile.objects.get(pk=profile.pk).profile_image.name == old_name


def test_outer_rollback_preserves_old_file_and_reports_unreferenced_upload(profile):
    storage = profile.profile_image.storage
    old_name = profile.profile_image.name

    with transaction.atomic():
        profile.profile_image = upload()
        profile.save()
        orphan = profile.profile_image.name
        assert storage.exists(orphan)
        assert storage.exists(old_name)
        transaction.set_rollback(True)

    profile.refresh_from_db()
    assert profile.profile_image.name == old_name
    assert media_files(storage) == {old_name, orphan}
    assert orphaned_uploads() == [orphan]
    assert media_files(storage) == {old_name, orphan}


def test_failed_post_commit_delete_logs_and_keeps_replacement(profile, caplog):
    storage = profile.profile_image.storage
    old_name = profile.profile_image.name

    with patch.object(storage, "delete", side_effect=OSError("delete failed")):
        with transaction.atomic():
            profile.profile_image = upload()
            profile.save()
            replacement = profile.profile_image.name
            assert storage.exists(old_name)
            assert "delete failed" not in caplog.text

    assert "delete failed" in caplog.text
    assert old_name in caplog.text
    assert media_files(storage) == {old_name, replacement}
    assert Profile.objects.get(pk=profile.pk).profile_image.name == replacement
    assert orphaned_uploads() == [old_name]


def test_superseded_file_stays_when_referenced_by_a_project(profile):
    storage = profile.profile_image.storage
    old_name = profile.profile_image.name
    Project.objects.create(image=old_name, **PROJECT_DATA)

    profile.profile_image = upload()
    profile.save()

    assert media_files(storage) == {old_name, profile.profile_image.name}
    assert orphaned_uploads() == []


@pytest.mark.parametrize(
    ("model", "field", "data"),
    [(Profile, "profile_image", PROFILE_DATA), (Project, "image", PROJECT_DATA)],
)
@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (lambda: b"bad data", "invalid_image"),
        (lambda: image_bytes("JPEG")[:-100], "invalid_image"),
        (lambda: image_bytes("GIF"), "invalid_image"),
        (mpo_bytes, "mpo_image"),
        (lambda: image_bytes() + b"x" * MAX_IMAGE_BYTES, "image_size"),
        (lambda: image_bytes(size=(4097, 1)), "image_dimensions"),
        (lambda: image_bytes(size=(1, 4097)), "image_dimensions"),
    ],
    ids=["invalid", "corrupt", "gif", "mpo", "bytes", "width", "height"],
)
def test_upload_limits_on_model_saves(model, field, data, payload, code):
    instance = model(**data, **{field: SimpleUploadedFile("image.png", payload())})
    with pytest.raises(ValidationError) as error:
        instance.save()
    assert error.value.error_dict[field][0].code == code


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model", "field", "data"),
    [(Profile, "profile_image", PROFILE_DATA), (Project, "image", PROJECT_DATA)],
)
def test_mpo_upload_explains_standard_jpeg_export(model, field, data):
    expected_message = "This JPEG contains multiple pictures. Export a standard JPEG."
    upload_file = SimpleUploadedFile("photo.jpg", mpo_bytes(), content_type="image/jpeg")

    instance = model(**data, **{field: upload_file})
    with pytest.raises(ValidationError) as error:
        instance.save()
    field_error = error.value.error_dict[field][0]
    assert field_error.code == "mpo_image"
    assert field_error.message == expected_message

    form_class = modelform_factory(model, fields=[*data, field])
    form = form_class(
        data=data,
        files={field: SimpleUploadedFile("photo.jpg", mpo_bytes(), content_type="image/jpeg")},
    )
    assert not form.is_valid()
    form_error = form.errors.as_data()[field][0]
    assert form_error.code == "mpo_image"
    assert form_error.message == expected_message


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model", "field", "data"),
    [(Profile, "profile_image", PROFILE_DATA), (Project, "image", PROJECT_DATA)],
)
def test_admin_model_form_rejects_detected_gif_even_with_png_extension(
    model, field, data
):
    form_class = modelform_factory(model, fields=[*data, field])
    form = form_class(
        data=data,
        files={field: SimpleUploadedFile("image.png", image_bytes("GIF"))},
    )
    assert not form.is_valid()
    assert form.errors.as_data()[field][0].code == "invalid_image"


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_valid_formats_leave_upload_stream_open_and_at_original_position(format):
    file = SimpleUploadedFile("image.png", image_bytes(format, size=(4096, 1)))
    file.seek(10)

    validate_image_upload(file)

    assert not file.closed
    assert file.tell() == 10
    assert file.read(1)


def test_exact_byte_limit_is_valid():
    data = image_bytes()
    validate_image_upload(
        SimpleUploadedFile("image.png", data.ljust(MAX_IMAGE_BYTES, b"x"))
    )


def test_storage_error_after_writing_leaves_a_reported_candidate(profile):
    old_name = profile.profile_image.name
    storage = profile.profile_image.storage
    actual_save = storage._save

    def write_then_fail(name, content):
        actual_save(name, content)
        raise OSError("the storage response was lost")

    profile.profile_image = upload()
    with patch.object(storage, "_save", side_effect=write_then_fail):
        with pytest.raises(OSError, match="the storage response was lost"):
            profile.save()

    assert Profile.objects.get(pk=profile.pk).profile_image.name == old_name
    candidates = orphaned_uploads()
    assert len(candidates) == 1
    assert media_files(storage) == {old_name, candidates[0]}


def test_admin_change_commits_thumbnail_and_removes_superseded_file(
    profile, admin_client
):
    from django.urls import reverse

    old_name = profile.profile_image.name
    storage = profile.profile_image.storage
    response = admin_client.post(
        reverse("admin:home_profile_change", args=[profile.pk]),
        {**PROFILE_DATA, "profile_image": upload(), "_save": "Save"},
    )

    assert response.status_code == 302
    profile.refresh_from_db()
    assert profile.profile_image.name != old_name
    assert media_files(storage) == {profile.profile_image.name}
    with profile.profile_image.open("rb") as file, Image.open(file) as image:
        assert image.size == (240, 120)
