from .models import Profile, SiteContent

SECTION_COPY_FIELDS = (
    "home_about_heading",
    "home_projects_heading",
    "home_projects_intro",
    "home_contact_heading",
    "home_contact_intro",
    "projects_heading",
    "projects_intro",
)


class PublicContentMixin:
    """Load shared editorial content for full public pages only."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        profile = Profile.objects.first()
        site_content = SiteContent.get_content()
        defaults = SiteContent()
        context.update(
            profile=profile,
            profile_name=(profile.name or "").strip() if profile else "",
            profile_intro=(profile.introduction or "").strip() if profile else "",
            github_url=(profile.github or "").strip() if profile else "",
            linkedin_url=(profile.linkedin or "").strip() if profile else "",
            section_copy={
                field: (getattr(site_content, field) or "").strip()
                or getattr(defaults, field)
                for field in SECTION_COPY_FIELDS
            },
        )
        return context
