from contextlib import contextmanager
from io import BytesIO
from struct import error as StructError

from django.core.exceptions import ValidationError
from PIL import Image, WebPImagePlugin

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_DIMENSION = 4096
IMAGE_EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


def _validate_image_dimensions(size):
    if max(size) > MAX_IMAGE_DIMENSION:
        raise ValidationError(
            "Images must be at most 4096 × 4096 pixels.", code="image_dimensions"
        )


@contextmanager
def open_validated_image(upload, *, strict=False):
    """Yield a decoded image, with single-frame and stricter container checks on request."""
    if upload.size > MAX_IMAGE_BYTES:
        raise ValidationError(
            "Image files must be 5 MiB or smaller.", code="image_size"
        )

    position = upload.tell()
    try:
        upload.seek(0)
        data = upload.read(MAX_IMAGE_BYTES + 1)
    finally:
        upload.seek(position)

    if len(data) > MAX_IMAGE_BYTES:
        raise ValidationError(
            "Image files must be 5 MiB or smaller.", code="image_size"
        )

    image = None
    try:
        try:
            if strict and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                # The pinned Pillow plugin creates a native decoder and allocates its
                # canvas during open(). Read the header with its size parser first.
                size = WebPImagePlugin._get_size(data[:30])
                if size is None or min(size) < 1:
                    raise ValueError("Invalid WebP canvas header")
                _validate_image_dimensions(size)
            with (
                BytesIO(data) as source,
                Image.open(source, formats=list(IMAGE_EXTENSIONS)) as probe,
            ):
                if probe.format == "MPO":
                    raise ValidationError(
                        "This JPEG contains multiple pictures. Export a standard JPEG.",
                        code="mpo_image",
                    )
                if probe.format not in IMAGE_EXTENSIONS:
                    raise ValueError(f"Unsupported image format: {probe.format}")
                _validate_image_dimensions(probe.size)
                if strict and getattr(probe, "n_frames", 1) != 1:
                    raise ValidationError(
                        "Export a single-frame image without animation.", code="image_frames"
                    )
                probe.verify()
                if strict and probe.format == "PNG":
                    # Pillow stops at the IEND header without checking its length or CRC.
                    end = source.tell()
                    if data[end - 8 : end + 4] != b"\x00\x00\x00\x00IEND\xaeB`\x82":
                        raise ValueError("Invalid PNG end chunk")

            # verify() invalidates the probe. Load pixels from a clean buffer
            # to catch decode errors in formats whose verify() is a no-op.
            image = Image.open(BytesIO(data), formats=list(IMAGE_EXTENSIONS))
            image.load()
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
            raise ValidationError(
                "Images must be at most 4096 × 4096 pixels.", code="image_dimensions"
            ) from error
        except (EOFError, OSError, StructError, SyntaxError, ValueError) as error:
            raise ValidationError(
                "Upload a valid JPEG, PNG, or WebP image.", code="invalid_image"
            ) from error

        yield image
    finally:
        if image is not None:
            image.close()


def validate_image_upload(upload):
    with open_validated_image(upload):
        pass


def validate_pending_image(image):
    if image and not image._committed:
        try:
            validate_image_upload(image)
        except ValidationError as error:
            raise ValidationError({image.field.name: error}) from error
