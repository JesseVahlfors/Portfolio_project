"""Server-side Markdown preview support for Django admin forms."""

from __future__ import annotations

import json

from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.contrib.admin.widgets import AdminTextareaWidget
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseNotAllowed, JsonResponse, QueryDict
from django.urls import path, reverse
from django.utils.html import format_html

from .markdown import (
    MAX_MARKDOWN_BYTES,
    render_markdown,
    validate_markdown_size,
)
from .models import Profile, Project, SiteContent
from .project_links import validate_project_link

MAX_PREVIEW_REQUEST_BYTES = 1024 * 1024  # 1 MiB (allows JSON/form serialization overhead)


def _read_bounded_preview_body(request) -> bytes | None:
    """Read request body up to MAX_PREVIEW_REQUEST_BYTES; return None if oversized."""
    content_length = request.META.get("CONTENT_LENGTH")
    if content_length not in (None, ""):
        try:
            if int(content_length) > MAX_PREVIEW_REQUEST_BYTES:
                return None
        except ValueError:
            raise ValueError("Invalid Content-Length header.")

    if getattr(request, "_read_started", False):
        body = request.body
        return None if len(body) > MAX_PREVIEW_REQUEST_BYTES else body

    body = request.read(MAX_PREVIEW_REQUEST_BYTES + 1)
    if len(body) > MAX_PREVIEW_REQUEST_BYTES:
        return None
    return body


def _extract_markdown_payload(request, raw_body: bytes) -> str:
    """Parse JSON or form-encoded preview payload and return the Markdown text."""
    content_type = (request.content_type or "").split(";", 1)[0].strip().lower()
    if content_type == "application/json":
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Preview payload must be valid UTF-8 JSON.") from error
        if not isinstance(payload, dict) or not isinstance(
            payload.get("markdown", ""), str
        ):
            raise ValueError("Preview JSON must include a string 'markdown' field.")
        return payload.get("markdown", "")

    if content_type in {"", "application/x-www-form-urlencoded"}:
        try:
            data = QueryDict(raw_body, encoding="utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("Preview form payload must be valid UTF-8.") from error
        return data.get("markdown", "")

    raise ValueError("Unsupported preview content type.")


class MarkdownPreviewAdminMixin:
    """Shared server-side Markdown preview using the same renderer as public views."""

    markdown_field_name: str = ""
    markdown_preview_label: str = "Rendered Markdown preview"

    class Media:
        js = ("home/js/admin_markdown_preview.js",)
        css = {"all": ("home/css/admin_markdown_preview.css",)}

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if "rendered_markdown_preview" not in readonly:
            readonly.append("rendered_markdown_preview")
        return tuple(readonly)

    @admin.display(description="Rendered Markdown preview")
    def rendered_markdown_preview(self, obj):
        if obj is None or obj.pk is None:
            return format_html(
                '<div class="markdown-preview-panel markdown-content" '
                'data-markdown-preview-output="{}">'
                '<p class="markdown-preview-empty">'
                "Use Preview Markdown to inspect rendered output before saving."
                "</p></div>",
                self.markdown_field_name,
            )
        value = getattr(obj, self.markdown_field_name, "") or ""
        rendered = render_markdown(value)
        if not rendered:
            return format_html(
                '<div class="markdown-preview-panel markdown-content" '
                'data-markdown-preview-output="{}">'
                '<p class="markdown-preview-empty">No content yet.</p></div>',
                self.markdown_field_name,
            )
        return format_html(
            '<div class="markdown-preview-panel markdown-content" '
            'data-markdown-preview-output="{}">{}</div>',
            self.markdown_field_name,
            rendered,
        )

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj=obj, change=change, **kwargs)
        field = form.base_fields.get(self.markdown_field_name)
        if field is not None:
            info = (self.opts.app_label, self.opts.model_name)
            if obj is not None and obj.pk is not None:
                preview_url = reverse(
                    f"admin:{info[0]}_{info[1]}_markdown_preview_object",
                    args=[obj.pk],
                )
            else:
                preview_url = reverse(f"admin:{info[0]}_{info[1]}_markdown_preview")
            field.widget.attrs["data-markdown-preview-field"] = self.markdown_field_name
            field.widget.attrs["data-markdown-preview-url"] = preview_url
            field.widget.attrs["data-markdown-max-bytes"] = str(MAX_MARKDOWN_BYTES)
        return form

    def get_urls(self):
        info = (self.opts.app_label, self.opts.model_name)
        custom_urls = [
            path(
                "markdown-preview/",
                self.admin_site.admin_view(self.markdown_preview_view),
                name=f"{info[0]}_{info[1]}_markdown_preview",
            ),
            path(
                "<path:object_id>/markdown-preview/",
                self.admin_site.admin_view(self.markdown_preview_view),
                name=f"{info[0]}_{info[1]}_markdown_preview_object",
            ),
        ]
        return custom_urls + super().get_urls()

    def markdown_preview_view(self, request, object_id=None):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])

        if object_id is None:
            if not self.has_add_permission(request):
                raise PermissionDenied
        else:
            if not self.has_change_permission(request):
                raise PermissionDenied
            obj = self.get_object(request, unquote(object_id))
            if obj is None:
                raise Http404(f"{self.opts.verbose_name} does not exist.")
            if not self.has_change_permission(request, obj):
                raise PermissionDenied

        try:
            raw_body = _read_bounded_preview_body(request)
        except ValueError as error:
            return JsonResponse({"error": str(error)}, status=400)
        if raw_body is None:
            return JsonResponse(
                {"error": "Preview request body exceeds the 1 MiB limit."},
                status=413,
            )

        try:
            markdown_text = _extract_markdown_payload(request, raw_body)
        except ValueError as error:
            return JsonResponse({"error": str(error)}, status=400)

        try:
            validate_markdown_size(markdown_text)
        except ValidationError as error:
            return JsonResponse({"error": error.messages[0]}, status=400)

        return JsonResponse({"html": str(render_markdown(markdown_text))}, status=200)


