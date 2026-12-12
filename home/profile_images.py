import logging
from io import BytesIO
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from .validators import IMAGE_EXTENSIONS, open_validated_image

logger = logging.getLogger(__name__)

PROFILE_UPLOAD_DIRECTORY = "profile_images/uploads"


def prepare_profile_upload(upload):
    try:
        with open_validated_image(upload) as image:
            extension = IMAGE_EXTENSIONS[image.format]
            image.thumbnail((240, 240))
            with BytesIO() as buffer:
                image.save(buffer, format=image.format)
                content = ContentFile(buffer.getvalue())
    except ValidationError as error:
        raise ValidationError({upload.field.name: error}) from error

    key = f"{PROFILE_UPLOAD_DIRECTORY}/{uuid4().hex}.{extension}"
    return key, content


def delete_image(storage, name):
    """Keep cleanup errors from obscuring a save or rollback outcome."""
    try:
        storage.delete(name)
    except Exception:
        logger.exception("Could not delete image %s", name)
