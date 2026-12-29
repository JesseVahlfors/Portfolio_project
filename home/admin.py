"""Django admin registrations for portfolio content."""

from django.contrib import admin
from django.contrib.admin.widgets import AdminTextareaWidget
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied

from .admin_markdown import MarkdownPreviewAdminMixin
from .admin_permissions import ModelPermissionAdminMixin
from .models import Profile, Project, SiteContent, WorkflowBlock
from .project_links import validate_project_link
from .workflow_admin import WorkflowBlockAdmin

admin.site.register(WorkflowBlock, WorkflowBlockAdmin)

admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class PermissionCheckedUserAdmin(ModelPermissionAdminMixin, UserAdmin):
    def user_change_password(self, request, id, form_url=""):
        if not self.has_change_permission(request):
            raise PermissionDenied
        return super().user_change_password(request, id, form_url)


@admin.register(Group)
class PermissionCheckedGroupAdmin(ModelPermissionAdminMixin, GroupAdmin):
    pass


@admin.register(Profile)
class ProfileAdmin(
    MarkdownPreviewAdminMixin, ModelPermissionAdminMixin, admin.ModelAdmin
):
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
class SiteContentAdmin(ModelPermissionAdminMixin, admin.ModelAdmin):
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
                    "home_proof_project",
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
                    "workflows_seo_title",
                    "workflows_seo_description",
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
            "workflows_seo_description",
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
class ProjectAdmin(
    MarkdownPreviewAdminMixin, ModelPermissionAdminMixin, admin.ModelAdmin
):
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
            "Diagram 1",
            {"fields": (
                "diagram_1_label", "diagram_1_image", "diagram_1_mobile_image",
                "diagram_1_caption", "diagram_1_alt",
            )},
        ),
        (
            "Diagram 2",
            {"fields": (
                "diagram_2_label", "diagram_2_image", "diagram_2_mobile_image",
                "diagram_2_caption", "diagram_2_alt",
            )},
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
