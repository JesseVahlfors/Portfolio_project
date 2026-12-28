"""Project diagram uploads and public figures."""

import logging
from dataclasses import dataclass
from uuid import uuid4

from django.core.exceptions import ValidationError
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
