"""Project diagram uploads and public figures."""

import logging
from dataclasses import dataclass
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage, storages
from django.db import models
from django.db.models.fields.files import FieldFile, ImageFieldFile
from django.templatetags.static import static

from .diagram_svg import svg_dimensions
from .validators import IMAGE_EXTENSIONS, MAX_IMAGE_BYTES, open_validated_image

logger = logging.getLogger(__name__)

DIAGRAM_UPLOAD_DIRECTORY = "project_diagrams/uploads"
BUNDLED_DIAGRAMS = {
    "home/diagrams/application-architecture.png",
    "home/diagrams/automated-verification.png",
}
DIAGRAM_SLOTS = ("diagram_1", "diagram_2")
DIAGRAM_FILE_FIELDS = tuple(
    f"{slot}_{variant}" for slot in DIAGRAM_SLOTS for variant in ("image", "mobile_image")
)


def validated_diagram_upload(upload):
    # Validate a bounded snapshot and give storage the very same bytes.
    if upload.size > MAX_IMAGE_BYTES:
        raise ValidationError("Image files must be 5 MiB or smaller.", code="image_size")
    position = upload.tell()
    try:
        upload.seek(0)
        data = upload.read(MAX_IMAGE_BYTES + 1)
    finally:
        upload.seek(position)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValidationError("Image files must be 5 MiB or smaller.", code="image_size")

    content = ContentFile(data)
    if data.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
        width, height = svg_dimensions(data)
        extension = "svg"
        content.content_type = "image/svg+xml"
    else:
        with open_validated_image(content, strict=True) as image:
            width, height = image.size
            extension = IMAGE_EXTENSIONS[image.format]
            content.content_type = f"image/{image.format.lower()}"
        content.seek(0)
    return content, extension, width, height


class BundledDiagramURL:
    @property
    def url(self):
        if self.name in BUNDLED_DIAGRAMS:
            return static(self.name)
        return super().url


class DiagramImageFile(BundledDiagramURL, ImageFieldFile):
    def save(self, name, content, save=True):
        with open_validated_image(content, strict=True) as image:
            extension = IMAGE_EXTENSIONS[image.format]
        super().save(f"{uuid4().hex}.{extension}", content, save)


class DiagramStorage:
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


class DiagramImageField(DiagramStorage, models.ImageField):
    """Historical field imported by migration 0025."""

    attr_class = DiagramImageFile


class DiagramFile(BundledDiagramURL, FieldFile):
    @property
    def dimensions(self):
        if self.name in BUNDLED_DIAGRAMS:
            return 960, 720
        if self.name:
            geometry = getattr(self.instance, self.field.geometry_field)
            if geometry.get("name") == self.name:
                return geometry["width"], geometry["height"]
        return None, None

    @property
    def width(self):
        return self.dimensions[0]

    @property
    def height(self):
        return self.dimensions[1]

    @property
    def aspect_ratio(self):
        width, height = self.dimensions
        return width / height if height else None

    def save(self, name, content, save=True):
        content, extension, width, height = validated_diagram_upload(content)
        super().save(f"{uuid4().hex}.{extension}", content, save=False)
        setattr(self.instance, self.field.geometry_field, {
            "name": self.name, "width": width, "height": height,
        })
        if save:
            self.instance.save()

    def delete(self, save=True):
        # Clearing a reference retains the object for recovery and orphan inventory.
        if not self:
            return
        if hasattr(self, "_file"):
            self.close()
            del self.file
        self.name = None
        self._committed = False
        setattr(self.instance, self.field.attname, "")
        setattr(self.instance, self.field.geometry_field, {})
        if save:
            self.instance.save(update_fields=[self.field.name])


class DiagramFileField(DiagramStorage, models.FileField):
    attr_class = DiagramFile

    @property
    def geometry_field(self):
        return f"{self.name}_geometry"

    def pre_save(self, model_instance, add):
        file = super().pre_save(model_instance, add)
        geometry = getattr(model_instance, self.geometry_field)
        if not file or geometry.get("name") != file.name:
            setattr(model_instance, self.geometry_field, {})
        return file


def diagram_slot_fields(slot):
    return (f"{slot}_image", f"{slot}_mobile_image", f"{slot}_label", f"{slot}_alt")


def validate_diagram(project, slot, saved_values=None):
    desktop, mobile, label, alt = diagram_slot_fields(slot)
    saved_values = saved_values or {}
    errors = {}
    images = [
        saved_values[name] if name in saved_values else getattr(project, name)
        for name in (desktop, mobile)
    ]
    for image in images:
        if isinstance(image, FieldFile) and image and not image._committed:
            try:
                validated_diagram_upload(image)
            except ValidationError as error:
                errors[image.field.name] = error
    desktop_image, mobile_image = images
    if mobile_image and not desktop_image:
        errors[desktop] = ValidationError("Add a desktop diagram before adding a mobile variant.")
    if desktop_image or mobile_image:
        for field in (label, alt):
            value = saved_values[field] if field in saved_values else getattr(project, field)
            if not value.strip():
                errors[field] = ValidationError("Enter this text for the diagram.")
    return errors


@dataclass(frozen=True)
class DiagramVariant:
    url: str
    bundled: bool
    width: int | None
    height: int | None


@dataclass(frozen=True)
class DiagramFigure:
    label: str
    url: str
    alt: str
    caption: str
    bundled: bool
    width: int | None
    height: int | None
    mobile: DiagramVariant | None


def resolve_diagram_variant(image):
    if not image:
        return None
    bundled = image.name in BUNDLED_DIAGRAMS
    try:
        if not bundled and not image.storage.exists(image.name):
            return None
        url = image.url
    except Exception as error:
        logger.warning("Project diagram unavailable (%s)", type(error).__name__)
        return None
    if not url:
        return None
    width, height = image.dimensions
    if width and height:
        # HTML dimensions are integers, but an SVG viewBox can be fractional.
        if width % 1 or height % 1:
            short_side, long_side = sorted((width, height))
            if long_side < 2:
                # Give tiny viewBoxes enough pixels to express their proportions.
                scale = 2 / short_side
            else:
                scale = max(1, round(short_side)) / short_side
                # Keep the native footprint if rounding both axes together would resize it.
                if abs(long_side * scale - long_side) > 1:
                    scale = 1
            width = max(1, round(width * scale))
            height = max(1, round(height * scale))
        return DiagramVariant(url, bundled, int(width), int(height))
    return DiagramVariant(url, bundled, None, None)


def diagram_figures(project):
    figures = []
    for slot in DIAGRAM_SLOTS:
        label = getattr(project, f"{slot}_label").strip()
        alt = getattr(project, f"{slot}_alt").strip()
        if not (label and alt):
            continue
        desktop = resolve_diagram_variant(getattr(project, f"{slot}_image"))
        if desktop is None:
            continue
        figures.append(
            DiagramFigure(
                label=label,
                url=desktop.url,
                alt=alt,
                caption=getattr(project, f"{slot}_caption").strip(),
                bundled=desktop.bundled,
                width=desktop.width,
                height=desktop.height,
                mobile=resolve_diagram_variant(getattr(project, f"{slot}_mobile_image")),
            )
        )
    return figures
