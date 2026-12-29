import logging
from functools import partial
from uuid import UUID, uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    MaxValueValidator,
    ProhibitNullCharactersValidator,
    RegexValidator,
)
from django.db import models, router, transaction
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.text import slugify

from .markdown import (
    WorkflowMarkdownMode,
    validate_markdown_size,
    validate_workflow_markdown,
)
from .profile_images import delete_image, prepare_profile_upload
from .project_diagrams import (
    DIAGRAM_FILE_FIELDS,
    DIAGRAM_SLOTS,
    DIAGRAM_UPLOAD_DIRECTORY,
    DiagramFileField,
    diagram_figures,
    diagram_slot_fields,
    validate_diagram,
)
from .project_links import PROJECT_LINK_MAX_LENGTH, validate_project_link
from .validators import validate_pending_image

logger = logging.getLogger(__name__)

DEFAULT_PROFESSIONAL_ROLE = "Software Developer"
DEFAULT_HOME_ABOUT_HEADING = "ABOUT ME"
DEFAULT_HOME_PROJECTS_HEADING = "PROJECTS"
DEFAULT_HOME_PROJECTS_INTRO = "Here are some of the projects that I have worked on."
DEFAULT_HOME_CONTACT_HEADING = "CONTACT"
DEFAULT_HOME_CONTACT_INTRO = (
    "If you have any questions or would like to work together, "
    "send me a message and I’ll get back to you."
)
DEFAULT_PROJECTS_HEADING = "PROJECTS"
DEFAULT_PROJECTS_INTRO = (
    "A collection of projects I've built while developing my skills in "
    "software development, from backend applications and APIs to "
    "full-stack web projects and interactive applications."
)
DEFAULT_SEO_DESCRIPTION = (
    "Welcome to the portfolio of Jesse Vahlfors, a software developer."
)
DEFAULT_HOME_SEO_TITLE = "Home"
DEFAULT_PROJECTS_SEO_TITLE = "Projects"
DEFAULT_WORKFLOWS_SEO_TITLE = "AI Workflows"
DEFAULT_WORKFLOWS_SEO_DESCRIPTION = "AI workflows presented in this portfolio."
SEO_TITLE_LIMIT = 120
SEO_DESCRIPTION_LIMIT = 160


def _seo_override(value: str | None, limit: int) -> str:
    value = (value or "").strip()
    if len(value) > limit:
        return ""
    return " ".join(value.split())


def _normalize_outer_whitespace(instance, field_names, update_fields=None):
    deferred = instance.get_deferred_fields()
    for field_name in field_names:
        if update_fields is not None and field_name not in update_fields:
            continue
        if field_name in deferred:
            continue
        value = getattr(instance, field_name)
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed != value:
                setattr(instance, field_name, trimmed)


