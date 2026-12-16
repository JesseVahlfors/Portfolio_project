from io import BytesIO
from random import Random
from uuid import UUID

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile, TemporaryUploadedFile
from django.db import transaction
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin, WebPImagePlugin

from . import workflow_images
from .models import WORKFLOW_IMAGE_PREFIX, WorkflowBlock
from .validators import MAX_IMAGE_BYTES
from .workflow_images import WorkflowImageStorageError, stage_workflow_image


def encoded(image, image_format, **options):
    with BytesIO() as output:
        image.save(output, format=image_format, **options)
        return output.getvalue()


def upload(data):
    # Neither the client filename nor MIME type identifies the format.
    return SimpleUploadedFile(
        "customer-filename.gif", data, content_type="application/octet-stream"
    )


class RecordingStorage:
    def __init__(self, *, rename=False):
        self.rename = rename
        self.objects = {}
        self.saved = []
        self.deleted = []
        self.fail_save = False
        self.fail_delete = False

    def save(self, name, content, *, max_length):
        self.saved.append(name)
        assert content.tell() == 0
        assert len(name) <= max_length
        key = name.replace(".", "_renamed.") if self.rename else name
        assert key not in self.objects
        self.objects[key] = content.read()
        if self.fail_save:
            raise TimeoutError("synthetic credential should never appear in logs")
        return key

    def delete(self, name):
        self.deleted.append(name)
        if self.fail_delete:
            raise TimeoutError("synthetic credential should never appear in logs")
        self.objects.pop(name, None)


@pytest.fixture
def png_upload():
    with Image.new("RGB", (40, 30), "navy") as image:
        return upload(encoded(image, "PNG"))


@pytest.mark.parametrize("image_format", ["PNG", "WEBP"])
def test_full_size_diagram_keeps_every_pixel_including_transparent_rgb(image_format):
    storage = RecordingStorage()
    with Image.new("RGBA", (1280, 720), (127, 63, 130, 0)) as diagram:
        draw = ImageDraw.Draw(diagram)
        font = ImageFont.load_default(size=24)
        for x, label in ((36, "Source"), (456, "Workflow"), (876, "Result")):
            draw.rectangle(
                (x, 240, x + 250, 400), fill="#f0f8ff", outline="black", width=2
            )
            draw.text((x + 14, 255), label, font=font, fill="#153040")
            draw.line((x + 14, 300, x + 230, 300), fill=(10, 20, 35, 177))
        for x in (286, 706):
            draw.line((x, 320, x + 170, 320), fill="black", width=1)
        data = encoded(
            diagram,
            image_format,
            **({"lossless": True, "exact": True} if image_format == "WEBP" else {}),
        )
        staged = stage_workflow_image(upload(data), storage=storage)
        stored = storage.objects[staged.key]
        with Image.open(BytesIO(stored)) as result:
            assert result.format == image_format
            assert result.size == (1280, 720)
            assert result.tobytes() == diagram.tobytes()
        assert len(stored) <= MAX_IMAGE_BYTES
        if image_format == "WEBP":
            assert stored[12:16] == b"VP8L"


@pytest.mark.parametrize("image_format", ["PNG", "WEBP", "JPEG"])
def test_orientation_and_metadata_removed(image_format):
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = "synthetic author"
    metadata = b"synthetic metadata"
    options = {"exif": exif, "icc_profile": metadata}
    if image_format == "PNG":
        info = PngImagePlugin.PngInfo()
        info.add_text("Author", "synthetic author")
        info.add_text("Compressed", "synthetic metadata", zip=True)
        info.add_itxt("XML:com.adobe.xmp", "synthetic metadata")
        info.add(b"vpAg", metadata)
        options.update(pnginfo=info, dpi=(400, 400))
    elif image_format == "WEBP":
        options.update(xmp=metadata, lossless=True)
    else:
        options.update(xmp=metadata, comment=metadata, dpi=(400, 400))

    with Image.new("RGB", (96, 64), "white") as image:
        ImageDraw.Draw(image).rectangle((0, 0, 47, 31), fill="black")
        source = encoded(image, image_format, **options)
    assert metadata in source
    storage = RecordingStorage()
    staged = stage_workflow_image(upload(source), storage=storage)
    result = storage.objects[staged.key]
    assert b"synthetic" not in result
    with Image.open(BytesIO(result)) as saved:
        assert saved.size == (64, 96)
        assert saved.format == image_format
        assert not saved.getexif()
        assert (
            not {"exif", "xmp", "comment", "icc_profile", "dpi", "Author", "Compressed"}
            & saved.info.keys()
        )
        # The top-left source patch rotates clockwise into the top-right.
        assert saved.getpixel((52, 12)) == (0, 0, 0)
        assert saved.getpixel((12, 12)) == (255, 255, 255)
        if image_format == "JPEG":
            with Image.open(BytesIO(encoded(saved, "JPEG", quality=90))) as reference:
                assert saved.mode == "RGB"
                assert saved.quantization == reference.quantization


