import unittest

from scripts.ci.check_docs import find_placeholders


class DocumentationTests(unittest.TestCase):
    def test_reports_unfilled_prose_token_and_line(self):
        markdown = "# Setup\n\nAsk {{PROJECT_OWNER}} for the URL {{PROJECT_URL}}."
        self.assertEqual(
            list(find_placeholders(markdown)), [(3, "{{PROJECT_OWNER}}"), (3, "{{PROJECT_URL}}")]
        )

    def test_allows_documentation_examples_and_template_syntax(self):
        markdown = (
            "Django renders {{ title }}, {{title}}, and {{ UPPERCASE }}.\n"
            "Use `{{THIS_IS_INLINE_CODE}}` as an example.\n"
            "Use ``a ` {{THIS_IS_ALSO_INLINE_CODE}} a`` for a double delimiter.\n"
            "````django\n"
            "{{FENCED_EXAMPLE}}\n"
            "```\n"
            "{{STILL_FENCED}}\n"
            "````\n"
            "~~~shell\n"
            "{{SHELL_EXAMPLE}}\n"
            "~~~\n"
            "    {{INDENTED_EXAMPLE}}\n"
            "Only {{UNFILLED}} is prose."
        )
        self.assertEqual(list(find_placeholders(markdown)), [(13, "{{UNFILLED}}")])
