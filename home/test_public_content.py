from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import connection
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from .models import Profile, Project, SiteContent


class ProjectCardTests(SimpleTestCase):
    def test_card_has_one_named_detail_link_when_the_route_can_be_reversed(self):
        project = Project(title="Example Project", slug="example-project")
        html = render_to_string("home/components/project_card.html", {"project": project})

        self.assertInHTML(
            '<a class="home-link home-project-link" href="/projects/example-project/">'
            'View project <span aria-hidden="true">&rarr;</span>'
            '<span class="sr-only">: Example Project</span></a>',
            html,
            count=1,
        )
        self.assertEqual(html.count("<a "), 1)

    def test_card_with_an_unroutable_slug_has_no_action(self):
        project = Project(title="Example Project", slug="legacy slug")
        html = render_to_string("home/components/project_card.html", {"project": project})

        self.assertInHTML('<h3 class="home-card-heading">Example Project</h3>', html)
        self.assertNotIn("<a ", html)
        self.assertNotIn("View project", html)


class PublicContentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.profile = Profile.objects.create(
            name="Example Author",
            introduction="Portfolio introduction",
            about_me_intro="About introduction",
            bio="I write **Django** applications.",
            skills="Python, Django",
            email="editor@example.test",
            phone="1234567890",
            github="https://github.com/example",
            linkedin="https://www.linkedin.com/in/example",
        )
        cls.project = Project.objects.create(
            title="Example Project", date_completed=date(2025, 1, 1), is_featured=True
        )

    def full_page_urls(self):
        return (
            reverse("home/main_page"),
            reverse("home/projects"),
            reverse("contact"),
            self.project.get_absolute_url(),
            reverse("json_parser"),
            reverse("compression_demo"),
        )

    def assert_default_section_copy(self, home, projects):
        for copy in (
            "ABOUT ME",
            "PROJECTS",
            "Here are some of the projects that I have worked on.",
            "CONTACT",
            "If you have any questions or would like to work together, "
            "send me a message and I’ll get back to you.",
        ):
            self.assertContains(home, copy)
        self.assertContains(projects, "PROJECTS")
        self.assertContains(
            projects,
            "A collection of projects I&#x27;ve built while developing my skills in "
            "software development, from backend applications and APIs to "
            "full-stack web projects and interactive applications.",
        )

    def assert_no_profile_links(self, response):
        for marker in (
            'aria-label="Github link"',
            'aria-label="Linked in link"',
            ">GitHub</a>",
            ">LinkedIn</a>",
            'href="mailto:',
        ):
            self.assertNotContains(response, marker)

    def test_editable_copy_is_rendered_and_escaped(self):
        phrase = '<strong>"Example" & Co</strong>'
        github = 'https://github.com/example?label="example"&tab=1'
        # Model writes bypass the admin field validators. Verify that even these
        # stored quotes stay inside their HTML attributes.
        email = '"editor"@example.test'
        self.profile.name = f"Author {phrase}"
        self.profile.introduction = f"Intro {phrase}"
        self.profile.about_me_intro = f"About intro {phrase}"
        self.profile.hero_headline = f"Hello {phrase}"
        self.profile.skills = f"Python, {phrase}"
        self.profile.github = github
        self.profile.email = email
        self.profile.profile_image = "profile_images/example.png"
        self.profile.save()
        site = SiteContent.get_content()
        homepage_copy = {
            "home_about_heading": f"About heading {phrase}",
            "home_projects_heading": f"Work heading {phrase}",
            "home_projects_intro": f"Work intro {phrase}",
            "home_contact_heading": f"Contact heading {phrase}",
            "home_contact_intro": f"Contact intro {phrase}",
        }
        listing_copy = {
            "projects_heading": f"Index heading {phrase}",
            "projects_intro": f"Index intro {phrase}",
        }
        for field, copy in (homepage_copy | listing_copy).items():
            setattr(site, field, copy)
        site.save()

        home = self.client.get(reverse("home/main_page"))
        for copy in (
            *homepage_copy.values(),
            self.profile.hero_headline,
            self.profile.about_me_intro,
            phrase,
        ):
            self.assertContains(home, escape(copy))
        self.assertContains(home, escape(self.profile.introduction), count=2)
        self.assertContains(home, 'src="/media/profile_images/example.png"')
        self.assertContains(home, f'href="{escape(github)}"', count=2)
        self.assertContains(home, f'href="{self.profile.linkedin}"', count=2)
        self.assertContains(home, f'href="mailto:{escape(email)}"')
        self.assertContains(home, escape(email), count=2)
        self.assertContains(home, 'hx-post="/contact/"')
        self.assertContains(home, 'action="/contact/"')
        self.assertContains(home, "I write <strong>Django</strong> applications.")
        self.assertNotContains(home, phrase)
        self.assertNotContains(home, self.profile.phone)

        projects = self.client.get(reverse("home/projects"))
        for copy in listing_copy.values():
            self.assertContains(projects, escape(copy))
        self.assertNotContains(projects, phrase)

    @override_settings(
        RECAPTCHA_PUBLIC_KEY="synthetic-site-key",
        RECAPTCHA_PRIVATE_KEY="synthetic-secret-key",
        RECAPTCHA_VERIFY_URL="https://captcha.example.test/verify",
        CONTACT_TO_EMAIL="delivery@example.test",
    )
    @patch("home.views.requests.post")
    def test_contact_delivery_uses_settings_with_public_email_present(self, verify):
        verify.return_value.status_code = 200
        verify.return_value.json.return_value = {"success": True}
        with CaptureQueriesContext(connection) as captured:
            response = self.client.post(
                reverse("contact"),
                {
                    "name": "Example Visitor",
                    "email": "visitor@example.test",
                    "message": "Hello from the portfolio",
                    "g-recaptcha-response": "synthetic-token",
                },
                HTTP_HX_REQUEST="true",
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["delivery@example.test"])
        self.assertEqual(mail.outbox[0].reply_to, ["visitor@example.test"])
        self.assert_shared_reads(captured, expected=0)

    def test_shared_footer_and_query_budget_on_every_full_page(self):
        Profile.objects.create(name="Second Author", email="second@example.test")
        for url in self.full_page_urls():
            with self.subTest(url=url), CaptureQueriesContext(connection) as captured:
                response = self.client.get(url)
            self.assertContains(response, self.profile.name)
            self.assertContains(response, self.profile.introduction)
            self.assertNotContains(response, "Second Author")
            self.assertContains(response, f"&copy; {timezone.localdate().year} Made by")
            self.assertContains(
                response, '<span class="underline font-semibold">Example Author</span>'
            )
            self.assertNotContains(response, 'href="https://www.rammaheshwari.com/"')
            self.assertNotContains(response, "Dopefolio")
            if url == reverse("home/main_page"):
                self.assertContains(response, "Python")
            self.assert_shared_reads(captured, expected=1)
            self.assertTrue(
                all(query["sql"].startswith("SELECT ") for query in captured)
            )

    def test_shared_navigation_routes_and_current_section(self):
        routes = (
            (reverse("home/main_page"), "/", "page", "Overview"),
            (reverse("home/projects"), "/projects/", "page", "Projects"),
            (self.project.get_absolute_url(), "/projects/", "location", "Projects"),
            (reverse("json_parser"), "/projects/", "location", "Projects"),
            (reverse("compression_demo"), "/projects/", "location", "Projects"),
            (reverse("home/ai_workflows"), "/ai-workflows/", "page", "AI Workflows"),
            (reverse("contact"), "/contact/", "page", "Contact"),
        )
        for url, current_href, current_type, current_label in routes:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, '<a class="skip-link" href="#main-content">')
                self.assertContains(response, '<main id="main-content"')
                self.assertContains(response, 'aria-label="Primary"', count=2)
                self.assertContains(response, '<summary class="site-nav-link">Menu</summary>')
                self.assertContains(response, 'href="/#about"', count=2)
                self.assertContains(response, 'href="/contact/"', count=3)
                self.assertNotContains(response, 'href="/#contact"')
                self.assertContains(response, 'href="/projects/"')
                self.assertContains(
                    response,
                    f'href="{current_href}" aria-current="{current_type}">{current_label}</a>',
                    count=2,
                )
                self.assertContains(response, f'href="{self.profile.github}">GitHub</a>')
                self.assertContains(response, f'href="{self.profile.linkedin}">LinkedIn</a>')
                if url == "/":
                    for anchor in ("home", "about", "projects", "contact"):
                        self.assertContains(response, f'id="{anchor}"', count=1)

    def test_project_index_uses_shared_cards_with_level_two_headings(self):
        response = self.client.get(reverse("home/projects"))

        self.assertTemplateUsed(response, "home/components/project_card.html")
        self.assertContains(response, '<ul class="home-projects" role="list">', count=1)
        self.assertContains(response, '<li class="home-card home-project relative">', count=1)
        self.assertContains(
            response, '<h2 class="home-card-heading">Example Project</h2>', html=True
        )

    def test_seeded_defaults_and_blank_required_copy(self):
        for blank in (False, True):
            with self.subTest(blank=blank):
                if blank:
                    SiteContent.objects.update(
                        home_about_heading="",
                        home_projects_heading=" \t",
                        home_projects_intro="",
                        home_contact_heading="\n",
                        home_contact_intro="",
                        projects_heading=" \t",
                        projects_intro="",
                    )
                    Profile.objects.filter(pk=self.profile.pk).update(
                        hero_headline=" \t"
                    )
                home = self.client.get(reverse("home/main_page"))
                projects = self.client.get(reverse("home/projects"))
                self.assertContains(home, "Hey, I'm Example Author")
                self.assert_default_section_copy(home, projects)

    def test_missing_records_render_without_writes(self):
        Profile.objects.all().delete()
        SiteContent.objects.all().delete()
        with CaptureQueriesContext(connection) as captured:
            home = self.client.get(reverse("home/main_page"))
            projects = self.client.get(reverse("home/projects"))
            detail = self.client.get(self.project.get_absolute_url())
            json_demo = self.client.get(reverse("json_parser"))
            comp_demo = self.client.get(reverse("compression_demo"))
        self.assert_shared_reads(captured, expected=5)
        self.assertTrue(all(query["sql"].startswith("SELECT ") for query in captured))
        self.assertFalse(Profile.objects.exists())
        self.assertFalse(SiteContent.objects.exists())
        self.assert_default_section_copy(home, projects)
        for response in (home, projects, detail, json_demo, comp_demo):
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "My Name")
            self.assertContains(response, f"&copy; {timezone.localdate().year}")
            self.assertNotContains(response, "Made by")
            self.assert_no_profile_links(response)
        self.assertContains(home, "Welcome to my portfolio")
        self.assertContains(home, 'hx-post="/contact/"')
        self.assertContains(detail, self.project.title)

    def test_whitespace_values_and_independent_social_links(self):
        Profile.objects.update(
            name=" \t",
            hero_headline="Custom Headline Ignored Without Name",
            introduction=" \t",
            about_me_intro=" \n",
            skills=" \t",
            github=" \t",
            linkedin=None,
            email=" \n",
        )
        home = self.client.get(reverse("home/main_page"))
        self.assertContains(home, "Welcome to my portfolio")
        self.assertNotContains(home, "Custom Headline Ignored Without Name")
        self.assertContains(home, "My Name")
        self.assertContains(home, 'hx-post="/contact/"')
        self.assertNotContains(home, "Made by")
        self.assert_no_profile_links(home)

        for missing in (None, "", " \t"):
            for github, linkedin in (
                (self.profile.github, missing),
                (missing, self.profile.linkedin),
            ):
                with self.subTest(github=github, linkedin=linkedin):
                    Profile.objects.update(github=github, linkedin=linkedin)
                    home = self.client.get(reverse("home/main_page"))
                    has_github = github == self.profile.github
                    configured_url = github if has_github else linkedin
                    self.assertContains(home, f'href="{configured_url}"', count=2)
                    if has_github:
                        self.assertContains(home, f'<a href="{github}">GitHub</a>', html=True)
                        self.assertNotContains(home, ">LinkedIn</a>")
                        self.assertNotContains(home, 'aria-label="Linked in link"')
                    else:
                        self.assertContains(home, f'<a href="{linkedin}">LinkedIn</a>', html=True)
                        self.assertNotContains(home, ">GitHub</a>")
                        self.assertNotContains(home, 'aria-label="Github link"')

    def assert_shared_reads(self, captured, expected):
        for model in (Profile, SiteContent):
            table = connection.ops.quote_name(model._meta.db_table)
            queries = [query["sql"] for query in captured if table in query["sql"]]
            self.assertEqual(len(queries), expected, queries)

    def test_non_page_endpoints_do_not_load_shared_content(self):
        user = get_user_model().objects.create_superuser(
            "editor", "staff@example.test", "test-password"
        )
        self.client.force_login(user)
        requests = (
            (self.client.get, "admin:index", {}, 200),
            (self.client.get, "robots_txt", {}, 200),
            (self.client.get, "sitemap", {}, 200),
            (self.client.post, "compress", {"input_text": "example"}, 200),
            (self.client.post, "decompress", {"compressed_b64": "bad input"}, 200),
            (self.client.post, "parse_json", {"json_input": '{"example": true}'}, 200),
        )
        for request, name, data, status in requests:
            with self.subTest(name=name), CaptureQueriesContext(connection) as captured:
                response = request(reverse(name), data)
            self.assertEqual(response.status_code, status)
            self.assert_shared_reads(captured, expected=0)
            if name == "parse_json":
                self.assertEqual(
                    response.json(), {"status": "success", "data": {"example": True}}
                )
