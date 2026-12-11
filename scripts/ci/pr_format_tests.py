import json
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from scripts.ci.pr_format import FormatError, fetch_issue, validate_pr

REPOSITORY = "https://api.github.com/repos/example/portfolio"
TITLE = "M0-T07: Full CI"
ISSUE = {
    "number": 8,
    "repository_url": REPOSITORY,
    "title": "M0-T07: Implement workflow",
    "state": "open",
    "labels": [],
}


class PullRequestFormatTests(unittest.TestCase):
    def test_valid_titles_and_bodies(self):
        for title, issue_title, body in (
            (TITLE, ISSUE["title"], "Closes #8\n\nSee #11, #12 and #20."),
            (TITLE, ISSUE["title"], "# Task\r\n\r\nCloses #8\r\n"),
            (TITLE, ISSUE["title"], "closes\t#8  "),
            (TITLE, ISSUE["title"], "<!-- Fixes #11 -->\nCloses #8\n<!-- Resolves #20"),
            ("M12-T103a: Bootstrap", "M12-T103a: Task", "CLOSES #8"),
        ):
            with self.subTest(title=title, body=body):
                def issue_lookup(number):
                    self.assertEqual(number, "8")
                    return {**ISSUE, "title": issue_title}

                self.assertEqual(validate_pr(title, body, REPOSITORY, issue_lookup), "8")

    def test_malformed_titles_never_reach_the_api(self):
        for title in (
            "", "T07: Full CI", "M-T07: Full CI", "M0-T7: Full CI",
            "M0-T07A: Full CI", "M0-T07ab: Full CI", "m0-T07: Full CI",
            " M0-T07: Full CI", "M0-T07:Full CI", "M0-T07: ",
        ):
            with self.subTest(title=title), self.assertRaisesRegex(FormatError, "milestone task ID"):
                validate_pr(title, "Closes #8", REPOSITORY, self.unexpected_lookup)

    def test_missing_or_additional_references_never_reach_the_api(self):
        for body in (
            None, "", "# Task\n\nCloses #\n\n<!-- PR template -->", "<!-- Closes #8 -->",
            "<!--\nCloses #8", "~~~text\nCloses #8\n~~~", "Clo<!-- hidden -->ses #8",
            "Closes #0", "Closes #08", "Closes #8abc",
            "Closes #8.", "- Closes #8", "See Closes #8", "Fixes #8",
            "Closes #8\nCloses #8", "Closes #8\nCloses #9", "Closes #8\nFIXES #11",
            "Closes #8\nResolved: example/other#12",
            "Closes #8\nFix <https://github.com/example/other/issues/20>",
            "Closes #8\nCloses: #21",
            "Closes #8\nThe change fixed [#21](https://github.com/example/portfolio/issues/21).",
        ):
            with self.subTest(body=body), self.assertRaisesRegex(FormatError, "exactly one"):
                validate_pr(TITLE, body, REPOSITORY, self.unexpected_lookup)

    def test_rejects_mismatched_closed_and_non_task_targets(self):
        for fields, reason in (
            ({"state": "closed"}, "must be open"),
            ({"title": "M0-T09: Other task"}, "same task ID"),
            ({"title": "Unrelated issue"}, "same task ID"),
            ({"labels": [{"name": "owner-task"}]}, "owner task or a review finding"),
            ({"labels": [{"name": "review-finding"}]}, "owner task or a review finding"),
            ({"labels": None}, "label data"),
            ({"number": 11}, "issue in this repository"),
            ({"repository_url": f"{REPOSITORY}-other"}, "issue in this repository"),
            ({"pull_request": {}}, "issue in this repository"),
        ):
            with self.subTest(fields=fields), self.assertRaisesRegex(FormatError, reason):
                validate_pr(TITLE, "Closes #8", REPOSITORY, lambda number: {**ISSUE, **fields})

    def unexpected_lookup(self, number):
        self.fail(f"Invalid PR text triggered issue lookup for #{number}.")


class IssueLookupTests(unittest.TestCase):
    @patch("scripts.ci.pr_format.build_opener")
    def test_lookup_requests_the_issue_and_uses_the_returned_data(self, build_opener):
        opener = build_opener.return_value
        opener.open.return_value = BytesIO(json.dumps(ISSUE).encode())
        number = validate_pr(
            TITLE, "Closes #8", REPOSITORY,
            lambda number: fetch_issue(REPOSITORY, number, "synthetic-token"),
        )

        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, f"{REPOSITORY}/issues/8")
        self.assertEqual(request.get_header("Authorization"), "Bearer synthetic-token")
        self.assertEqual(number, "8")

    @patch("scripts.ci.pr_format.build_opener")
    def test_lookup_fails_closed(self, build_opener):
        opener = build_opener.return_value
        for code, reason in ((404, "not found"), (301, "HTTP 301"), (403, "HTTP 403"), (503, "HTTP 503")):
            with self.subTest(code=code), self.assertRaisesRegex(FormatError, reason):
                opener.open.side_effect = HTTPError(REPOSITORY, code, "", {}, None)
                validate_pr(
                    TITLE, "Closes #8", REPOSITORY,
                    lambda number: fetch_issue(REPOSITORY, number, "synthetic-token"),
                )

        opener.open.side_effect = URLError("unavailable")
        with self.assertRaisesRegex(FormatError, "usable data"):
            fetch_issue(REPOSITORY, "8", "synthetic-token")
        opener.open.side_effect = None
        opener.open.return_value = BytesIO(b"bad JSON")
        with self.assertRaisesRegex(FormatError, "usable data"):
            fetch_issue(REPOSITORY, "8", "synthetic-token")
