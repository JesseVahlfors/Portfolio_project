from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

import requests
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import Profile, Project, SiteContent


class BaseTestWithTempMedia(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.temp_media_dir = TemporaryDirectory()  # Create a temporary directory
        cls.override = override_settings(
            MEDIA_ROOT=cls.temp_media_dir.name
        )  # Override the MEDIA_ROOT setting
        cls.override.enable()

    @classmethod
    def tearDownClass(cls):
        cls.override.disable()  # Disable the override
        cls.temp_media_dir.cleanup()  # Cleanup the temporary directory
        super().tearDownClass()


# Main Page
class MainPageViewTests(BaseTestWithTempMedia):
    def setUp(self):
        img = Image.new("RGB", (100, 100), color="blue")
        img_io = BytesIO()
        img.save(img_io, "JPEG")
        img_io.seek(0)
        profile_image = SimpleUploadedFile(
            "test_image.jpg", img_io.read(), content_type="image/jpeg"
        )
        Profile.objects.all().delete()
        Profile.objects.create(
            name="Testi mies",
            bio="Hello World!",
            email="test@test.com",
            introduction="Hello There",
            profile_image=profile_image,
            skills="Juggling, handstands, coding, cooking, sleeping",
        )

    def test_main_page_returns_200(self):
        response = self.client.get(reverse("home/main_page"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<p>Hello World!</p>", html=True)

    def test_main_page_returns_name_from_database(self):
        # Walking skeleton
        response = self.client.get(reverse("home/main_page"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Testi mies")

    def test_main_page_introduction_displays(self):
        response = self.client.get(reverse("home/main_page"))
        self.assertContains(response, "Hello There")
        self.assertEqual(response.context["profile"].introduction, "Hello There")

    def test_main_page_uses_correct_template(self):
        response = self.client.get(reverse("home/main_page"))
        self.assertTemplateUsed(response, "home/main_page.html")

    def test_main_page_displays_skills(self):
        response = self.client.get(reverse("home/main_page"))
        self.assertContains(response, "Juggling")
        self.assertContains(response, "handstands")
        self.assertContains(response, "coding")
        self.assertContains(response, "cooking")
        self.assertContains(response, "sleeping")

    def test_main_page_context_data(self):
        Profile.objects.all().delete()

        img = Image.new("RGB", (100, 100), color="blue")
        img_io = BytesIO()
        img.save(img_io, "JPEG")
        img_io.seek(0)
        profile_image = SimpleUploadedFile(
            "test_image.jpg", img_io.read(), content_type="image/jpeg"
        )

        profile = Profile.objects.create(
            name="Jane Doe",
            bio="Welcome to my portfolio.",
            email="jane@test.com",
            profile_image=profile_image,
        )
        response = self.client.get(reverse("home/main_page"))
        self.assertEqual(response.context["profile"], profile)

    def test_main_page_displays_placeholder_when_no_profile(self):
        Profile.objects.all().delete()
        response = self.client.get(reverse("home/main_page"))
        self.assertContains(response, "My Name")


# Project View Tests
class ProjectViewTests(BaseTestWithTempMedia):
    def setUp(self):
        self.featured_old = Project.objects.create(
            title="Featured Old",
            date_completed="2025-01-01",
            is_featured=True,
        )
        self.featured_new = Project.objects.create(
            title="Featured New",
            date_completed="2025-03-01",
            is_featured=True,
        )
        self.unfeatured = Project.objects.create(
            title="Unfeatured Project",
            date_completed="2025-04-01",
            is_featured=False,
        )

    def test_main_page_only_contains_featured_projects(self):
        response = self.client.get(reverse("home/main_page"))

        projects = list(response.context["projects"])

        self.assertIn(self.featured_old, projects)
        self.assertIn(self.featured_new, projects)
        self.assertNotIn(self.unfeatured, projects)

    def test_main_page_limits_featured_projects_to_three(self):
        third = Project.objects.create(
            title="Featured Three",
            date_completed="2025-01-01",
            is_featured=True,
        )
        fourth = Project.objects.create(
            title="Featured Four",
            date_completed="2025-01-01",
            is_featured=True,
        )

        response = self.client.get(reverse("home/main_page"))

        self.assertEqual(
            list(response.context["projects"]), [self.featured_new, fourth, third]
        )

    def test_main_page_orders_featured_projects_newest_first(self):
        response = self.client.get(reverse("home/main_page"))

        projects = list(response.context["projects"])

        self.assertEqual(projects, [self.featured_new, self.featured_old])

    def test_homepage_renders_featured_cards_and_case_study_tags(self):
        tracker = Project.objects.create(
            title="Job Application Tracker",
            slug="job-application-tracker",
            date_completed="2025-03-02",
            is_featured=True,
            list_summary="Editable case study summary",
            skills=" Node.js, , PostgreSQL ",
        )
        SiteContent.objects.filter(pk=1).update(home_proof_project=tracker)

        with self.assertNumQueries(4):
            homepage = self.client.get(reverse("home/main_page"))
        detail = self.client.get(tracker.get_absolute_url())
        self.assertEqual(
            homepage.context["projects"], [tracker, self.featured_new, self.featured_old]
        )
        self.assertContains(homepage, "Editable case study summary")
        for tag in detail.context["skills"]:
            self.assertContains(homepage, f"<li>{tag}</li>", html=True)
        self.assertNotContains(homepage, 'class="home-project-media"')
        self.assertContains(homepage, f'href="{tracker.get_absolute_url()}">Read the case study')

    def test_homepage_keeps_both_proof_panels_visible_before_javascript(self):
        Project.objects.all().update(is_featured=False)
        project = Project.objects.create(
            title="A case study", date_completed="2025-03-02",
            diagram_1_image="home/diagrams/application-architecture.png",
            diagram_1_label="Architecture",
            diagram_1_alt="Application architecture",
            diagram_1_caption="Conceptual application architecture",
            diagram_2_image="home/diagrams/automated-verification.png",
            diagram_2_label="Verification",
            diagram_2_alt="Automated verification",
            diagram_2_caption="Conceptual automated verification",
        )
        SiteContent.objects.filter(pk=1).update(home_proof_project=project)
        homepage = self.client.get(reverse("home/main_page"))

        self.assertContains(homepage, '<div id="proof-panel-1" data-proof-panel>')
        self.assertContains(homepage, '<div id="proof-panel-2" data-proof-panel>')
        self.assertContains(homepage, 'data-proof-tabs hidden')
        self.assertContains(homepage, "Conceptual application architecture")
        self.assertContains(homepage, "Conceptual automated verification")
        self.assertContains(homepage, "No featured projects yet.")
        self.assertContains(homepage, f'href="{project.get_absolute_url()}">Read the case study')

    def test_projects_page_returns_200(self):
        response = self.client.get(reverse("home/projects"))

        self.assertEqual(response.status_code, 200)

    def test_projects_page_uses_correct_template(self):
        response = self.client.get(reverse("home/projects"))

        self.assertTemplateUsed(response, "home/project_list.html")

    def test_projects_page_contains_featured_and_unfeatured_projects(self):
        extra = Project.objects.create(title="Extra", date_completed="2024-01-01")
        response = self.client.get(reverse("home/projects"))

        self.assertCountEqual(
            response.context["projects"],
            [self.featured_old, self.featured_new, self.unfeatured, extra],
        )

    def test_featured_toggle_changes_homepage_but_not_project_list(self):
        project = Project.objects.create(title="Toggle", date_completed="2026-01-01")
        project.refresh_from_db()
        self.assertFalse(project.is_featured)
        for featured in (False, True, False):
            with self.subTest(featured=featured):
                project.is_featured = featured
                project.save(update_fields=["is_featured"])
                homepage = self.client.get(reverse("home/main_page"))
                listing = self.client.get(reverse("home/projects"))
                link = f'href="{project.get_absolute_url()}"'
                if featured:
                    self.assertContains(homepage, link)
                else:
                    self.assertNotContains(homepage, link)
                self.assertContains(listing, link)
        detail = self.client.get(project.get_absolute_url())
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.context["project"], project)

    def test_projects_page_orders_projects_newest_first(self):
        response = self.client.get(reverse("home/projects"))

        projects = list(response.context["projects"])

        self.assertEqual(
            projects,
            [self.unfeatured, self.featured_new, self.featured_old],
        )

    def test_projects_with_same_date_use_newest_created_first(self):
        first = Project.objects.create(
            title="First",
            date_completed="2025-05-01",
        )
        second = Project.objects.create(
            title="Second",
            date_completed="2025-05-01",
        )

        response = self.client.get(reverse("home/projects"))
        projects = list(response.context["projects"])

        self.assertLess(projects.index(second), projects.index(first))


class ProjectCardTests(SimpleTestCase):
    def test_missing_summary_omits_paragraph(self):
        for summary in (None, ""):
            with self.subTest(summary=summary):
                project = Project(title="Example", slug="example", list_summary=summary)
                html = render_to_string(
                    "home/components/project_card.html", {"project": project}
                )
                self.assertNotIn("<p", html)


# ProfileModel


class ProfileModelTests(BaseTestWithTempMedia):
    def setUp(self):
        img = Image.new("RGB", (100, 100), color="blue")
        img_io = BytesIO()
        img.save(img_io, "JPEG")
        img_io.seek(0)
        profile_image = SimpleUploadedFile(
            "test_image.jpg", img_io.read(), content_type="image/jpeg"
        )

        self.profile = Profile.objects.create(
            name="Testi mies",
            bio="Hello World!",
            email="test@test.com",
            phone="555-1234567",
            profile_image=profile_image,
        )

    def test_profile_creation(self):
        self.assertEqual(self.profile.name, "Testi mies")
        self.assertEqual(self.profile.bio, "Hello World!")
        self.assertEqual(self.profile.email, "test@test.com")
        self.assertEqual(self.profile.phone, "555-1234567")

    def test_profile_creation_with_profile_image(self):
        self.assertTrue(self.profile.profile_image)

    def test_profile_invalid_image_upload(self):
        invalid_image = SimpleUploadedFile(
            "test_image.txt", b"Invalid content", content_type="text/plain"
        )
        profile = Profile(
            name="Test", email="test@test.com", profile_image=invalid_image
        )
        with self.assertRaises(ValidationError):
            profile.clean()

    def test_profile_name_max_length(self):
        max_length = Profile._meta.get_field("name").max_length
        self.assertEqual(max_length, 100)

    def test_profile_str(self):
        self.assertEqual(str(self.profile), "Testi mies")


# ProjectModel


class ProjectModelTests(BaseTestWithTempMedia):
    def setUp(self):
        self.project = Project.objects.create(
            title="Project1",
            detail_description="Nice project",
            image="",
            link="www.testi.com",
            date_completed="2025-01-13",
        )

    def test_project_creation(self):
        self.assertEqual(self.project.title, "Project1")
        self.assertEqual(self.project.detail_description, "Nice project")
        self.assertEqual(self.project.link, "www.testi.com")
        self.assertEqual(self.project.date_completed, "2025-01-13")

    def test_project_name_max_length(self):
        max_length = Project._meta.get_field("title").max_length
        self.assertEqual(max_length, 200)

    def test_project_str(self):
        self.assertEqual(str(self.project), "Project1")

    def test_project_get_absolute_url_uses_slug(self):
        self.assertEqual(
            self.project.get_absolute_url(),
            f"/projects/{self.project.slug}/",
        )

    def test_titles_without_slug_characters_have_working_card_links(self):
        Project.objects.create(title="Project", date_completed="2025-01-01")
        projects = []
        for title, expected_slug in [("!!!", "project-1"), ("你好", "project-2")]:
            with self.subTest(title=title):
                project = Project.objects.create(
                    title=title,
                    date_completed="2025-01-01",
                    is_featured=True,
                )
                project.refresh_from_db()
                self.assertEqual(project.slug, expected_slug)
                project.save()
                project.refresh_from_db()
                self.assertEqual(project.slug, expected_slug)
                detail_response = self.client.get(project.get_absolute_url())
                self.assertEqual(detail_response.status_code, 200)
                self.assertEqual(detail_response.context["project"], project)
                projects.append(project)

        for route in ["home/main_page", "home/projects"]:
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertEqual(response.status_code, 200)
                for project in projects:
                    self.assertContains(
                        response, f'href="{project.get_absolute_url()}"'
                    )


# ContactForm


@override_settings(
    RECAPTCHA_PUBLIC_KEY=" synthetic-site-key ",
    RECAPTCHA_PRIVATE_KEY=" synthetic-secret-key ",
    RECAPTCHA_VERIFY_URL=" https://recaptcha.example.invalid/verify ",
)
class ContactFormTests(BaseTestWithTempMedia):
    def test_compact_challenge_is_rendered_on_both_pages_and_in_htmx_fragment(self):
        widget = '<div class="g-recaptcha" data-sitekey="synthetic-site-key" data-size="compact"></div>'
        for route in ("home/main_page", "contact"):
            with self.subTest(route=route):
                page = self.client.get(reverse(route))
                self.assertContains(page, widget, html=True)
                self.assertRegex(
                    page.content.decode(),
                    r'<p id="contact-success" role="status" aria-live="polite" aria-atomic="true"'
                    r'[^>]*></p>\s*<div id="contact-form-slot">',
                )
        with self.assertNumQueries(0):
            response = self.client.post(reverse("contact"), HTTP_HX_REQUEST="true")
        self.assertEqual(response.headers["X-Contact-Fragment"], "true")
        self.assertContains(response, widget, html=True, status_code=400)
        self.assertNotContains(response, "data-contact-success", status_code=400)

    valid_data = {
        "name": "Example Visitor",
        "email": "visitor@example.test",
        "message": "Hello from the portfolio",
        "g-recaptcha-response": "synthetic-token",
    }

    @override_settings(
        DEFAULT_FROM_EMAIL="portfolio@test.com",
        CONTACT_TO_EMAIL="owner@test.com",
    )
    @patch("home.views.requests.post")
    def test_contact_form_with_valid_data(self, mock_post):
        mock_post.return_value.status_code = 200
        mock_post.return_value.json.return_value = {"success": True}

        data = {
            "name": "Testi Mies",
            "email": "testi@testi.fi",
            "message": "Hello there!",
            "g-recaptcha-response": "valid-token",
        }

        with self.assertNumQueries(0):
            response = self.client.post(reverse("contact"), data, HTTP_HX_REQUEST="true")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "home/partials/contact_form.html")
        self.assertNotContains(response, "<html")
        self.assertContains(
            response,
            "<template data-contact-success>Thanks! Your message was sent. I’ll get back to you.</template>",
            html=True,
        )
        self.assertNotContains(response, 'role="status"')
        self.assertEqual(response["X-Contact-Fragment"], "true")
        self.assertFalse(response.context["form"].is_bound)

    def test_contact_form_with_invalid_data(self):
        data = {
            "name": "",
            "email": "testi@testi.fi",
            "message": "Hello there!",
            "g-recaptcha-response": "valid-token",
        }

        for headers in ({}, {"HTTP_HX_REQUEST": "true"}):
            with self.subTest(headers=headers):
                with self.assertNumQueries(0 if headers else 2):
                    response = self.client.post(reverse("contact"), data, **headers)
                self.assertContains(response, 'aria-describedby="id_name_error"', status_code=400)
                self.assertContains(response, 'role="alert"', status_code=400)
                self.assertContains(response, "Hello there!", status_code=400)
                self.assertFormError(response.context["form"], "name", "This field is required.")
                if headers:
                    self.assertEqual(response["X-Contact-Fragment"], "true")
                    self.assertNotContains(response, "<html", status_code=400)
                else:
                    self.assertNotIn("X-Contact-Fragment", response)
                    self.assertContains(
                        response, "<title>Contact | Message not sent</title>", status_code=400
                    )
                    self.assertRegex(
                        response.content.decode(), r'</h1>\s*<div role="alert"[^>]+data-contact-feedback'
                    )
                    self.assertContains(response, "Check the highlighted fields", count=1, status_code=400)
        self.assertEqual(mail.outbox, [])

    @override_settings(
        DEFAULT_FROM_EMAIL=" portfolio@test.com ",
        CONTACT_TO_EMAIL=" owner@test.com ",
    )
    @patch("home.views.requests.post")
    def test_contact_form_sends_email(self, mock_post):
        mock_post.return_value.status_code = 200
        mock_post.return_value.json.return_value = {"success": True}

        data = {
            "name": "Testi Mies",
            "email": "testi@testi.fi",
            "message": "Hello there!",
            "g-recaptcha-response": " valid-token ",
        }

        failure = self.client.post(reverse("contact"), {**data, "g-recaptcha-response": ""})
        self.assertContains(failure, "Please complete the reCAPTCHA.", status_code=400)
        response = self.client.post(reverse("contact"), data)
        self.assertRedirects(response, reverse("contact"), fetch_redirect_response=False)
        confirmation = self.client.get(response.url)
        self.assertContains(confirmation, "<title>Contact | Message sent</title>")
        self.assertRegex(confirmation.content.decode(), r'</h1>\s*<p role="status"')
        self.assertContains(confirmation, "Your message was sent")
        self.assertNotContains(confirmation, "Please complete the reCAPTCHA.")
        self.assertNotContains(self.client.get(response.url), "Your message was sent")
        mock_post.assert_called_once_with(
            "https://recaptcha.example.invalid/verify",
            data={
                "secret": "synthetic-secret-key",
                "response": "valid-token",
                "remoteip": "127.0.0.1",
            },
            timeout=10,
            allow_redirects=False,
        )

        self.assertEqual(len(mail.outbox), 1)

        email = mail.outbox[0]

        self.assertEqual(
            email.subject,
            "Contact Form Submission from Testi Mies",
        )
        self.assertEqual(
            email.body,
            "Name: Testi Mies\nEmail: testi@testi.fi\n\nMessage:\nHello there!",
        )
        self.assertEqual(email.from_email, "portfolio@test.com")
        self.assertEqual(email.to, ["owner@test.com"])
        self.assertEqual(email.reply_to, ["testi@testi.fi"])

    @patch("home.views.requests.post")
    def test_contact_form_requires_recaptcha(self, verify):
        for token in ({}, {"g-recaptcha-response": " \t\r\n "}):
            data = {**self.valid_data, **token}
            if not token:
                del data["g-recaptcha-response"]
            for headers in ({}, {"HTTP_HX_REQUEST": "true"}):
                with self.subTest(token=token, headers=headers):
                    response = self.client.post(reverse("contact"), data, **headers)
                    self.assertContains(response, "Please complete the reCAPTCHA.", status_code=400)
        verify.assert_not_called()
        self.assertEqual(mail.outbox, [])

    @patch("home.views.requests.post")
    def test_contact_form_rejects_failed_recaptcha(self, mock_post):
        mock_post.return_value.status_code = 200
        mock_post.return_value.json.return_value = {"success": False}

        data = {
            "name": "Testi Mies",
            "email": "testi@testi.fi",
            "message": "Hello there!",
            "g-recaptcha-response": "invalid-token",
        }

        for headers in ({}, {"HTTP_HX_REQUEST": "true"}):
            with self.subTest(headers=headers), self.assertNumQueries(0 if headers else 2):
                response = self.client.post(reverse("contact"), data, **headers)
                self.assertContains(
                    response, "reCAPTCHA verification failed. Please try again.", status_code=400
                )
        self.assertEqual(mail.outbox, [])

    @patch("home.views.requests.post")
    def test_name_rejects_submitted_line_breaks_before_verification_or_delivery(self, verify):
        for name in ("Example\rVisitor", "Example\nVisitor", "\r\nExample Visitor"):
            for headers in ({}, {"HTTP_HX_REQUEST": "true"}):
                with self.subTest(name=name, headers=headers):
                    response = self.client.post(
                        reverse("contact"), {**self.valid_data, "name": name}, **headers
                    )
                    self.assertContains(response, "Enter your name on a single line.", status_code=400)
        verify.assert_not_called()
        self.assertEqual(mail.outbox, [])

    @patch("home.views.requests.post")
    def test_invalid_verification_responses_fail_closed(self, verify):
        for status, body, expected_status in (
            (200, b"{", 502),
            (200, b"[]", 502),
            (200, b'{"success": "true"}', 400),
            (200, b'{"success": 1}', 400),
            (302, b'{"success": true}', 502),
            (503, b'{"success": true}', 502),
        ):
            verification = requests.Response()
            verification.status_code = status
            verification._content = body
            verify.return_value = verification
            for headers in ({}, {"HTTP_HX_REQUEST": "true"}):
                with self.subTest(status=status, body=body, headers=headers):
                    response = self.client.post(reverse("contact"), self.valid_data, **headers)
                    self.assertContains(response, 'role="alert"', status_code=expected_status)
                    self.assertNotContains(response, "Your message was sent", status_code=expected_status)
                    self.assertEqual(response.get("X-Contact-Fragment"), "true" if headers else None)
        self.assertEqual(mail.outbox, [])

    @patch("home.views.requests.post")
    def test_blank_challenge_settings_prevent_verification(self, verify):
        for setting in ("RECAPTCHA_PUBLIC_KEY", "RECAPTCHA_PRIVATE_KEY", "RECAPTCHA_VERIFY_URL"):
            with self.subTest(setting=setting), self.settings(**{setting: " \t "}):
                for headers in ({}, {"HTTP_HX_REQUEST": "true"}):
                    response = self.client.post(reverse("contact"), self.valid_data, **headers)
                    self.assertContains(response, "The reCAPTCHA challenge is unavailable", status_code=502)
        verify.assert_not_called()
        self.assertEqual(mail.outbox, [])

    @patch("home.views.requests.post")
    def test_blank_mail_settings_prevent_delivery(self, verify):
        verify.return_value.status_code = 200
        verify.return_value.json.return_value = {"success": True}
        for setting in ("DEFAULT_FROM_EMAIL", "CONTACT_TO_EMAIL"):
            with self.subTest(setting=setting), self.settings(**{setting: " \t "}):
                for headers in ({}, {"HTTP_HX_REQUEST": "true"}):
                    response = self.client.post(reverse("contact"), self.valid_data, **headers)
                    self.assertContains(response, "Email is not configured", status_code=500)
        self.assertEqual(mail.outbox, [])

    def test_csrf_rejection_has_no_fragment_marker(self):
        client = Client(enforce_csrf_checks=True)
        with patch("home.views.requests.post") as verify:
            response = client.post(reverse("contact"), self.valid_data, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("X-Contact-Fragment", response)
        verify.assert_not_called()
        self.assertEqual(mail.outbox, [])

    @override_settings(RECAPTCHA_VERIFY_URL=None)
    def test_unavailable_challenge_offers_only_the_public_address(self):
        profile = Profile.objects.create(name="Example Author", email="public@example.test")
        response = self.client.get(reverse("contact"))
        self.assertContains(response, "The reCAPTCHA challenge is unavailable")
        self.assertContains(response, 'href="mailto:public@example.test"')
        self.assertNotContains(response, "contact@example.invalid")
        profile.email = ""
        profile.save()
        self.assertNotContains(self.client.get(reverse("contact")), "mailto:")

        with patch("home.views.requests.post") as verify, self.assertNumQueries(0):
            response = self.client.post(reverse("contact"), self.valid_data, HTTP_HX_REQUEST="true")
        self.assertContains(response, "The reCAPTCHA challenge is unavailable", status_code=502)
        verify.assert_not_called()
        self.assertEqual(mail.outbox, [])

    @patch("home.views.requests.post")
    def test_verification_outage_never_sends(self, verify):
        verify.side_effect = requests.Timeout
        with self.assertNumQueries(0):
            response = self.client.post(reverse("contact"), self.valid_data, HTTP_HX_REQUEST="true")
        self.assertEqual(response["X-Contact-Fragment"], "true")
        self.assertContains(response, "Could not verify reCAPTCHA right now", status_code=502)
        self.assertEqual(mail.outbox, [])

    @patch("home.views.requests.post")
    def test_delivery_failure_keeps_input_and_shows_error(self, verify):
        verify.return_value.status_code = 200
        verify.return_value.json.return_value = {"success": True}
        for outcome in (0, OSError("Synthetic service failure")):
            with self.subTest(outcome=repr(outcome)), patch(
                "home.views.EmailMessage.send", side_effect=[outcome]
            ), self.assertNumQueries(0):
                response = self.client.post(
                    reverse("contact"), self.valid_data, HTTP_HX_REQUEST="true"
                )
            self.assertContains(response, "Email sending failed", status_code=500)
            self.assertContains(response, self.valid_data["message"], status_code=500)
            self.assertNotContains(response, "Your message was sent", status_code=500)
            self.assertEqual(response["X-Contact-Fragment"], "true")


class ProfileUploadTests(TestCase):
    def test_profile_upload_is_saved_and_readable(self):
        image = BytesIO()
        Image.new("RGB", (100, 100), color="blue").save(image, "JPEG")
        profile = Profile.objects.create(
            name="Image upload test",
            bio="Hello World!",
            profile_image=SimpleUploadedFile(
                "test_image.jpg", image.getvalue(), content_type="image/jpeg"
            ),
        )

        profile.refresh_from_db()
        with profile.profile_image.open("rb") as uploaded:
            with Image.open(uploaded) as stored:
                self.assertEqual(stored.size, (100, 100))
                self.assertEqual(stored.format, "JPEG")
