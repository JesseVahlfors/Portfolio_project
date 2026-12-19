import logging

import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST, require_safe
from django.views.generic import DetailView, ListView, TemplateView

from .forms import ContactForm
from .markdown import (
    WorkflowMarkdownMode,
    render_markdown_plain_text,
    render_workflow_markdown,
)
from .models import SEO_DESCRIPTION_LIMIT, Project, WorkflowBlock, WorkflowPageState
from .public_context import PublicContentMixin
from .workflow_images import workflow_image_storage

logger = logging.getLogger(__name__)


class MainView(PublicContentMixin, TemplateView):
    template_name = "home/main_page.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        profile = context["profile"]
        site_content = context["site_content"]
        context["page_title"] = site_content.effective_home_seo_title
        context["meta_description"] = site_content.effective_home_seo_description
        if profile:
            context["hero_headline"] = (profile.hero_headline or "").strip()
            context["about_me_intro"] = (profile.about_me_intro or "").strip()
            context["public_email"] = (profile.email or "").strip()
            context["skills"] = [
                skill.strip() for skill in (profile.skills or "").split(",") if skill.strip()
            ]
        context["projects"] = Project.objects.filter(is_featured=True).order_by(
            "-date_completed", "-pk"
        )[:3]
        context["is_main_page"] = True
        context["form"] = ContactForm()
        context["RECAPTCHA_PUBLIC_KEY"] = settings.RECAPTCHA_PUBLIC_KEY
        return context


class WorkflowsView(PublicContentMixin, TemplateView):
    template_name = "home/ai_workflows.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        site_content = context["site_content"]
        blocks = list(WorkflowBlock.objects.filter(is_visible=True))
        sections = []
        image_storage = None
        for block in blocks:
            if block.block_type == WorkflowBlock.Type.HEADING:
                sections.append(block)
            elif block.block_type == WorkflowBlock.Type.MARKDOWN:
                block.rendered_body = render_workflow_markdown(
                    block.body_markdown, mode=WorkflowMarkdownMode.MARKDOWN
                )
            elif block.block_type == WorkflowBlock.Type.IMAGE:
                # Validate the stored key without consulting storage or history.
                try:
                    WorkflowBlock._meta.get_field("image_key").clean(block.image_key, block)
                except ValidationError:
                    block.image_url = None
                else:
                    try:
                        if image_storage is None:
                            image_storage = workflow_image_storage()
                        block.image_url = image_storage.url(block.image_key)
                    except Exception as error:
                        logger.warning(
                            "Workflow image URL unavailable (%s)", type(error).__name__
                        )
                        block.image_url = None
                if block.image_layout == WorkflowBlock.ImageLayout.PAIRED:
                    block.rendered_body = render_workflow_markdown(
                        block.body_markdown, mode=WorkflowMarkdownMode.IMAGE_COMPANION
                    )
        context.update(
            page_title=site_content.effective_workflows_seo_title,
            meta_description=site_content.effective_workflows_seo_description,
            workflow_blocks=blocks,
            workflow_sections=sections,
            content_updated_at=WorkflowPageState.objects.filter(pk=1).values_list(
                "content_updated_at", flat=True
            ).first(),
        )
        return context