def test_palette_and_grayscale_png_keep_their_structural_transparency():
    for mode, value, transparency in (("P", 1, bytes([255, 83])), ("I;16", 1234, 1234)):
        storage = RecordingStorage()
        with Image.new(mode, (20, 30), value) as image:
            if mode == "P":
                image.putpalette([0, 0, 0, 5, 10, 15])
            staged = stage_workflow_image(
                upload(encoded(image, "PNG", transparency=transparency)),
                storage=storage,
            )
        with Image.open(BytesIO(storage.objects[staged.key])) as result:
            assert result.info["transparency"] == transparency
            assert result.getpixel((0, 0)) == value


@pytest.mark.parametrize("image_format", ["PNG", "WEBP", "MPO"])
def test_multiframe_upload_is_rejected(image_format):
    storage = RecordingStorage()
    with (
        Image.new("RGB", (16, 16), "red") as first,
        Image.new("RGB", (16, 16), "blue") as second,
    ):
        data = encoded(first, image_format, save_all=True, append_images=[second])
    with pytest.raises(ValidationError) as error:
        stage_workflow_image(upload(data), storage=storage)
    assert error.value.code == (
        "mpo_image" if image_format == "MPO" else "image_frames"
    )
    assert not storage.saved


@pytest.mark.parametrize("image_format", ["PNG", "JPEG", "WEBP"])
def test_truncated_upload_is_rejected(image_format):
    storage = RecordingStorage()
    with Image.new("RGB", (32, 32), "white") as image:
        data = encoded(image, image_format)[:-2]
    with pytest.raises(ValidationError, match="valid JPEG, PNG, or WebP"):
        stage_workflow_image(upload(data), storage=storage)
    assert not storage.saved


@pytest.mark.parametrize("options", [{}, {"lossless": True}, {"xmp": b"metadata"}])
def test_oversized_webp_is_rejected_before_native_canvas_allocation(options, monkeypatch):
    with Image.new("RGB", (4097, 1)) as image:
        data = encoded(image, "WEBP", **options)

    def forbid_allocation(*args):
        pytest.fail("Pillow allocated a WebP decoder for an oversized canvas")

    monkeypatch.setattr(WebPImagePlugin._webp, "WebPAnimDecoder", forbid_allocation)
    storage = RecordingStorage()
    with pytest.raises(ValidationError) as error:
        stage_workflow_image(upload(data), storage=storage)
    assert error.value.code == "image_dimensions"
    assert not storage.saved


def test_invalid_unsupported_oversized_and_untrusted_inputs_do_not_touch_storage():
    storage = RecordingStorage()
    with Image.new("RGB", (4097, 1)) as wide, Image.new("RGB", (1, 1)) as small:
        oversized_dimensions = upload(encoded(wide, "PNG"))
        gif = upload(encoded(small, "GIF"))
    oversized = upload(b"a" * (MAX_IMAGE_BYTES + 1))
    oversized_with_wrong_size = upload(b"a" * (MAX_IMAGE_BYTES + 1))
    oversized_with_wrong_size.size = 1
    for supplied, code in (
        (upload(b"not an image"), "invalid_image"),
        (gif, "invalid_image"),
        (oversized, "image_size"),
        (oversized_with_wrong_size, "image_size"),
        (oversized_dimensions, "image_dimensions"),
        (f"{WORKFLOW_IMAGE_PREFIX}editor-supplied.png", "invalid_image"),
    ):
        with pytest.raises(ValidationError) as error:
            stage_workflow_image(supplied, storage=storage)
        assert error.value.code == code
    assert not storage.saved


def test_lossy_webp_input_under_limit_can_exceed_strict_lossless_output_cap(
    monkeypatch,
):
    size = (2048, 1536)
    with Image.frombytes(
        "RGB", size, Random(77).randbytes(size[0] * size[1] * 3)
    ) as image:
        source = encoded(image, "WEBP", quality=70)
    assert len(source) < MAX_IMAGE_BYTES
    real_save = Image.Image.save
    calls = []

    def observe_save(image, fp, format=None, **options):
        calls.append((format, options["lossless"]))
        return real_save(image, fp, format=format, **options)

    monkeypatch.setattr(Image.Image, "save", observe_save)
    storage = RecordingStorage()
    with pytest.raises(
        ValidationError, match="Export a smaller or simpler image"
    ) as error:
        stage_workflow_image(upload(source), storage=storage)
    assert error.value.code == "workflow_image_output_size"
    assert calls == [("WEBP", True)]
    assert not storage.saved


def test_output_limit_is_inclusive(png_upload, monkeypatch):
    storage = RecordingStorage()
    staged = stage_workflow_image(png_upload, storage=storage)
    output_length = len(storage.objects[staged.key])
    monkeypatch.setattr(workflow_images, "MAX_IMAGE_BYTES", output_length)
    stage_workflow_image(png_upload, storage=storage)
    monkeypatch.setattr(workflow_images, "MAX_IMAGE_BYTES", output_length - 1)
    with pytest.raises(ValidationError) as error:
        stage_workflow_image(png_upload, storage=storage)
    assert error.value.code == "workflow_image_output_size"
    assert len(storage.saved) == 2