class Profile(models.Model):
    EDITORIAL_TEXT_FIELDS = ("professional_role", "hero_headline")

    # Basic information
    name = models.CharField(max_length=100)

    profile_image = models.ImageField(
        upload_to="profile_images",
        blank=True,
        null=True,
        help_text="Profile image displayed on the portfolio site.",
    )

    professional_role = models.CharField(
        max_length=100,
        blank=True,
        default=DEFAULT_PROFESSIONAL_ROLE,
        verbose_name="Professional role",
        help_text=(
            "Plain-text role title (max 100 characters). "
            "Defaults to 'Software Developer' if left blank."
        ),
    )

    # Homepage content
    hero_headline = models.CharField(
        max_length=150,
        blank=True,
        default="",
        verbose_name="Hero headline",
        help_text=(
            "Optional plain-text hero heading (max 150 characters). "
            "Leave blank to use the default greeting with your name."
        ),
    )

    bio = models.TextField(
        help_text=(
            "Bio displayed on the portfolio home page. Supports restricted Markdown "
            "(headings H2–H6, lists, emphasis, links, images, code, tables); "
            "raw HTML is disabled. Maximum 100 KiB UTF-8."
        )
    )

    introduction = models.TextField(
        blank=True,
        null=True,
        help_text="Short intro displayed in the homepage hero section below the headline.",
    )

    # About page content
    about_me_intro = models.TextField(
        blank=True,
        null=True,
        help_text="Short intro displayed at the top of the homepage About Me section.",
    )

    skills = models.TextField(
        blank=True, null=True, help_text="List of skills or technologies."
    )

    # Contact information
    email = models.EmailField()

    phone = models.CharField(
        max_length=15, blank=True, null=True, help_text="Contact phone number."
    )

    # External profiles
    linkedin = models.URLField(
        blank=True, null=True, help_text="Link to LinkedIn profile."
    )

    github = models.URLField(blank=True, null=True, help_text="Link to GitHub profile.")

    @property
    def effective_professional_role(self) -> str:
        role = (self.professional_role or "").strip()
        return role or DEFAULT_PROFESSIONAL_ROLE

    @classmethod
    def from_db(cls, db, field_names, values):
        profile = super().from_db(db, field_names, values)
        if "profile_image" in field_names:
            profile._loaded_image_name = profile.profile_image.name or ""
        return profile

    def refresh_from_db(self, using=None, fields=None, from_queryset=None):
        if fields is not None:
            fields = tuple(fields)
        super().refresh_from_db(using, fields, from_queryset)
        if (
            fields is None or "profile_image" in fields
        ) and "profile_image" not in self.get_deferred_fields():
            self._loaded_image_name = self.profile_image.name or ""

    def clean_fields(self, exclude=None):
        excluded = set(exclude or ())
        _normalize_outer_whitespace(
            self,
            [f for f in self.EDITORIAL_TEXT_FIELDS if f not in excluded],
        )
        super().clean_fields(exclude=exclude)

    def clean(self):
        errors = {}
        try:
            validate_pending_image(self.profile_image)
        except ValidationError as error:
            errors.update(error.error_dict)
        try:
            validate_markdown_size(self.bio)
        except ValidationError as error:
            errors["bio"] = error.error_list
        if errors:
            raise ValidationError(errors)

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None
    ):
        if update_fields is not None:
            update_fields = frozenset(update_fields)
        _normalize_outer_whitespace(
            self, self.EDITORIAL_TEXT_FIELDS, update_fields=update_fields
        )
        using = using or router.db_for_write(type(self), instance=self)
        if (update_fields is not None and "profile_image" not in update_fields) or (
            "profile_image" in self.get_deferred_fields()
            and using == self._state.db
            and not force_insert
            and update_fields is None
        ):
            return super().save(
                force_insert=force_insert,
                force_update=force_update,
                using=using,
                update_fields=update_fields,
            )

        image = self.profile_image
        upload = (
            prepare_profile_upload(image) if image and not image._committed else None
        )
        objects = type(self)._base_manager.using(using)
        with transaction.atomic(using=using):
            previous_row = None
            if self.pk is not None:
                previous_row = (
                    objects.select_for_update()
                    .filter(pk=self.pk)
                    .values_list("profile_image")
                    .first()
                )
            previous_name = (previous_row[0] or "") if previous_row else ""

            uploaded_name = None
            try:
                if upload is not None:
                    key, content = upload
                    uploaded_name = image.storage.save(
                        key, content, max_length=image.field.max_length
                    )
                    self.profile_image = uploaded_name
                elif (
                    previous_row is not None
                    and not self._state.adding
                    and using == self._state.db
                    and hasattr(self, "_loaded_image_name")
                    and (image.name or "") == self._loaded_image_name
                    and (image.name or "") != previous_name
                ):
                    # A copy edit on a stale instance must preserve the newer image.
                    self.profile_image = previous_name

                super().save(
                    force_insert=force_insert,
                    force_update=force_update,
                    using=using,
                    update_fields=update_fields,
                )
                new_name = self.profile_image.name or ""
                if previous_name and previous_name != new_name:
                    transaction.on_commit(
                        partial(
                            self._delete_superseded_image,
                            image.storage,
                            previous_name,
                            using,
                        ),
                        using=using,
                    )
            except Exception:
                # The atomic block has not committed. A fresh key is safe to
                # remove here. Outer rollbacks are handled by orphan reporting.
                self.profile_image = image
                if uploaded_name:
                    delete_image(image.storage, uploaded_name)
                raise

        self._loaded_image_name = new_name

    @staticmethod
    def _delete_superseded_image(storage, name, using):
        try:
            if not image_is_referenced(name, using):
                delete_image(storage, name)
        except Exception:
            logger.exception(
                "Could not check references to superseded profile image %s", name
            )

    def __str__(self):
        return self.name