class ProjectsView(PublicContentMixin, ListView):
    model = Project
    template_name = "home/project_list.html"
    context_object_name = "projects"
    ordering = ["-date_completed", "-pk"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        site_content = context["site_content"]
        context["page_title"] = site_content.effective_projects_seo_title
        context["meta_description"] = site_content.effective_projects_seo_description
        return context


class ProjectDetailView(PublicContentMixin, DetailView):
    model = Project
    template_name = "home/project_detail.html"
    context_object_name = "project"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = context["project"]
        context["page_title"] = (
            project.effective_seo_title_override
            or f"{project.title} | {context['page_title']}"
        )
        description = (
            project.effective_seo_description_override
            or render_markdown_plain_text(project.detail_description)
            or " ".join(project.title.split())
        )
        if len(description) > SEO_DESCRIPTION_LIMIT:
            description = description[: SEO_DESCRIPTION_LIMIT - 1].rstrip() + "…"
        context["meta_description"] = description
        context["is_main_page"] = False

        skills = project.skills
        if skills:
            context["skills"] = skills.split(",")
        else:
            context["skills"] = None
        return context

    def get_object(self):
        return get_object_or_404(Project, slug=self.kwargs["slug"])


@require_safe
def robots_txt(request):
    return HttpResponse(
        "User-agent: *\n"
        "Disallow:\n"
        "Sitemap: https://www.jessevahlfors.com/sitemap.xml\n",
        content_type="text/plain",
    )


@require_POST
def contact(request):
    form = ContactForm(request.POST)

    token = request.POST.get("g-recaptcha-response", "")
    context_base = {"form": form, "RECAPTCHA_PUBLIC_KEY": settings.RECAPTCHA_PUBLIC_KEY}

    if not token:
        context_base["recaptcha_error"] = "Please complete the reCAPTCHA."
        return render(
            request, "home/partials/contact_form.html", context_base, status=400
        )

    try:
        if not settings.RECAPTCHA_VERIFY_URL:
            raise requests.RequestException("reCAPTCHA verification is disabled.")
        verify = requests.post(
            settings.RECAPTCHA_VERIFY_URL,
            data={
                "secret": settings.RECAPTCHA_PRIVATE_KEY,
                "response": token,
                "remoteip": request.META.get("REMOTE_ADDR"),
            },
            timeout=10,
        ).json()
    except requests.RequestException:
        context_base["recaptcha_error"] = (
            "Could not verify reCAPTCHA right now. Please try again."
        )
        return render(
            request, "home/partials/contact_form.html", context_base, status=502
        )

    if not verify.get("success"):
        context_base["recaptcha_error"] = (
            "reCAPTCHA verification failed. Please try again."
        )
        return render(
            request, "home/partials/contact_form.html", context_base, status=400
        )

    if not form.is_valid():
        return render(
            request, "home/partials/contact_form.html", context_base, status=400
        )

    name = form.cleaned_data["name"]
    email = form.cleaned_data["email"]
    message = form.cleaned_data["message"]

    email_body = f"Name: {name}\nEmail: {email}\n\nMessage:\n{message}"

    from_email = settings.DEFAULT_FROM_EMAIL
    to_email = getattr(settings, "CONTACT_TO_EMAIL", "")

    if not from_email or not to_email:
        logger.error(
            "Email not configured: DEFAULT_FROM_EMAIL=%r CONTACT_TO_EMAIL=%r",
            from_email,
            to_email,
        )
        return render(
            request,
            "home/partials/contact_form.html",
            {
                "form": form,
                "email_error": "Email is not configured on the server yet.",
                "RECAPTCHA_PUBLIC_KEY": settings.RECAPTCHA_PUBLIC_KEY,
            },
            status=500,
        )

    try:
        msg = EmailMessage(
            subject=f"Contact Form Submission from {name}",
            body=email_body,
            from_email=from_email,
            to=[to_email],
            reply_to=[email],
        )
        msg.send(fail_silently=False)
    except Exception:
        logger.exception("Contact email failed")
        return render(
            request,
            "home/partials/contact_form.html",
            {
                "form": form,
                "email_error": "Email sending failed. Please try again.",
                "RECAPTCHA_PUBLIC_KEY": settings.RECAPTCHA_PUBLIC_KEY,
            },
            status=500,
        )

    return render(
        request,
        "home/partials/contact_form.html",
        {
            "form": ContactForm(),
            "success": True,
            "RECAPTCHA_PUBLIC_KEY": settings.RECAPTCHA_PUBLIC_KEY,
        },
        status=200,
    )