def test_temporary_upload_and_configured_filesystem_storage(
    tmp_path, settings, png_upload
):
    settings.MEDIA_ROOT = tmp_path
    with TemporaryUploadedFile(
        "private.png", "image/png", png_upload.size, None
    ) as temporary:
        temporary.write(png_upload.read())
        temporary.seek(7)
        staged = stage_workflow_image(temporary)
        assert temporary.tell() == 7
        assert not temporary.closed
    with Image.open(tmp_path / staged.key) as result:
        assert result.size == (40, 30)
    assert staged.discard_after_failure()
    assert not (tmp_path / staged.key).exists()


def test_filesystem_collision_keeps_existing_object(
    tmp_path, settings, png_upload, monkeypatch
):
    settings.MEDIA_ROOT = tmp_path
    identity = UUID("00000000-0000-4000-8000-000000000077")
    monkeypatch.setattr(workflow_images, "uuid4", lambda: identity)
    previous = tmp_path / WORKFLOW_IMAGE_PREFIX / f"{identity.hex}.png"
    previous.parent.mkdir(parents=True)
    previous.write_bytes(b"existing object")
    staged = stage_workflow_image(png_upload)
    assert previous.name != (tmp_path / staged.key).name
    assert previous.read_bytes() == b"existing object"
    assert staged.discard_after_failure()
    assert previous.read_bytes() == b"existing object"


def test_storage_returned_key_is_used_and_compensation_preserves_other_objects(
    png_upload,
):
    storage = RecordingStorage(rename=True)
    earlier = stage_workflow_image(png_upload, storage=storage)
    profile_key = "profile_images/uploads/synthetic.png"
    project_key = "project_images/synthetic.png"
    storage.objects.update({profile_key: b"profile", project_key: b"project"})
    staged = stage_workflow_image(png_upload, storage=storage)
    assert staged.key != earlier.key
    assert staged.key.startswith(WORKFLOW_IMAGE_PREFIX)
    filename = staged.key.removeprefix(WORKFLOW_IMAGE_PREFIX)
    assert UUID(filename.removesuffix("_renamed.png")).version == 4
    assert staged.key != storage.saved[-1]
    assert (
        WorkflowBlock._meta.get_field("image_key").clean(staged.key, None) == staged.key
    )
    assert staged.discard_after_failure()
    assert storage.deleted == [staged.key]
    assert set(storage.objects) == {earlier.key, profile_key, project_key}


@pytest.mark.parametrize(
    "actual_key",
    [
        None,
        "../other.png",
        "project_images/old.png",
        f"{WORKFLOW_IMAGE_PREFIX}earlier.png",
    ],
)
def test_unsafe_or_unrelated_returned_keys_are_never_accepted_or_deleted(
    actual_key, png_upload, monkeypatch, caplog
):
    storage = RecordingStorage()
    monkeypatch.setattr(storage, "save", lambda *args, **kwargs: actual_key)
    with pytest.raises(WorkflowImageStorageError, match="safe Workflow image key"):
        stage_workflow_image(png_upload, storage=storage)
    assert not storage.deleted
    assert "returned an invalid key" in caplog.text


def test_write_failure_after_possible_creation_is_reported_without_cleanup(
    png_upload, caplog
):
    storage = RecordingStorage()
    storage.fail_save = True
    with pytest.raises(WorkflowImageStorageError, match="Could not stage"):
        stage_workflow_image(png_upload, storage=storage)
    assert list(storage.objects) == storage.saved
    assert not storage.deleted
    assert storage.saved[0] in caplog.text
    assert "synthetic credential" not in caplog.text


def test_uncertain_reference_retains_object_and_cleanup_failure_is_reported(
    png_upload, caplog
):
    storage = RecordingStorage()
    staged = stage_workflow_image(png_upload, storage=storage)
    staged.retain_if_uncertain()
    assert not storage.deleted
    assert "reference status is uncertain" in caplog.text
    failed = stage_workflow_image(png_upload, storage=storage)
    storage.fail_delete = True
    assert failed.discard_after_failure() is False
    assert storage.deleted == [failed.key]
    assert set(storage.objects) == {staged.key, failed.key}
    assert failed.key in caplog.text
    assert "synthetic credential" not in caplog.text


@pytest.mark.django_db(transaction=True)
def test_cannot_stage_inside_atomic_or_manual_transaction(png_upload):
    storage = RecordingStorage()
    with (
        transaction.atomic(),
        pytest.raises(RuntimeError, match="outside the mutation transaction"),
    ):
        stage_workflow_image(png_upload, storage=storage)
    transaction.set_autocommit(False)
    try:
        with pytest.raises(RuntimeError, match="outside the mutation transaction"):
            stage_workflow_image(png_upload, storage=storage)
    finally:
        transaction.set_autocommit(True)
    assert not storage.saved
