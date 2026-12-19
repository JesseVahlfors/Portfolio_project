"""Server-side Markdown preview support for Django admin forms."""

from __future__ import annotations

import json
from urllib.parse import urlencode

from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseNotAllowed, JsonResponse, QueryDict
from django.http.request import RawPostDataException
from django.urls import path, reverse
from django.utils.html import format_html

from .markdown import (
    MAX_MARKDOWN_BYTES,
    render_markdown,
    validate_markdown_size,
)

MAX_PREVIEW_REQUEST_BYTES = (
    1024 * 1024
)  # 1 MiB (allows JSON/form serialization overhead)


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
        try:
            body = request.body
        except RawPostDataException as error:
            # CSRF processing may already have consumed a forged multipart body.
            raise ValueError("Unsupported preview content type.") from error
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
        except RecursionError as error:
            raise ValueError("Preview JSON is nested too deeply.") from error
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
            self.configure_preview(field, obj)
        return form

    def configure_preview(self, field, obj, *, mode=None):
        prefix = f"admin:{self.opts.app_label}_{self.opts.model_name}_markdown_preview"
        if obj is None or obj.pk is None:
            preview_url = reverse(prefix, current_app=self.admin_site.name)
        else:
            preview_url = reverse(
                f"{prefix}_object", args=[obj.pk], current_app=self.admin_site.name
            )
        if mode is not None:
            preview_url += "?" + urlencode({"mode": mode})
        field.widget.attrs.update(
            {
                "data-markdown-preview-field": self.markdown_field_name,
                "data-markdown-preview-url": preview_url,
                "data-markdown-max-bytes": str(MAX_MARKDOWN_BYTES),
            }
        )

    def render_preview(self, request, obj, markdown_text):
        validate_markdown_size(markdown_text)
        return render_markdown(markdown_text)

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

        obj = None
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
            rendered = self.render_preview(request, obj, markdown_text)
        except ValidationError as error:
            return JsonResponse({"error": error.messages[0]}, status=400)

        return JsonResponse({"html": str(rendered)}, status=200)
