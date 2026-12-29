import re
import warnings
from datetime import date
from unittest.mock import patch
from xml.etree import ElementTree

from django.contrib.staticfiles import finders
from django.core.paginator import UnorderedObjectListWarning
from django.templatetags.static import static
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils.html import escape

from home.markdown import render_markdown
from home.models import Profile, Project, SiteContent
from home.sitemaps import ProjectsViewSitemap


LEGACY_DESCRIPTION = "Welcome to the portfolio of Jesse Vahlfors, a software developer."


def assert_metadata(test, response, *, title, description):
    test.assertContains(response, f"<title>{escape(title)}</title>", count=1)
    test.assertContains(
        response,
        f'<meta name="description" content="{escape(description)}">',
        count=1,
        html=True,
    )


class PublicRouteTests(SimpleTestCase):
    @override_settings(
        RECAPTCHA_PUBLIC_KEY="synthetic-site-key",
        RECAPTCHA_PRIVATE_KEY="synthetic-secret-key",
        RECAPTCHA_VERIFY_URL="https://recaptcha.example.invalid/verify",
    )
    def test_contact_rejects_unsupported_methods_and_keeps_fragments_db_light(self):
        response = self.client.put("/contact/")
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "GET, POST, HEAD, OPTIONS")

        response = self.client.post("/contact/", HTTP_HX_REQUEST="true")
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
        cls.case_study = Project.objects.create(
            title="Job Application Tracker",
            slug="job-application-tracker",
            date_completed=date(2025, 1, 3),
            skills=" Python, , Django , PostgreSQL, ",
        )

    def test_home_and_project_listing_keep_their_public_links(self):
        with self.assertNumQueries(4):
            response = self.client.get("/")
        self.assertContains(response, 'hx-post="/contact/"')
        self.assertContains(response, 'href="/projects/JSON-Parser/"')

        with self.assertNumQueries(3):
            response = self.client.get("/projects/")
        self.assertContains(response, 'href="/projects/JSON-Parser/"')
        self.assertContains(response, 'href="/projects/jv-compression-tool/"')
        self.assertContains(response, f'href="{self.case_study.get_absolute_url()}"')

    def test_case_study_without_public_links_or_hero_text(self):
        with self.assertNumQueries(3):
            response = self.client.get(self.case_study.get_absolute_url())
        self.assertNotContains(response, 'class="reading-links"')
        self.assertNotContains(response, 'class="reading-intro"')
        self.assertContains(response, "All projects", count=1)
        self.assertRegex(
            response.content.decode(), r'<a class="reading-back" href="/projects/">All projects</a>'
        )
        self.assertEqual(self.client.get("/projects/").status_code, 200)
        self.assertEqual(response.context["skills"], ["Python", "Django", "PostgreSQL"])
        for skill in response.context["skills"]:
            self.assertRegex(response.content.decode(), rf'<li[^>]*>\s*{skill}\s*</li>')
        self.assertNotRegex(response.content.decode(), r'<li[^>]*>\s*</li>')

    def test_each_public_link_appears_in_the_reading_header(self):
        for field, url in (
            ("link", "/JSON_parser/"),
            ("project_github", "https://github.com/example/project"),
            ("pypi_url", "https://pypi.org/project/example/"),
        ):
            with self.subTest(field=field):
                links = dict.fromkeys(("link", "project_github", "pypi_url"), "")
                links[field] = url
                Project.objects.filter(pk=self.case_study.pk).update(
                    **links, hero_text="Example introduction."
                )
                response = self.client.get(self.case_study.get_absolute_url())
                header = response.content.decode().split('<header class="reading-header">', 1)[1]
                header = header.split("</header>", 1)[0]
                self.assertIn('class="reading-links"', header)
                self.assertEqual(header.count(f'href="{url}"'), 1)
                self.assertIn("Example introduction.", header)
                self.assertIn("All projects", header)

    def test_overview_region_preserves_markdown_heading_levels(self):
        levels = range(2, 7)
        self.case_study.detail_description = "\n\n".join(
            f"{'#' * level} Section {level}" for level in levels
        )
        self.case_study.save(update_fields=["detail_description"])
        response = self.client.get(self.case_study.get_absolute_url())
        self.assertContains(response, "<h1", count=1)
        self.assertContains(response, 'id="project-overview"')
        overview = response.content.decode().split(
            'aria-labelledby="project-overview">', 1
        )[1].split("</section>", 1)[0]
        self.assertEqual(
            re.findall(r"<h([1-6])[^>]*>(.*?)</h\1>", overview),
            [(str(level), f"Section {level}") for level in levels],
        )

    def test_case_study_diagrams_render_only_on_the_case_study(self):
        template = "home/partials/project_diagram.html"
        diagrams = (
            (
                "home/diagrams/application-architecture.png",
                "The browser sends a session cookie to the REST API, which checks the "
                "session and accesses the database.",
                "Conceptual application architecture and session authentication boundary.",
            ),
            (
                "home/diagrams/automated-verification.png",
                "A code change triggers backend, frontend, and end-to-end browser checks, "
                "which feed into the verification results.",
                "Conceptual automated verification flow for a code change.",
            ),
        )
        for slot, (path, alt, caption) in enumerate(diagrams, start=1):
            prefix = f"diagram_{slot}"
            Project.objects.filter(pk=self.case_study.pk).update(**{
                f"{prefix}_image": path,
                f"{prefix}_alt": alt,
                f"{prefix}_caption": caption,
                f"{prefix}_label": ("Architecture", "Verification")[slot - 1],
            })
        response = self.client.get(self.case_study.get_absolute_url())
        self.assertTemplateUsed(response, template)
        for path, alt, caption in diagrams:
            with self.subTest(path=path):
                self.assertIsNotNone(finders.find(path))
                self.assertContains(
                    response,
                    '<figure class="mt-6"><picture class="project-diagram-bundled">'
                    f'<img src="{static(path)}" alt="{alt}" width="960" height="720" '
                    'loading="lazy" class="block h-auto max-w-full">'
                    f'</picture><figcaption class="mt-2">{caption}</figcaption></figure>',
                    html=True,
                    count=1,
                )

        for project in (self.parser, self.compression):
            with self.subTest(project=project.slug):
                other = self.client.get(project.get_absolute_url())
                self.assertTemplateNotUsed(other, template)
                for path, _, _ in diagrams:
                    self.assertNotContains(other, static(path))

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
                with self.assertNumQueries(3):
                    detail = self.client.get(project_path)
                self.assertContains(detail, project.title)
                self.assertContains(detail, f'href="{demo_path}"')

                with self.assertNumQueries(2):
                    demo = self.client.get(demo_path)
                self.assertContains(demo, demo_heading)
                self.assertContains(demo, f'href="{project_path}"')

        self.assertEqual(self.client.get("/projects/json-parser/").status_code, 404)

    def test_project_sitemap_preserves_slug_spelling(self):
        with self.assertNumQueries(2):
            response = self.client.get("/sitemap.xml", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("application/xml"))
        sitemap = ElementTree.fromstring(response.content)
        locations = {entry.text for entry in sitemap.findall("{*}url/{*}loc")}
        self.assertNotIn("https://www.jessevahlfors.com/contact/", locations)
        self.assertEqual(
            locations,
            {
                "https://testserver/",
                "https://testserver/projects/",
                "https://testserver/ai-workflows/",
                "https://testserver/projects/JSON-Parser/",
                "https://testserver/projects/jv-compression-tool/",
                "https://testserver/projects/job-application-tracker/",
            },
        )

    def test_project_sitemap_paginates_tied_dates_in_primary_key_order(self):
        Project.objects.update(date_completed=self.parser.date_completed)
        sitemap = ProjectsViewSitemap()
        sitemap.limit = 2

        with warnings.catch_warnings():
            warnings.simplefilter("error", UnorderedObjectListWarning)
            pages = [
                [project.get_absolute_url() for project in sitemap.paginator.page(number)]
                for number in (1, 2)
            ]

        self.assertEqual(
            pages,
            [
                [self.parser.get_absolute_url(), self.compression.get_absolute_url()],
                [self.case_study.get_absolute_url()],
            ],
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
        self.assertContains(response, f'href="{self.parser.project_github}"', count=1)

    def test_project_metadata_falls_back_to_title_without_a_description(self):
        response = self.client.get("/projects/jv-compression-tool/")
        self.assertContains(
            response,
            '<meta name="description" content="Compression Tool project">',
            html=True,
        )

    def test_project_metadata_separates_adjacent_sanitized_blocks(self):
        markdown = (
            "# Heading\n\n"
            "One  \nTwo\n\n"
            "- First\n- Second\n\n"
            "> Quoted\n\n"
            "---\n\n"
            "```\ncode\n```\n\n"
            "| Left | Right |\n| --- | --- |\n| A | B |"
        )
        self.parser.detail_description = markdown
        self.parser.save(update_fields=["detail_description"])
        rendered = render_markdown(markdown)
        compact_html = rendered.replace("\n", "")
        self.assertIn("<h2>Heading</h2><p>One<br>Two</p><ul><li>", compact_html)

        with patch("home.markdown.render_markdown", return_value=compact_html):
            response = self.client.get(self.parser.get_absolute_url())
        assert_metadata(
            self,
            response,
            title="JSON Parser project | Software Developer",
            description="Heading One Two First Second Quoted code Left Right A B",
        )
        with_heading_target = rendered.replace(
            "<h2>", '<h2 id="project-section-heading" tabindex="-1">', 1
        )
        self.assertContains(response, with_heading_target, html=True)

    def test_project_metadata_preserves_inline_continuity_and_decodes_entities_once(
        self,
    ):
        self.parser.detail_description = (
            "  pre**fix**[ed](/projects/) &amp; café\u00a0  ☕  \n"
            '`<b>literal</b>` `&lt;b&gt;`   "quoted"'
        )
        self.parser.save(update_fields=["detail_description"])
        response = self.client.get(self.parser.get_absolute_url())
        assert_metadata(
            self,
            response,
            title="JSON Parser project | Software Developer",
            description='prefixed & café ☕ <b>literal</b> &lt;b&gt; "quoted"',
        )
        self.assertContains(response, "&lt;b&gt;literal&lt;/b&gt;")

    def test_project_metadata_description_limit_includes_the_ellipsis(self):
        for size in (160, 161, 220):
            with self.subTest(size=size):
                overview = "é" * size
                self.parser.detail_description = f"**{overview}**"
                self.parser.save(update_fields=["detail_description"])
                response = self.client.get(self.parser.get_absolute_url())
                description = overview if size == 160 else "é" * 159 + "…"
                self.assertEqual(len(description), 160)
                assert_metadata(
                    self,
                    response,
                    title="JSON Parser project | Software Developer",
                    description=description,
                )
                self.assertContains(response, f"<strong>{overview}</strong>")

    def test_project_metadata_truncation_strips_trailing_space_before_ellipsis(self):
        self.parser.detail_description = ("x" * 158) + " yyyyyy zzz"
        self.parser.save(update_fields=["detail_description"])
        response = self.client.get(self.parser.get_absolute_url())
        expected = ("x" * 158) + "…"
        self.assertEqual(len(expected), 159)
        assert_metadata(
            self,
            response,
            title="JSON Parser project | Software Developer",
            description=expected,
        )

        # Exact-160 generated description and explicit seo_description override stay unchanged.
        exact_160 = ("a" * 150) + " " + ("b" * 9)
        self.assertEqual(len(exact_160), 160)
        self.parser.detail_description = exact_160
        self.parser.save(update_fields=["detail_description"])
        assert_metadata(
            self,
            self.client.get(self.parser.get_absolute_url()),
            title="JSON Parser project | Software Developer",
            description=exact_160,
        )

        override = ("c" * 158) + " d"
        self.assertEqual(len(override), 160)
        self.parser.seo_description = override
        self.parser.detail_description = ("x" * 158) + " yyyyyy zzz"
        self.parser.save(update_fields=["seo_description", "detail_description"])
        assert_metadata(
            self,
            self.client.get(self.parser.get_absolute_url()),
            title="JSON Parser project | Software Developer",
            description=override,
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


class PublicMetadataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Profile.objects.create(name="Example Author", professional_role="Engineer")
        cls.project = Project.objects.create(
            title="Example Project",
            date_completed=date(2025, 1, 1),
            detail_description="An **overview**.",
        )

    def test_site_descriptions_use_the_shared_default_on_full_pages(self):
        SiteContent.objects.update(
            default_seo_description=' Custom\t  "default" & <details> ',
            home_seo_title=" \t",
            home_seo_description=" \t",
            projects_seo_title="\n ",
            projects_seo_description="\n ",
        )
        for path, title in (
            ("/", "Home"),
            ("/projects/", "Projects"),
            ("/contact/", "Contact"),
            ("/JSON_parser/", "JSON Parser"),
            ("/compression_demo/", "JV Compression Tool"),
        ):
            with self.subTest(path=path):
                assert_metadata(
                    self,
                    self.client.get(path),
                    title=title,
                    description='Custom "default" & <details>',
                )

    def test_blank_or_missing_shared_content_uses_legacy_defaults(self):
        SiteContent.objects.update(default_seo_description=" \t")
        for missing in (False, True):
            if missing:
                SiteContent.objects.all().delete()
                Profile.objects.all().delete()
            for path, title in (
                ("/", "Home"),
                ("/projects/", "Projects"),
                ("/contact/", "Contact"),
                ("/JSON_parser/", "JSON Parser"),
                ("/compression_demo/", "JV Compression Tool"),
            ):
                with self.subTest(missing=missing, path=path):
                    assert_metadata(
                        self,
                        self.client.get(path),
                        title=title,
                        description=LEGACY_DESCRIPTION,
                    )

    def test_overrides_are_whitespace_normalized_escaped_and_use_the_full_title(self):
        for prefix, path in (
            ("home", "/"),
            ("projects", "/projects/"),
            ("", self.project.get_absolute_url()),
        ):
            title = f"{prefix or 'Detail'} & <Title> | Engineer"
            description = 'Read "more" & <details>'
            title_input = title.replace(" & ", "\t  &\n")
            description_input = description.replace(" & ", "\n\t&  ")
            if prefix:
                SiteContent.objects.update(
                    **{
                        f"{prefix}_seo_title": title_input,
                        f"{prefix}_seo_description": description_input,
                    },
                )
            else:
                Project.objects.filter(pk=self.project.pk).update(
                    seo_title=title_input, seo_description=description_input
                )
            with self.subTest(path=path):
                response = self.client.get(path)
                assert_metadata(self, response, title=title, description=description)
                self.assertContains(response, f'content="{escape(description)}"')

    def test_project_title_composition_and_description_fallback(self):
        Project.objects.filter(pk=self.project.pk).update(
            seo_title=" \t",
            seo_description=" \n",
            detail_description="![Image](/image.png)",
        )
        for name, role, suffix in (
            ("Example Author", "Engineer", "Example Author | Engineer"),
            ("Example Author", " \t", "Example Author | Software Developer"),
            (" \t", "Engineer", "Engineer"),
            (None, None, "Software Developer"),
        ):
            with self.subTest(name=name, role=role):
                if name is None:
                    Profile.objects.all().delete()
                else:
                    Profile.objects.update(name=name, professional_role=role)
                assert_metadata(
                    self,
                    self.client.get(self.project.get_absolute_url()),
                    title=f"Example Project | {suffix}",
                    description="Example Project",
                )

    def test_override_values_at_the_model_limits_are_preserved(self):
        title, description = "T" * 120, "é" * 160
        SiteContent.objects.update(
            home_seo_title=title,
            home_seo_description=description,
            projects_seo_title=title,
            projects_seo_description=description,
        )
        Project.objects.filter(pk=self.project.pk).update(
            seo_title=title, seo_description=description
        )
        for path in ("/", "/projects/", self.project.get_absolute_url()):
            with self.subTest(path=path):
                assert_metadata(
                    self, self.client.get(path), title=title, description=description
                )

    def test_overlong_overrides_fall_back_if_an_invalid_record_reaches_the_view(self):
        # PostgreSQL enforces these column limits. Simulate invalid loaded values.
        title, description = "T" * 121, "D" * 161
        site = SiteContent(
            default_seo_description=description,
            home_seo_title=title,
            home_seo_description=description,
            projects_seo_title=title,
            projects_seo_description=description,
        )
        self.project.seo_title = title
        self.project.seo_description = description
        with (
            patch("home.public_context.SiteContent.get_content", return_value=site),
            patch("home.views.ProjectDetailView.get_object", return_value=self.project),
        ):
            for path, expected_title, expected_description in (
                ("/", "Home", LEGACY_DESCRIPTION),
                ("/projects/", "Projects", LEGACY_DESCRIPTION),
                (
                    self.project.get_absolute_url(),
                    "Example Project | Example Author | Engineer",
                    "An overview.",
                ),
            ):
                with self.subTest(path=path):
                    assert_metadata(
                        self,
                        self.client.get(path),
                        title=expected_title,
                        description=expected_description,
                    )
