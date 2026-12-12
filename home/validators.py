from contextlib import contextmanager
from io import BytesIO
from struct import error as StructError

from django.core.exceptions import ValidationError
from PIL import Image

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_DIMENSION = 4096
IMAGE_EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


@contextmanager
def open_validated_image(upload):
    """Yield a decoded image while leaving the caller's upload open."""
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
            with Image.open(BytesIO(data), formats=list(IMAGE_EXTENSIONS)) as probe:
                if probe.format == "MPO":
                    raise ValidationError(
                        "This JPEG contains multiple pictures. Export a standard JPEG.",
                        code="mpo_image",
                    )
                if probe.format not in IMAGE_EXTENSIONS:
                    raise ValueError(f"Unsupported image format: {probe.format}")
                if max(probe.size) > MAX_IMAGE_DIMENSION:
                    raise ValidationError(
                        "Images must be at most 4096 × 4096 pixels.",
                        code="image_dimensions",
                    )
                probe.verify()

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
