import logging

import requests
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from django.views.generic import DetailView, ListView, TemplateView

from .forms import ContactForm
from .markdown import (
    WorkflowMarkdownMode,
    render_markdown_plain_text,
    render_workflow_markdown,
)
from .models import (
    SEO_DESCRIPTION_LIMIT,
    WORKFLOW_OVERVIEW_FIELDS,
    Project,
    WorkflowBlock,
    WorkflowPageState,
)
from .project_reading import render_project_reading
from .public_context import PublicContentMixin
from .workflow_images import workflow_image_storage

logger = logging.getLogger(__name__)

CONTACT_SUCCESS = "Thanks! Your message was sent. I’ll get back to you."


def contact_challenge_context():
    public_key = (settings.RECAPTCHA_PUBLIC_KEY or "").strip()
    return {
        "RECAPTCHA_PUBLIC_KEY": public_key,
        "contact_challenge_available": all(
            (
                public_key,
                (settings.RECAPTCHA_PRIVATE_KEY or "").strip(),
                (settings.RECAPTCHA_VERIFY_URL or "").strip(),
            )
        ),
    }


class MainView(PublicContentMixin, TemplateView):
    template_name = "home/main_page.html"
    with_proof_project = True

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
        projects = list(
            Project.objects.filter(is_featured=True).order_by("-date_completed", "-pk")[:3]
        )
        proof_project = site_content.home_proof_project
        lead = projects[0] if projects else None
        proof_url = proof_project.public_detail_url if proof_project else ""
        proof_diagrams = proof_project.diagrams if proof_url else []
        lead_diagram = None
        if lead and not lead.image:
            lead_diagrams = proof_diagrams if proof_url and lead == proof_project else lead.diagrams
            lead_diagram = lead_diagrams[0] if lead_diagrams else None
        context.update(
            projects=projects,
            proof_project=proof_project,
            proof_url=proof_url,
            proof_diagrams=proof_diagrams,
            lead_diagram=lead_diagram,
            workflow_overview=WorkflowBlock.objects.filter(
                block_type=WorkflowBlock.Type.OVERVIEW, is_visible=True,
            ).only(*WORKFLOW_OVERVIEW_FIELDS).first(),
        )
        context["is_main_page"] = True
        context["form"] = ContactForm()
        context.update(contact_challenge_context())
        return context


class WorkflowsView(PublicContentMixin, TemplateView):
    template_name = "home/ai_workflows.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        site_content = context["site_content"]
        blocks = []
        overview = None
        sections = []
        image_storage = None
        for block in WorkflowBlock.objects.filter(is_visible=True):
            if block.block_type == WorkflowBlock.Type.OVERVIEW:
                overview = block
                continue
            blocks.append(block)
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
            workflow_overview=overview,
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

        context["skills"] = project.skill_tags
        context["diagrams"] = project.diagrams
        context["project_body"], context["reading_sections"] = render_project_reading(
            project.detail_description
        )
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


@method_decorator(never_cache, name="dispatch")
class ContactView(PublicContentMixin, TemplateView):
    template_name = "home/contact.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        profile = context["profile"]
        if context.get("native_contact_error"):
            page_title = "Contact | Message not sent"
        else:
            confirmation = next(
                (
                    str(message)
                    for message in messages.get_messages(self.request)
                    if message.extra_tags == "contact-confirmation"
                ),
                "",
            )
            context["contact_confirmation"] = confirmation
            page_title = "Contact | Message sent" if confirmation else "Contact"
        context.update(
            page_title=page_title,
            public_email=(profile.email or "").strip() if profile else "",
            **contact_challenge_context(),
        )
        if "form" not in context:
            context["form"] = ContactForm()
        return context

    def form_response(self, form, *, status=200, **feedback):
        if self.request.headers.get("HX-Request") == "true":
            response = render(
                self.request,
                "home/partials/contact_form.html",
                {
                    "form": form,
                    **contact_challenge_context(),
                    **feedback,
                },
                status=status,
            )
            response["X-Contact-Fragment"] = "true"
            return response
        return self.render_to_response(
            self.get_context_data(form=form, native_contact_error=True, **feedback),
            status=status,
        )

    def post(self, request, *args, **kwargs):
        form = ContactForm(request.POST)
        if not contact_challenge_context()["contact_challenge_available"]:
            return self.form_response(form, status=502)

        token = request.POST.get("g-recaptcha-response", "").strip()
        if not token:
            return self.form_response(
                form, status=400, recaptcha_error="Please complete the reCAPTCHA."
            )
        if not form.is_valid():
            return self.form_response(form, status=400)

        try:
            verification = requests.post(
                settings.RECAPTCHA_VERIFY_URL.strip(),
                data={
                    "secret": settings.RECAPTCHA_PRIVATE_KEY.strip(),
                    "response": token,
                    "remoteip": request.META.get("REMOTE_ADDR"),
                },
                timeout=10,
                allow_redirects=False,
            )
            result = verification.json() if 200 <= verification.status_code < 300 else None
        except (requests.RequestException, ValueError):
            result = None

        if not isinstance(result, dict):
            return self.form_response(
                form,
                status=502,
                recaptcha_error="Could not verify reCAPTCHA right now. Please try again.",
            )
        if result.get("success") is not True:
            return self.form_response(
                form,
                status=400,
                recaptcha_error="reCAPTCHA verification failed. Please try again.",
            )
        from_email = (settings.DEFAULT_FROM_EMAIL or "").strip()
        to_email = (getattr(settings, "CONTACT_TO_EMAIL", "") or "").strip()
        if not from_email or not to_email:
            logger.error("Contact email delivery is not configured")
            return self.form_response(
                form, status=500, email_error="Email is not configured on the server yet."
            )

        name = form.cleaned_data["name"]
        email = form.cleaned_data["email"]
        message = form.cleaned_data["message"]
        msg = EmailMessage(
            subject=f"Contact Form Submission from {name}",
            body=f"Name: {name}\nEmail: {email}\n\nMessage:\n{message}",
            from_email=from_email,
            to=[to_email],
            reply_to=[email],
        )
        try:
            sent = msg.send(fail_silently=False)
        except Exception as error:
            logger.error("Contact email backend raised %s", type(error).__name__)
            sent = 0
        if not sent:
            return self.form_response(
                form, status=500, email_error="Email sending failed. Please try again."
            )

        if request.headers.get("HX-Request") == "true":
            return self.form_response(ContactForm(), success=CONTACT_SUCCESS)
        messages.success(request, CONTACT_SUCCESS, extra_tags="contact-confirmation")
        return redirect("contact")
