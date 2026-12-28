from datetime import timedelta
from unittest.mock import Mock, patch
from uuid import UUID

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from . import workflow_mutations as workflow
from .models import SiteContent, WorkflowBlock, WorkflowPageRevision, WorkflowPageState

URL = reverse("home/ai_workflows")


class PublicWorkflowTests(TestCase):
    def test_homepage_workflow_section_starts_with_heading_and_link_only(self):
        with self.assertNumQueries(4):
            response = self.client.get("/")
        section = response.content.decode().split('id="ai-workflows"', 1)[1].split(
            "</section>", 1
        )[0]
        self.assertIn("AI Workflows</h2>", section)
        self.assertIn("Explore AI Workflows</a>", section)
        self.assertNotIn("<p", section)
        self.assertNotIn("<li", section)

    def test_empty_page_is_read_only_with_default_metadata(self):
        before = list(WorkflowPageState.objects.values())
        with self.assertNumQueries(4):
            response = self.client.get(URL)
        self.assertContains(response, "No workflow content has been published yet.")
        self.assertContains(response, "<h1", count=1)
        self.assertContains(response, "<title>AI Workflows</title>")
        self.assertContains(
            response, 'content="AI workflows presented in this portfolio."'
        )
        self.assertNotContains(response, "Last updated")
        self.assertNotContains(response, "Workflow sections")
        self.assertEqual(list(WorkflowPageState.objects.values()), before)
        self.assertEqual(self.client.post(URL).status_code, 405)
        self.assertEqual(self.client.head(URL).status_code, 200)

    def test_visible_order_navigation_markdown_and_images_in_four_queries(self):
        now = timezone.now()
        for number, name, created in (
            (3, "Third", now),
            (2, "Second", now),
            (4, "First", now - timedelta(seconds=1)),
        ):
            WorkflowBlock.objects.create(
                id=UUID(int=number),
                block_type="heading",
                position=10,
                created_at=created,
                heading_level=2 if number != 3 else 3,
                heading_text=name,
            )
        hidden = WorkflowBlock.objects.create(
            block_type="heading",
            position=0,
            heading_level=2,
            heading_text="Private hidden content",
            is_visible=False,
        )
        WorkflowBlock.objects.create(
            block_type="markdown",
            position=20,
            body_markdown="#### Subheading\n\n**Safe** [link](https://example.test/)\n\n<script>alert(1)</script>",
        )
        for position, layout in enumerate(("standard", "wide", "paired"), start=21):
            WorkflowBlock.objects.create(
                block_type="image",
                position=position,
                image_layout=layout,
                image_key=f"workflow_images/uploads/{layout}.png",
                image_alt='Diagram "example"',
                image_caption="<caption>",
                body_markdown="Paired **text**" if layout == "paired" else "",
            )
        WorkflowBlock.objects.create(
            block_type="image",
            position=30,
            image_layout="standard",
            image_key="workflow_images/uploads/private.png",
            image_alt="Private diagram",
            is_visible=False,
        )
        storage = Mock(spec_set=["url"])
        storage.url.side_effect = lambda key: f"/media/{key}"
        with patch("home.views.workflow_image_storage", return_value=storage):
            with self.assertNumQueries(4):
                response = self.client.get(URL)
        self.assertEqual(storage.url.call_count, 3)
        self.assertContains(response, "<h1", count=1)
        self.assertContains(response, "<h4>Subheading</h4>")
        self.assertContains(response, "<strong>Safe</strong>")
        self.assertContains(response, "<strong>text</strong>")
        self.assertContains(response, 'href="https://example.test/"')
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertNotContains(response, hidden.heading_text)
        self.assertNotContains(response, hidden.anchor)
        self.assertNotContains(response, "private.png")
        self.assertNotContains(response, "Private diagram")
        self.assertContains(response, escape("<caption>"), count=3)
        self.assertContains(response, 'alt="Diagram &quot;example&quot;"', count=3)
        self.assertContains(response, "md:grid-cols-2")
        html = response.content.decode()
        anchors = [f"wf-section-{UUID(int=value)}" for value in (4, 2, 3)]
        self.assertEqual(
            [block.anchor for block in response.context["workflow_sections"]], anchors
        )
        for anchor in anchors:
            self.assertContains(response, f'id="{anchor}"', count=1)
            self.assertContains(response, f'href="#{anchor}"', count=2)
        self.assertLess(
            html.index('id="' + anchors[0]), html.index('id="' + anchors[1])
        )
        self.assertLess(
            html.index('id="' + anchors[1]), html.index('id="' + anchors[2])
        )

    def test_invalid_stored_markdown_and_image_key_fail_closed(self):
        markdown = WorkflowBlock.objects.create(
            block_type="markdown",
            position=10,
            body_markdown="Allowed text",
        )
        paired = WorkflowBlock.objects.create(
            block_type="image",
            position=20,
            image_layout="paired",
            image_key="workflow_images/uploads/allowed.png",
            image_alt="Diagram",
            body_markdown="Allowed companion",
        )
        WorkflowBlock.objects.filter(pk=markdown.pk).update(
            body_markdown="# Forbidden H1"
        )
        WorkflowBlock.objects.filter(pk=paired.pk).update(
            body_markdown="#### Forbidden companion heading",
            image_key="private/file.png",
        )
        with patch("home.views.workflow_image_storage") as storage:
            response = self.client.get(URL)
        storage.assert_not_called()
        self.assertContains(response, "This content is unavailable.", count=2)
        self.assertNotContains(response, "Forbidden")
        self.assertNotContains(response, "private/file.png")
        self.assertContains(response, "<h1", count=1)

    def test_unrelated_public_pages_do_not_query_workflow_content(self):
        for path in (
            "/projects/",
            "/JSON_parser/",
            "/compression_demo/",
            "/robots.txt",
        ):
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.client.get(path).status_code, 200)
            self.assertFalse(any("home_workflow" in query["sql"] for query in captured))

    def test_seo_escaping_limits_navigation_and_sitemap(self):
        site = SiteContent.get_content()
        site.workflows_seo_title = '  Title < & "  '
        site.workflows_seo_description = 'Description "<tag>"'
        site.save()
        response = self.client.get(URL)
        self.assertContains(
            response, f"<title>{escape(site.workflows_seo_title)}</title>"
        )
        self.assertContains(
            response, f'content="{escape(site.workflows_seo_description)}"'
        )
        self.assertContains(response, 'href="/ai-workflows/" aria-current="page"', count=2)
        self.assertContains(response, '<a href="/ai-workflows/">AI Workflows</a>')
        for path in ("/", "/projects/"):
            response = self.client.get(path)
            self.assertContains(response, 'href="/ai-workflows/">AI Workflows</a>', count=3)
            self.assertNotContains(response, escape(site.workflows_seo_description))
        self.assertContains(self.client.get("/sitemap.xml"), "/ai-workflows/")
        self.assertContains(self.client.get("/robots.txt"), "sitemap.xml")
        for field, limit in (
            ("workflows_seo_title", 120),
            ("workflows_seo_description", 160),
        ):
            setattr(site, field, "x" * (limit + 1))
            with self.assertRaises(ValidationError):
                site.full_clean()
            setattr(site, field, "")

    def test_restricted_editor_cannot_access_site_content_seo(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user("workflow-bot", is_staff=True)
        user.user_permissions.set(
            Permission.objects.filter(
                codename__in=(
                    "view_workflowblock",
                    "add_workflowblock",
                    "change_workflowblock",
                )
            )
        )
        self.client.force_login(user)
        path = reverse("admin:home_sitecontent_change", args=[1])
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(
            self.client.post(path, {"workflows_seo_title": "bot"}).status_code, 403
        )
        owner = get_user_model().objects.create_superuser("workflow-owner")
        self.client.force_login(owner)
        self.assertContains(self.client.get(path), 'name="workflows_seo_title"')


@pytest.mark.django_db(transaction=True)
def test_timestamp_anchor_restore_and_seo(client, django_user_model):
    owner = django_user_model.objects.create_superuser("workflow-owner")
    first = workflow.add_block(
        owner,
        expected_revision=0,
        block_type="heading",
        fields={"heading_text": "Original", "heading_level": 2},
    )
    anchor = WorkflowBlock.objects.get(pk=first.block_id).anchor
    before = WorkflowPageState.objects.get().content_updated_at
    workflow.create_checkpoint(owner, expected_revision=1, name="Synthetic checkpoint")
    site = SiteContent.get_content()
    site.workflows_seo_title = "Independent SEO"
    site.save()
    response = client.get(URL)
    assert response.context["content_updated_at"] == before
    assert anchor in response.content.decode()
    workflow.change_block(
        owner,
        expected_revision=1,
        block_id=first.block_id,
        fields={"heading_text": "Renamed", "position": 42},
    )
    response = client.get(URL)
    assert anchor in response.content.decode()
    assert b"Renamed" in response.content
    assert response.context["content_updated_at"] > before
    workflow.restore_revision(owner, expected_revision=2, target_revision=0)
    response = client.get(URL)
    assert response.context["content_updated_at"] > before
    assert anchor not in response.content.decode()
    assert b"Original" not in response.content
    workflow.restore_revision(owner, expected_revision=3, target_revision=1)
    response = client.get(URL)
    assert anchor in response.content.decode()
    assert b"Independent SEO" in response.content
    assert WorkflowPageRevision.objects.count() == 5


@pytest.mark.django_db(transaction=True)
def test_additive_seo_migration_preserves_existing_rows():
    prior = ("home", "0023_workflow_page_history")
    seo = ("home", "0024_sitecontent_workflows_seo_description_and_more")
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([prior])
        old = executor.loader.project_state([prior]).apps
        site = old.get_model("home", "SiteContent")
        site.objects.update_or_create(pk=1, defaults={"home_seo_title": "Existing SEO"})
        before = site.objects.values().get(pk=1)
        executor = MigrationExecutor(connection)
        executor.migrate([seo])
        migrated_site = executor.loader.project_state([seo]).apps.get_model("home", "SiteContent")
        after = migrated_site.objects.values().get(pk=1)
        assert after.pop("workflows_seo_title") == ""
        assert after.pop("workflows_seo_description") == ""
        assert after == before
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db
def test_public_image_url_failure_preserves_page_and_redacts_error(client, caplog):
    WorkflowBlock.objects.create(
        block_type="image",
        position=10,
        image_layout="standard",
        image_key="workflow_images/uploads/failing.png",
        image_alt="Diagram",
    )
    storage = Mock(spec_set=["url"])
    storage.url.side_effect = RuntimeError("synthetic-secret-error")
    with patch("home.views.workflow_image_storage", return_value=storage):
        response = client.get(URL)
    assert response.status_code == 200
    assert b"Image unavailable." in response.content
    assert b"synthetic-secret-error" not in response.content
    assert "synthetic-secret-error" not in caplog.text
    assert "RuntimeError" in caplog.text
    storage.url.assert_called_once_with("workflow_images/uploads/failing.png")
