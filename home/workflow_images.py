"""Full-resolution Workflow uploads and the handoff to transactional mutations."""

import logging
import re
from dataclasses import dataclass, field
from io import BytesIO
from struct import error as StructError
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import File
from django.core.files.storage import Storage, default_storage, storages
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from PIL import ImageOps

from .models import WORKFLOW_IMAGE_PREFIX, WorkflowBlock
from .validators import IMAGE_EXTENSIONS, MAX_IMAGE_BYTES, open_validated_image

logger = logging.getLogger(__name__)

ENCODING_OPTIONS = {
    "PNG": {"optimize": True},
    "WEBP": {"lossless": True, "exact": True, "method": 4},
    "JPEG": {"quality": 90},
}


class WorkflowImageStorageError(RuntimeError):
    """Storage could not confirm a Workflow image write or availability."""


class _BoundedImageBuffer(BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_IMAGE_BYTES:
            raise ValidationError(
                "The processed image exceeds 5 MiB. Export a smaller or simpler image "
                "and upload it again. Try JPEG for photographs or reduce the image "
                "dimensions in your editor.",
                code="workflow_image_output_size",
            )
        return super().write(data)


@dataclass(frozen=True)
class _StagedWorkflowImage:
    """A new object written by stage_workflow_image, pending a caller's database write."""

    key: str
    _storage: Storage = field(repr=False, compare=False)

    def discard_after_failure(self) -> bool:
        """Discard after a definite failure when the caller can rule out all references."""
        try:
            self._storage.delete(self.key)
        except Exception as error:
            logger.error(
                "Could not discard unused Workflow image %s (%s)",
                self.key,
                type(error).__name__,
            )
            return False
        return True

    def retain_if_uncertain(self) -> None:
        """Record an unresolved commit/reference outcome for later reconciliation."""
        logger.error(
            "Retained Workflow image %s because its reference status is uncertain",
            self.key,
        )


def _encode_upload(upload, output) -> str:
    try:
        with open_validated_image(upload, strict=True) as image:
            image_format = image.format
            options = ENCODING_OPTIONS[image_format].copy()
            ImageOps.exif_transpose(image, in_place=True)
            # Keep structural PNG transparency after clearing identifying metadata.
            transparency = image.info.get("transparency")
            if image_format == "PNG" and isinstance(transparency, (int, bytes, tuple)):
                options["transparency"] = transparency
            with (
                image.convert("RGB") if image_format == "JPEG" else image.copy()
            ) as pixels:
                pixels.info.clear()
                pixels.save(output, format=image_format, **options)
    except (
        EOFError,
        IndexError,
        OSError,
        OverflowError,
        StructError,
        SyntaxError,
        TypeError,
        ValueError,
    ) as error:
        raise ValidationError(
            "The image could not be processed. Re-export it as a valid JPEG, PNG, or WebP.",
            code="workflow_image_encoding",
        ) from error
    return IMAGE_EXTENSIONS[image_format]


def workflow_image_storage():
    if "workflow_images" in settings.STORAGES:
        return storages["workflow_images"]
    return default_storage


def stage_workflow_image(
    upload: UploadedFile, *, using=None, storage: Storage | None = None
) -> _StagedWorkflowImage:
    """Stage an authorized, prevalidated mutation's upload before opening its transaction.

    The caller checks permission and mutation limits first, then rechecks them under
    its lock before persisting the returned key. Keep the staged result through the
    transaction outcome to distinguish definite failure from an uncertain commit.
    """
    if not isinstance(upload, UploadedFile):
        raise ValidationError("Supply an uploaded image file.", code="invalid_image")
    connection = transaction.get_connection(using)
    if connection.in_atomic_block or (
        connection.connection is not None and not connection.get_autocommit()
    ):
        raise RuntimeError("Stage Workflow images outside the mutation transaction.")

    with _BoundedImageBuffer() as output:
        extension = _encode_upload(upload, output)
        stem = f"{WORKFLOW_IMAGE_PREFIX}{uuid4().hex}"
        requested_key = f"{stem}.{extension}"
        image_field = WorkflowBlock._meta.get_field("image_key")
        output.seek(0)
        try:
            if storage is None:
                storage = workflow_image_storage()
            key = storage.save(
                requested_key, File(output), max_length=image_field.max_length
            )
        except Exception as error:
            # A write can succeed before its acknowledgement fails. Report the
            # candidate for reconciliation without guessing which object to delete.
            logger.error(
                "Workflow image write failed for %s (%s)",
                requested_key,
                type(error).__name__,
            )
            raise WorkflowImageStorageError(
                "Could not stage the image. Try uploading it again."
            ) from None

    try:
        # A storage collision suffix is valid as long as it belongs to this upload.
        if not isinstance(key, str) or not re.fullmatch(
            rf"{stem}(?:_[A-Za-z0-9_-]+)?\.{extension}", key
        ):
            raise ValidationError("Storage returned a key outside this upload's name.")
        image_field.clean(key, None)
    except ValidationError:
        logger.error(
            "Workflow image storage returned an invalid key for %s", requested_key
        )
        raise WorkflowImageStorageError(
            "Storage did not confirm a safe Workflow image key."
        ) from None

    return _StagedWorkflowImage(key, storage)