@admin.register(Profile)
class ProfileAdmin(MarkdownPreviewAdminMixin, admin.ModelAdmin):
    markdown_field_name = "bio"
    fieldsets = (
        (
            "Identity",
            {
                "fields": (
                    "name",
                    "profile_image",
                    "professional_role",
                )
            },
        ),
        (
            "Homepage hero",
            {
                "fields": (
                    "hero_headline",
                    "introduction",
                )
            },
        ),
        (
            "About me",
            {
                "fields": (
                    "about_me_intro",
                    "bio",
                    "rendered_markdown_preview",
                    "skills",
                )
            },
        ),
        (
            "Contact & social",
            {
                "fields": (
                    "email",
                    "phone",
                    "linkedin",
                    "github",
                )
            },
        ),
    )


@admin.register(SiteContent)
class SiteContentAdmin(admin.ModelAdmin):
    actions = None
    list_display = ("__str__", "home_about_heading", "projects_heading")
    fieldsets = (
        (
            "Homepage sections",
            {
                "fields": (
                    "home_about_heading",
                    "home_projects_heading",
                    "home_projects_intro",
                    "home_contact_heading",
                    "home_contact_intro",
                )
            },
        ),
        (
            "Projects listing page",
            {
                "fields": (
                    "projects_heading",
                    "projects_intro",
                )
            },
        ),
        (
            "SEO",
            {
                "fields": (
                    "default_seo_description",
                    "home_seo_title",
                    "home_seo_description",
                    "projects_seo_title",
                    "projects_seo_description",
                )
            },
        ),
    )

    _TEXTAREA_FIELDS = frozenset(
        {
            "home_projects_intro",
            "home_contact_intro",
            "projects_intro",
            "default_seo_description",
            "home_seo_description",
            "projects_seo_description",
        }
    )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name in self._TEXTAREA_FIELDS:
            kwargs["widget"] = AdminTextareaWidget(attrs={"rows": 3})
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Project)
class ProjectAdmin(MarkdownPreviewAdminMixin, admin.ModelAdmin):
    markdown_field_name = "detail_description"
    list_display = ("title", "date_completed", "is_featured")
    list_editable = ("is_featured",)
    list_filter = ("is_featured", "date_completed")
    search_fields = ("title",)
    fieldsets = (
        (
            "Basic information",
            {
                "fields": (
                    "title",
                    "slug",
                    "date_completed",
                    "is_featured",
                )
            },
        ),
        (
            "Project card",
            {
                "fields": (
                    "image",
                    "list_summary",
                )
            },
        ),
        (
            "Project detail",
            {
                "fields": (
                    "hero_text",
                    "detail_description",
                    "rendered_markdown_preview",
                    "skills",
                )
            },
        ),
        (
            "External links",
            {
                "fields": (
                    "link",
                    "project_github",
                    "pypi_url",
                )
            },
        ),
        (
            "SEO",
            {
                "fields": (
                    "seo_title",
                    "seo_description",
                )
            },
        ),
    )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "link":
            # Use a text input and validate the raw submitted value, without
            # URLField's scheme inference or CharField's whitespace stripping.
            kwargs["strip"] = False
            kwargs["validators"] = [validate_project_link]
        elif db_field.name == "seo_description":
            kwargs["widget"] = AdminTextareaWidget(attrs={"rows": 3})
        return super().formfield_for_dbfield(db_field, request, **kwargs)
