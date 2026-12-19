"""Check model authority before Django admin attempts an object lookup."""

from django.contrib import admin
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.views import shortcut
from django.core.exceptions import PermissionDenied
from django.http import Http404


class ModelPermissionAdminMixin:
    """Keep Django's object checks, but reject unauthorized models first."""

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if object_id is not None:
            if request.method == "POST":
                allowed = (
                    self.has_add_permission(request)
                    if self.save_as and "_saveasnew" in request.POST
                    else self.has_change_permission(request)
                )
            else:
                allowed = self.has_view_or_change_permission(request)
            if not allowed:
                raise PermissionDenied
        return super().changeform_view(request, object_id, form_url, extra_context)

    def delete_view(self, request, object_id, extra_context=None):
        if not self.has_delete_permission(request):
            raise PermissionDenied
        return super().delete_view(request, object_id, extra_context)

    def history_view(self, request, object_id, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        return super().history_view(request, object_id, extra_context)


def permitted_shortcut(request, content_type_id, object_id):
    """Protect the admin's object-to-public-URL redirect from ID probing."""
    try:
        identifier = int(content_type_id)
        # ContentType uses a signed 32-bit AutoField in the database.
        content_type = (
            ContentType.objects.filter(pk=identifier).first()
            if 1 <= identifier <= 2**31 - 1
            else None
        )
    except (ValueError, OverflowError):
        content_type = None
    model = content_type.model_class() if content_type else None
    if model is None:
        if request.user.is_superuser:
            raise Http404
        raise PermissionDenied
    if admin.site.is_registered(model):
        model_admin = admin.site.get_model_admin(model)
        if not model_admin.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = model_admin.get_object(request, object_id)
        if obj is None:
            raise Http404
        if not model_admin.has_view_or_change_permission(request, obj):
            raise PermissionDenied
    elif not any(
        request.user.has_perm(
            f"{model._meta.app_label}.{action}_{model._meta.model_name}"
        )
        for action in ("view", "change")
    ):
        raise PermissionDenied
    return shortcut(request, content_type_id, object_id)
