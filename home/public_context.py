from .models import DEFAULT_PROFESSIONAL_ROLE, Profile, SiteContent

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

    with_proof_project = False

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        profile = Profile.objects.first()
        site_content = SiteContent.get_content(with_proof_project=self.with_proof_project)
        defaults = SiteContent()
        profile_name = (profile.name or "").strip() if profile else ""
        role = (
            profile.effective_professional_role
            if profile
            else DEFAULT_PROFESSIONAL_ROLE
        )
        context.update(
            profile=profile,
            site_content=site_content,
            page_title=f"{profile_name} | {role}" if profile_name else role,
            meta_description=site_content.effective_default_seo_description,
            profile_name=profile_name,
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
