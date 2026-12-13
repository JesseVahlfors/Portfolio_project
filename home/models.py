import logging
from functools import partial

from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.urls import reverse
from django.utils.text import slugify

from .markdown import validate_markdown_size
from .profile_images import delete_image, prepare_profile_upload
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
    def get_content(cls) -> "SiteContent":
        """Return the singleton row, or an unsaved default instance without writing."""
        instance = cls.objects.filter(pk=cls.SINGLETON_PK).first()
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
        if update_fields is None or "image" in update_fields:
            validate_pending_image(self.image)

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
    """Both image fields use the same default storage namespace."""
    return (
        Profile._base_manager.using(using).filter(profile_image=name).exists()
        or Project._base_manager.using(using).filter(image=name).exists()
    )