class SiteContent(models.Model):
    SINGLETON_PK = 1
    EDITORIAL_TEXT_FIELDS = (
        "home_about_heading",
        "home_projects_heading",
        "home_projects_intro",
        "home_contact_heading",
        "home_contact_intro",
        "projects_heading",
        "projects_intro",
        "default_seo_description",
        "home_seo_title",
        "home_seo_description",
        "projects_seo_title",
        "projects_seo_description",
        "workflows_seo_title",
        "workflows_seo_description",
    )

    id = models.PositiveSmallIntegerField(
        primary_key=True, default=SINGLETON_PK, editable=False
    )

    # Homepage sections
    home_about_heading = models.CharField(
        max_length=80,
        default=DEFAULT_HOME_ABOUT_HEADING,
        verbose_name="About Me section heading",
        help_text=(
            "Plain-text heading for the homepage About Me section "
            "(max 80 characters)."
        ),
    )
    home_projects_heading = models.CharField(
        max_length=80,
        default=DEFAULT_HOME_PROJECTS_HEADING,
        verbose_name="Projects section heading",
        help_text=(
            "Plain-text heading for the homepage Projects section "
            "(max 80 characters)."
        ),
    )
    home_projects_intro = models.CharField(
        max_length=500,
        default=DEFAULT_HOME_PROJECTS_INTRO,
        verbose_name="Projects section intro",
        help_text=(
            "Plain-text intro for the homepage Projects section "
            "(max 500 characters)."
        ),
    )
    home_contact_heading = models.CharField(
        max_length=80,
        default=DEFAULT_HOME_CONTACT_HEADING,
        verbose_name="Contact section heading",
        help_text=(
            "Plain-text heading for the homepage Contact section "
            "(max 80 characters)."
        ),
    )
    home_contact_intro = models.CharField(
        max_length=500,
        default=DEFAULT_HOME_CONTACT_INTRO,
        verbose_name="Contact section intro",
        help_text=(
            "Plain-text intro for the homepage Contact section "
            "(max 500 characters)."
        ),
    )

    # Projects listing page
    projects_heading = models.CharField(
        max_length=80,
        default=DEFAULT_PROJECTS_HEADING,
        verbose_name="Projects page heading",
        help_text=(
            "Plain-text heading for the Projects listing page "
            "(max 80 characters)."
        ),
    )
    projects_intro = models.CharField(
        max_length=500,
        default=DEFAULT_PROJECTS_INTRO,
        verbose_name="Projects page intro",
        help_text=(
            "Plain-text intro for the Projects listing page "
            "(max 500 characters)."
        ),
    )

    # SEO
    default_seo_description = models.CharField(
        max_length=SEO_DESCRIPTION_LIMIT,
        default=DEFAULT_SEO_DESCRIPTION,
        verbose_name="Default SEO description",
        help_text=(
            "Plain-text fallback meta description used when a page-specific "
            "description is blank (max 160 characters)."
        ),
    )
    home_seo_title = models.CharField(
        max_length=SEO_TITLE_LIMIT,
        blank=True,
        default="",
        verbose_name="Home SEO title",
        help_text=(
            "Optional full plain-text HTML page title for the homepage (max 120 characters). "
            "Leave blank to use 'Home'."
        ),
    )
    home_seo_description = models.CharField(
        max_length=SEO_DESCRIPTION_LIMIT,
        blank=True,
        default="",
        verbose_name="Home SEO description",
        help_text=(
            "Optional plain-text meta description for the homepage "
            "(max 160 characters). Leave blank to use the default SEO description."
        ),
    )
    projects_seo_title = models.CharField(
        max_length=SEO_TITLE_LIMIT,
        blank=True,
        default="",
        verbose_name="Projects SEO title",
        help_text=(
            "Optional full plain-text HTML page title for the Projects listing page "
            "(max 120 characters). Leave blank to use 'Projects'."
        ),
    )
    projects_seo_description = models.CharField(
        max_length=SEO_DESCRIPTION_LIMIT,
        blank=True,
        default="",
        verbose_name="Projects SEO description",
        help_text=(
            "Optional plain-text meta description for the Projects listing page "
            "(max 160 characters). Leave blank to use the default SEO description."
        ),
    )

    home_proof_project = models.ForeignKey(
        "Project",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="+",
        verbose_name="Homepage proof project",
        help_text="Select any project. Clear the selection to hide the proof card.",
    )

    workflows_seo_title = models.CharField(
        max_length=SEO_TITLE_LIMIT,
        blank=True,
        default="",
        verbose_name="AI Workflows SEO title",
        help_text="Optional full plain-text page title (max 120 characters).",
    )
    workflows_seo_description = models.CharField(
        max_length=SEO_DESCRIPTION_LIMIT,
        blank=True,
        default="",
        verbose_name="AI Workflows SEO description",
        help_text="Optional plain-text meta description (max 160 characters).",
    )

    class Meta:
        verbose_name = "Site content"
        verbose_name_plural = "Site content"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(pk=1),
                name="home_sitecontent_singleton_pk",
            )
        ]

    @classmethod
    def get_content(cls, *, with_proof_project=False) -> "SiteContent":
        """Return the singleton row, or an unsaved default instance without writing."""
        content = cls.objects.filter(pk=cls.SINGLETON_PK)
        if with_proof_project:
            content = content.select_related("home_proof_project")
        instance = content.first()
        if instance is not None:
            return instance
        return cls(pk=cls.SINGLETON_PK)

    @property
    def effective_default_seo_description(self) -> str:
        return (
            _seo_override(self.default_seo_description, SEO_DESCRIPTION_LIMIT)
            or DEFAULT_SEO_DESCRIPTION
        )

    @property
    def effective_home_seo_title(self) -> str:
        return (
            _seo_override(self.home_seo_title, SEO_TITLE_LIMIT)
            or DEFAULT_HOME_SEO_TITLE
        )

    @property
    def effective_home_seo_description(self) -> str:
        return (
            _seo_override(self.home_seo_description, SEO_DESCRIPTION_LIMIT)
            or self.effective_default_seo_description
        )

    @property
    def effective_projects_seo_title(self) -> str:
        return (
            _seo_override(self.projects_seo_title, SEO_TITLE_LIMIT)
            or DEFAULT_PROJECTS_SEO_TITLE
        )

    @property
    def effective_projects_seo_description(self) -> str:
        return (
            _seo_override(self.projects_seo_description, SEO_DESCRIPTION_LIMIT)
            or self.effective_default_seo_description
        )

    @property
    def effective_workflows_seo_title(self) -> str:
        return (
            _seo_override(self.workflows_seo_title, SEO_TITLE_LIMIT)
            or DEFAULT_WORKFLOWS_SEO_TITLE
        )

    @property
    def effective_workflows_seo_description(self) -> str:
        return (
            _seo_override(self.workflows_seo_description, SEO_DESCRIPTION_LIMIT)
            or DEFAULT_WORKFLOWS_SEO_DESCRIPTION
        )

    def clean_fields(self, exclude=None):
        excluded = set(exclude or ())
        _normalize_outer_whitespace(
            self,
            [f for f in self.EDITORIAL_TEXT_FIELDS if f not in excluded],
        )
        super().clean_fields(exclude=exclude)

    def clean(self):
        if self.pk not in (None, self.SINGLETON_PK):
            raise ValidationError(
                "SiteContent is a singleton and must use primary key 1."
            )

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None
    ):
        if update_fields is not None:
            update_fields = frozenset(update_fields)
        if self.pk is None:
            self.pk = self.SINGLETON_PK
        _normalize_outer_whitespace(
            self, self.EDITORIAL_TEXT_FIELDS, update_fields=update_fields
        )
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    def __str__(self):
        return "Site content"


