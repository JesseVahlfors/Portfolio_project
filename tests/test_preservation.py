from datetime import date
from xml.etree import ElementTree

from django.test import SimpleTestCase, TestCase

from home.models import Project


class PublicRouteTests(SimpleTestCase):
    def test_contact_remains_post_only(self):
        response = self.client.get("/contact/")
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "POST")

        response = self.client.post("/contact/")
        self.assertContains(response, "Please complete the reCAPTCHA.", status_code=400)
        self.assertContains(response, 'hx-post="/contact/"', status_code=400)

    def test_robots_advertises_the_canonical_sitemap(self):
        response = self.client.get("/robots.txt")
        self.assertContains(response, "User-agent: *")
        self.assertContains(response, "Sitemap: https://www.jessevahlfors.com/sitemap.xml")
        self.assertNotContains(response, "yourwebsite.com")
        self.assertEqual(response.headers["Content-Type"], "text/plain")


class ProjectRouteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.parser = Project.objects.create(
            title="JSON Parser project",
            slug="JSON-Parser",
            date_completed=date(2025, 1, 1),
            is_featured=True,
            link="/JSON_parser/",
            detail_description='Parse **JSON** & apply "strict" rules.',
            project_github="https://github.com/example/json-parser",
        )
        cls.compression = Project.objects.create(
            title="Compression Tool project",
            slug="jv-compression-tool",
            date_completed=date(2025, 1, 2),
            link="/compression_demo/",
        )

    def test_home_and_project_listing_keep_their_public_links(self):
        response = self.client.get("/")
        self.assertContains(response, 'hx-post="/contact/"')
        self.assertContains(response, 'href="/projects/JSON-Parser/"')

        response = self.client.get("/projects/")
        self.assertContains(response, 'href="/projects/JSON-Parser/"')
        self.assertContains(response, 'href="/projects/jv-compression-tool/"')

    def test_project_details_and_demos_link_to_each_other(self):
        for project_path, project, demo_path, demo_heading in (
            (
                "/projects/JSON-Parser/",
                self.parser,
                "/JSON_parser/",
                "Try the JSON Parser",
            ),
            (
                "/projects/jv-compression-tool/",
                self.compression,
                "/compression_demo/",
                "JV Compression Tool",
            ),
        ):
            with self.subTest(project_path=project_path):
                self.assertEqual(project.get_absolute_url(), project_path)
                detail = self.client.get(project_path)
                self.assertContains(detail, project.title)
                self.assertContains(detail, f'href="{demo_path}"')

                demo = self.client.get(demo_path)
                self.assertContains(demo, demo_heading)
                self.assertContains(demo, f'href="{project_path}"')

        self.assertEqual(self.client.get("/projects/json-parser/").status_code, 404)

    def test_project_sitemap_preserves_slug_spelling(self):
        response = self.client.get("/sitemap.xml", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("application/xml"))
        sitemap = ElementTree.fromstring(response.content)
        locations = {entry.text for entry in sitemap.findall("{*}url/{*}loc")}
        self.assertEqual(
            locations,
            {
                "https://testserver/",
                "https://testserver/projects/",
                "https://testserver/projects/JSON-Parser/",
                "https://testserver/projects/jv-compression-tool/",
            },
        )

    def test_project_metadata_is_plain_text_and_overview_renders_safe_markdown(self):
        response = self.client.get("/projects/JSON-Parser/")
        self.assertContains(
            response,
            '<meta name="description" '
            'content="Parse JSON &amp; apply &quot;strict&quot; rules.">',
            html=True,
        )
        self.assertContains(
            response,
            '<p>Parse <strong>JSON</strong> &amp; apply &quot;strict&quot; rules.</p>',
            html=True,
        )
        self.assertContains(response, f'href="{self.parser.project_github}"', count=2)

    def test_project_metadata_falls_back_to_title_without_a_description(self):
        response = self.client.get("/projects/jv-compression-tool/")
        self.assertContains(
            response,
            '<meta name="description" content="Compression Tool project">',
            html=True,
        )

    def test_project_omits_github_buttons_for_null_and_blank_urls(self):
        for project_github in (None, ""):
            with self.subTest(project_github=project_github):
                Project.objects.filter(pk=self.compression.pk).update(
                    project_github=project_github
                )
                response = self.client.get("/projects/jv-compression-tool/")
                self.assertNotContains(response, "GITHUB")
                self.assertNotContains(response, 'href="" target="_blank"')
