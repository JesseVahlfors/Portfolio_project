"""Project diagram uploads and public figures."""

import logging
from dataclasses import dataclass
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage, storages
from django.db import models
from django.db.models.fields.files import ImageFieldFile
from django.templatetags.static import static

from .validators import IMAGE_EXTENSIONS, open_validated_image

logger = logging.getLogger(__name__)

DIAGRAM_UPLOAD_DIRECTORY = "project_diagrams/uploads"
BUNDLED_DIAGRAMS = {
    "home/diagrams/application-architecture.png",
    "home/diagrams/automated-verification.png",
}
DIAGRAM_SLOTS = ("diagram_1", "diagram_2")


class DiagramImageFile(ImageFieldFile):
    @property
    def url(self):
        if self.name in BUNDLED_DIAGRAMS:
            return static(self.name)
        return super().url

    def save(self, name, content, save=True):
        with open_validated_image(content, strict=True) as image:
            extension = IMAGE_EXTENSIONS[image.format]
        super().save(f"{uuid4().hex}.{extension}", content, save)


class DiagramImageField(models.ImageField):
    attr_class = DiagramImageFile

    @property
    def storage(self):
        if (
            self._storage is default_storage
            and not hasattr(self, "_storage_callable")
            and "project_diagrams" in settings.STORAGES
        ):
            return storages["project_diagrams"]
        return self._storage

    @storage.setter
    def storage(self, storage):
        self._storage = storage

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        # The diagram backend is a runtime default, independent of migration state.
        if self._storage is default_storage and not hasattr(self, "_storage_callable"):
            kwargs.pop("storage", None)
        return name, path, args, kwargs


def validate_diagram(project, slot):
    image = getattr(project, f"{slot}_image")
    errors = {}
    if image and not image._committed:
        try:
            with open_validated_image(image, strict=True):
                pass
        except ValidationError as error:
            errors[image.field.name] = error
    if image:
        for field in (f"{slot}_label", f"{slot}_alt"):
            if not getattr(project, field).strip():
                errors[field] = ValidationError("Enter this text for the diagram.")
    return errors


@dataclass(frozen=True)
class DiagramFigure:
    label: str
    url: str
    alt: str
    caption: str
    bundled: bool


def diagram_figures(project):
    figures = []
    for slot in DIAGRAM_SLOTS:
        image = getattr(project, f"{slot}_image")
        label = getattr(project, f"{slot}_label").strip()
        alt = getattr(project, f"{slot}_alt").strip()
        if not (image and label and alt):
            continue
        bundled = image.name in BUNDLED_DIAGRAMS
        try:
            if not bundled and not image.storage.exists(image.name):
                continue
            url = image.url
        except Exception as error:
            logger.warning("Project diagram unavailable (%s)", type(error).__name__)
            continue
        if url:
            figures.append(
                DiagramFigure(
                    label,
                    url,
                    alt,
                    getattr(project, f"{slot}_caption").strip(),
                    bundled,
                )
            )
    return figures