class Project(models.Model):
    EDITORIAL_TEXT_FIELDS = ("seo_title", "seo_description")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(diagram_1_mobile_image="") | ~models.Q(diagram_1_image=""),
                name="project_diagram_1_mobile_requires_desktop",
            ),
            models.CheckConstraint(
                condition=models.Q(diagram_2_mobile_image="") | ~models.Q(diagram_2_image=""),
                name="project_diagram_2_mobile_requires_desktop",
            ),
        ]

    # Basic project information
    title = models.CharField(max_length=200)

    slug = models.SlugField(
        unique=True,
        max_length=200,
        blank=True,
        null=True,
        help_text="URL slug for the project's detail page (auto-generated if left empty).",
    )

    date_completed = models.DateField()

    is_featured = models.BooleanField(
        default=False,
        help_text="Display this project in the featured projects section.",
    )

    # Project card / listing
    list_summary = models.TextField(
        blank=True, null=True, help_text="Short blurb shown in the project list/grid."
    )

    image = models.ImageField(
        upload_to="project_images",
        blank=True,
        null=True,
        help_text="Optional thumbnail image for the project page or project list.",
    )

    diagram_1_label = models.CharField(max_length=60, blank=True)
    diagram_1_image = DiagramFileField(upload_to=DIAGRAM_UPLOAD_DIRECTORY, blank=True)
    diagram_1_image_geometry = models.JSONField(default=dict, db_default={}, editable=False)
    diagram_1_mobile_image = DiagramFileField(
        upload_to=DIAGRAM_UPLOAD_DIRECTORY, blank=True, db_default="",
    )
    diagram_1_mobile_image_geometry = models.JSONField(default=dict, db_default={}, editable=False)
    diagram_1_caption = models.CharField(max_length=300, blank=True)
    diagram_1_alt = models.CharField(max_length=300, blank=True, verbose_name="Diagram 1 alt text")

    diagram_2_label = models.CharField(max_length=60, blank=True)
    diagram_2_image = DiagramFileField(upload_to=DIAGRAM_UPLOAD_DIRECTORY, blank=True)
    diagram_2_image_geometry = models.JSONField(default=dict, db_default={}, editable=False)
    diagram_2_mobile_image = DiagramFileField(
        upload_to=DIAGRAM_UPLOAD_DIRECTORY, blank=True, db_default="",
    )
    diagram_2_mobile_image_geometry = models.JSONField(default=dict, db_default={}, editable=False)
    diagram_2_caption = models.CharField(max_length=300, blank=True)
    diagram_2_alt = models.CharField(max_length=300, blank=True, verbose_name="Diagram 2 alt text")

    # Project detail page
    hero_text = models.TextField(
        blank=True,
        null=True,
        help_text="Hero section intro shown at the top of the project detail page.",
    )

    detail_description = models.TextField(
        help_text=(
            "Full project description for the project detail page. Supports restricted "
            "Markdown (headings H2–H6, lists, emphasis, links, images, code, tables); "
            "raw HTML is disabled. Maximum 100 KiB UTF-8."
        ),
        blank=True,
        null=True,
    )

    skills = models.TextField(
        blank=True, null=True, help_text="Skills or technologies used in this project."
    )

    # External links
    link = models.CharField(
        max_length=PROJECT_LINK_MAX_LENGTH,
        blank=True,
        null=True,
        validators=[validate_project_link],
        help_text="Absolute HTTP/HTTPS URL or safe root-relative path (e.g. /JSON_parser/).",
    )

    project_github = models.URLField(
        blank=True,
        null=True,
        help_text="Link to the GitHub repository for this project.",
    )

    pypi_url = models.URLField(
        blank=True,
        null=True,
        help_text="Link to the project's PyPI package (if applicable).",
    )

    # SEO
    seo_title = models.CharField(
        max_length=SEO_TITLE_LIMIT,
        blank=True,
        default="",
        verbose_name="SEO title",
        help_text=(
            "Optional full plain-text HTML page title for this project page "
            "(max 120 characters). Leave blank to use the default project title format."
        ),
    )

    seo_description = models.CharField(
        max_length=SEO_DESCRIPTION_LIMIT,
        blank=True,
        default="",
        verbose_name="SEO description",
        help_text=(
            "Optional plain-text meta description for this project page "
            "(max 160 characters). Leave blank to generate from the project description."
        ),
    )

    @property
    def effective_seo_title_override(self) -> str:
        return _seo_override(self.seo_title, SEO_TITLE_LIMIT)

    @property
    def effective_seo_description_override(self) -> str:
        return _seo_override(self.seo_description, SEO_DESCRIPTION_LIMIT)

    def get_absolute_url(self):
        return reverse("home/project_detail", args=[self.slug])

    @property
    def public_detail_url(self):
        try:
            return self.get_absolute_url() if self.slug else ""
        except NoReverseMatch:
            return ""

    @property
    def diagrams(self):
        return diagram_figures(self)

    @property
    def skill_tags(self) -> list[str]:
        return [skill.strip() for skill in (self.skills or "").split(",") if skill.strip()]

    def clean_fields(self, exclude=None):
        excluded = set(exclude or ())
        _normalize_outer_whitespace(
            self,
            [f for f in self.EDITORIAL_TEXT_FIELDS if f not in excluded],
        )
        super().clean_fields(exclude=exclude)

    def clean(self):
        errors = {}
        try:
            validate_pending_image(self.image)
        except ValidationError as error:
            errors.update(error.error_dict)
        try:
            validate_markdown_size(self.detail_description)
        except ValidationError as error:
            errors["detail_description"] = error.error_list
        for slot in DIAGRAM_SLOTS:
            errors.update(validate_diagram(self, slot))
        if errors:
            raise ValidationError(errors)

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None
    ):
        using = using or router.db_for_write(type(self), instance=self)
        if update_fields is not None:
            update_fields = frozenset(update_fields)
        elif not force_insert and using == self._state.db:
            deferred = self.get_deferred_fields()
            if deferred:
                # Preserve Django's partial save for deferred instances so we can
                # include the companion geometry when the file is being saved.
                loaded = frozenset(
                    field.attname for field in self._meta.concrete_fields
                    if not field.primary_key and field.attname not in deferred
                )
                if loaded:
                    update_fields = loaded
        _normalize_outer_whitespace(
            self, self.EDITORIAL_TEXT_FIELDS, update_fields=update_fields
        )
        if update_fields is None or "image" in update_fields:
            validate_pending_image(self.image)
        errors = {}
        saved = {}
        if update_fields is not None and self.pk is not None:
            missing = {
                field
                for slot in DIAGRAM_SLOTS
                if not update_fields.isdisjoint(diagram_slot_fields(slot))
                for field in diagram_slot_fields(slot)
                if field not in update_fields
            }
            if missing:
                saved = type(self)._base_manager.using(using).filter(pk=self.pk).values(
                    *missing
                ).first() or {}
        for slot in DIAGRAM_SLOTS:
            if update_fields is None or not update_fields.isdisjoint(diagram_slot_fields(slot)):
                errors.update(validate_diagram(self, slot, saved))
        if errors:
            raise ValidationError(errors)
        if update_fields is not None:
            update_fields |= {
                self._meta.get_field(name).geometry_field
                for name in DIAGRAM_FILE_FIELDS if name in update_fields
            }

        if not self.slug:
            base_slug = slugify(self.title) or "project"
            slug = base_slug
            counter = 1
            while Project.objects.filter(slug=slug).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    def __str__(self):
        return self.title


def image_is_referenced(name, using):
    """Protect referenced profile and project media from orphan inventory."""
    return (
        Profile._base_manager.using(using).filter(profile_image=name).exists()
        or Project._base_manager.using(using).filter(
            models.Q(
                ("image", name),
                *((field, name) for field in DIAGRAM_FILE_FIELDS),
                _connector=models.Q.OR,
            )
        ).exists()
    )


WORKFLOW_POSITION_MAX = 1_000_000
WORKFLOW_POSITION_STEP = 10
WORKFLOW_IMAGE_PREFIX = "workflow_images/uploads/"
WORKFLOW_OVERVIEW_FIELDS = (
    "overview_intro",
    "overview_heading_1", "overview_description_1",
    "overview_heading_2", "overview_description_2",
    "overview_heading_3", "overview_description_3",
)


class WorkflowBlock(models.Model):
    class Type(models.TextChoices):
        HEADING = "heading", "Heading"
        MARKDOWN = "markdown", "Markdown"
        IMAGE = "image", "Image"
        OVERVIEW = "overview", "Workflow Overview"

    class ImageLayout(models.TextChoices):
        STANDARD = "standard", "Standard"
        WIDE = "wide", "Wide"
        PAIRED = "paired", "Paired"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    block_type = models.CharField(max_length=8, choices=Type.choices)
    position = models.PositiveIntegerField(
        validators=[MaxValueValidator(WORKFLOW_POSITION_MAX)],
        help_text="Position from 0 to 1,000,000. New blocks can append automatically.",
    )
    is_visible = models.BooleanField(default=True)

    heading_text = models.CharField(
        max_length=150,
        blank=True,
        validators=[ProhibitNullCharactersValidator()],
        help_text="Plain text for a heading block. Maximum 150 characters.",
    )
    heading_level = models.PositiveSmallIntegerField(
        choices=[(2, "H2"), (3, "H3")],
        blank=True,
        null=True,
    )
    body_markdown = models.TextField(
        blank=True,
        help_text=(
            "Markdown for a Markdown block or a paired image. Markdown blocks allow "
            "H4 through H6 headings. Paired images allow no headings. "
            "Use separate image blocks for images. Maximum 100 KiB UTF-8."
        ),
    )
    image_key = models.CharField(
        max_length=255,
        blank=True,
        editable=False,
        validators=[
            RegexValidator(
                regex=rf"\A{WORKFLOW_IMAGE_PREFIX}[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\Z",
                message="Use a service-managed image key in the Workflow uploads directory.",
                code="invalid_workflow_image_key",
            ),
        ],
    )
    image_alt = models.CharField(
        max_length=250,
        blank=True,
        validators=[ProhibitNullCharactersValidator()],
        help_text="Plain text describing the image. Maximum 250 characters.",
    )
    image_caption = models.CharField(
        max_length=500,
        blank=True,
        validators=[ProhibitNullCharactersValidator()],
        help_text="Optional plain-text caption. Maximum 500 characters.",
    )
    image_layout = models.CharField(
        max_length=8, choices=ImageLayout.choices, blank=True
    )
    # Database defaults also cover inserts by the previous release before publication.
    overview_intro = models.CharField(
        "Introduction", max_length=500, blank=True, default="", db_default="",
        validators=[ProhibitNullCharactersValidator()],
    )
    overview_heading_1 = models.CharField(
        "Heading 1", max_length=100, blank=True, default="", db_default="",
        validators=[ProhibitNullCharactersValidator()],
    )
    overview_description_1 = models.CharField(
        "Description 1", max_length=300, blank=True, default="", db_default="",
        validators=[ProhibitNullCharactersValidator()],
    )
    overview_heading_2 = models.CharField(
        "Heading 2", max_length=100, blank=True, default="", db_default="",
        validators=[ProhibitNullCharactersValidator()],
    )
    overview_description_2 = models.CharField(
        "Description 2", max_length=300, blank=True, default="", db_default="",
        validators=[ProhibitNullCharactersValidator()],
    )
    overview_heading_3 = models.CharField(
        "Heading 3", max_length=100, blank=True, default="", db_default="",
        validators=[ProhibitNullCharactersValidator()],
    )
    overview_description_3 = models.CharField(
        "Description 3", max_length=300, blank=True, default="", db_default="",
        validators=[ProhibitNullCharactersValidator()],
    )

    class Meta:
        ordering = ("position", "created_at", "id")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(position__range=(0, WORKFLOW_POSITION_MAX)),
                name="home_workflowblock_position_range",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(block_type="heading", heading_level__in=(2, 3))
                        & models.Q(heading_level__isnull=False, body_markdown="")
                        & ~models.Q(heading_text="")
                    )
                    | (
                        models.Q(
                            block_type="markdown",
                            heading_level__isnull=True,
                            heading_text="",
                        )
                        & ~models.Q(body_markdown="")
                    )
                    | models.Q(
                        block_type="overview", heading_level__isnull=True,
                        heading_text="", body_markdown="",
                    )
                )
                & models.Q(
                    image_key="", image_alt="", image_caption="", image_layout=""
                )
                | (
                    models.Q(
                        block_type="image", heading_level__isnull=True, heading_text=""
                    )
                    & ~models.Q(image_key="")
                    & ~models.Q(image_alt="")
                    & (
                        (models.Q(image_layout="paired") & ~models.Q(body_markdown=""))
                        | models.Q(
                            image_layout__in=("standard", "wide"), body_markdown=""
                        )
                    )
                ),
                name="home_workflowblock_fields_match_type",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        models.Q(block_type="overview"),
                        *(~models.Q(**{field: ""}) for field in WORKFLOW_OVERVIEW_FIELDS),
                    )
                    | (
                        ~models.Q(block_type="overview")
                        & models.Q(**dict.fromkeys(WORKFLOW_OVERVIEW_FIELDS, ""))
                    )
                ),
                name="home_workflowblock_overview_fields",
            ),
            models.UniqueConstraint(
                fields=("block_type",), condition=models.Q(block_type="overview"),
                name="home_workflowblock_one_overview",
            ),
        ]

    @property
    def anchor(self) -> str | None:
        if self.block_type == self.Type.HEADING:
            return f"wf-section-{self.pk}"
        return None

    @property
    def overview_items(self):
        return (
            (self.overview_heading_1, self.overview_description_1),
            (self.overview_heading_2, self.overview_description_2),
            (self.overview_heading_3, self.overview_description_3),
        )

    @classmethod
    def next_position(cls, *, using=None) -> int:
        """Append after all blocks in the shared collection, including hidden blocks."""
        highest = cls.objects.using(using).aggregate(highest=models.Max("position"))[
            "highest"
        ]
        position = (highest if highest is not None else 0) + WORKFLOW_POSITION_STEP
        if position > WORKFLOW_POSITION_MAX:
            raise ValidationError(
                {
                    "position": ValidationError(
                        "Cannot append within the position limit. Choose an explicit position "
                        "from 0 to 1,000,000.",
                        code="workflow_position_overflow",
                    ),
                }
            )
        return position

    def clean_fields(self, exclude=None):
        excluded = set(exclude or ())
        errors = {}
        for field in ("position", "heading_level"):
            if field in excluded:
                continue
            value = getattr(self, field)
            if value is not None and type(value) is not int:
                errors[field] = ValidationError("Enter an integer.", code="invalid")
        if "image_key" not in excluded and not isinstance(self.image_key, str):
            errors["image_key"] = ValidationError(
                "Use a service-managed image key.", code="invalid_workflow_image_key"
            )
        if self._state.adding and self.position is None:
            excluded.add("position")
        try:
            super().clean_fields(exclude=excluded | errors.keys())
        except ValidationError as error:
            errors.update(error.error_dict)
        if errors:
            raise ValidationError(errors)

    def clean(self, *, using=None, check_persisted_type=True):
        errors = {}
        using = using or router.db_for_write(type(self), instance=self)
        if check_persisted_type and isinstance(self.pk, UUID):
            persisted_type = (
                type(self)
                ._base_manager.using(using)
                .filter(pk=self.pk)
                .values_list("block_type", flat=True)
                .first()
            )
            if persisted_type is not None and persisted_type != self.block_type:
                errors["block_type"] = ValidationError(
                    "The type of an existing block cannot change.",
                    code="immutable_workflow_block_type",
                )

        if self.block_type == self.Type.HEADING:
            required_text = ("heading_text",)
            allowed = {"heading_text", "heading_level"}
            markdown_mode = None
            if self.heading_level is None:
                errors["heading_level"] = ValidationError(
                    "Choose H2 or H3.", code="required"
                )
        elif self.block_type == self.Type.MARKDOWN:
            required_text = ()
            allowed = {"body_markdown"}
            markdown_mode = WorkflowMarkdownMode.MARKDOWN
        elif self.block_type == self.Type.IMAGE:
            required_text = ("image_alt", "image_key")
            allowed = {"image_key", "image_alt", "image_caption", "image_layout"}
            markdown_mode = None
            if not self.image_layout:
                errors["image_layout"] = ValidationError(
                    "Choose an image layout.", code="required"
                )
            if self.image_layout == self.ImageLayout.PAIRED:
                allowed.add("body_markdown")
                markdown_mode = WorkflowMarkdownMode.IMAGE_COMPANION
        elif self.block_type == self.Type.OVERVIEW:
            required_text = WORKFLOW_OVERVIEW_FIELDS
            allowed = set(required_text)
            markdown_mode = None
        else:
            if errors:
                raise ValidationError(errors)
            return

        for field in required_text:
            value = getattr(self, field)
            if value is None or (isinstance(value, str) and not value.strip()):
                errors[field] = ValidationError(
                    "This field is required.", code="required"
                )
        for field in (
            "heading_text",
            "heading_level",
            "body_markdown",
            "image_key",
            "image_alt",
            "image_caption",
            "image_layout",
            *WORKFLOW_OVERVIEW_FIELDS,
        ):
            if field not in allowed and getattr(self, field) not in ("", None):
                errors[field] = ValidationError(
                    "Leave this field empty for this block type and layout.",
                    code="irrelevant_workflow_block_field",
                )
        if markdown_mode is not None:
            try:
                validate_workflow_markdown(self.body_markdown, mode=markdown_mode)
            except ValidationError as error:
                errors["body_markdown"] = error
        if errors:
            raise ValidationError(errors)

    def save(
        self, *, force_insert=False, force_update=False, using=None, update_fields=None
    ):
        using = using or router.db_for_write(type(self), instance=self)
        self.clean_fields()
        self.clean(using=using)
        if self.position is None:
            self.position = self.next_position(using=using)
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


class WorkflowPageRevision(models.Model):
    class Action(models.TextChoices):
        BASELINE = "baseline", "Baseline"
        ADD = "add", "Add block"
        CHANGE = "change", "Change block"
        REORDER = "reorder", "Reorder blocks"
        DELETE = "delete", "Delete block"
        RESTORE = "restore", "Restore revision"

    number = models.PositiveBigIntegerField(primary_key=True, editable=False)
    payload = models.JSONField(editable=False)
    digest = models.CharField(max_length=64, editable=False)
    payload_bytes = models.PositiveIntegerField(editable=False)
    markdown_bytes = models.PositiveIntegerField(editable=False)
    block_count = models.PositiveIntegerField(editable=False)
    image_count = models.PositiveIntegerField(editable=False)
    action = models.CharField(max_length=8, choices=Action.choices, editable=False)
    summary = models.CharField(max_length=200, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, editable=False
    )
    actor_username = models.CharField(max_length=150, blank=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ("-number",)
        default_permissions = ()

    def save(self, *args, **kwargs):
        if args or not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields"):
            raise ValidationError("Workflow revisions are append-only.")
        kwargs["force_insert"] = True
        super().save(**kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Workflow revisions are retained.")


class WorkflowPageState(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    current_revision = models.OneToOneField(
        WorkflowPageRevision, on_delete=models.PROTECT, editable=False
    )
    content_updated_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=models.Q(pk=1), name="home_workflowpagestate_singleton"
            ),
        ]


WORKFLOW_CHECKPOINT_NAME_MAX = 100


class WorkflowCheckpoint(models.Model):
    name = models.CharField(
        max_length=WORKFLOW_CHECKPOINT_NAME_MAX, unique=True, editable=False
    )
    revision = models.ForeignKey(
        WorkflowPageRevision, on_delete=models.PROTECT, editable=False,
        related_name="checkpoints",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, editable=False
    )
    actor_username = models.CharField(max_length=150, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ("-created_at", "-pk")
        default_permissions = ()
