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
FINDING = {
    **ISSUE,
    "number": 9,
    "title": "Check the actual review evidence",
    "labels": [{"name": "review-finding"}],
}
INCORPORATION = "- [ ] Incorporates review finding #9"
APPROVED_TASK = {
    **ISSUE,
    "body": f"## Acceptance criteria — owner-authorized follow-up (2026-12-12)\n{INCORPORATION}",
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
            "Closes #8\nFIXES #11",
            "Closes #8\nResolved: example/other#12",
            "Closes #8\nFix <https://github.com/example/other/issues/20>",
            "Closes #8\nCloses: #21",
            "Closes #8\nThe change fixed [#21](https://github.com/example/portfolio/issues/21).",
            "Closes #8\n~~~text\nCloses #9\n~~~",
            "Closes #8\n**Fixes** #9",
            "Closes #8\nResolves &#35;9",
            "Closes #8\n> Closes #9",
        ):
            with self.subTest(body=body), self.assertRaisesRegex(FormatError, "standalone"):
                validate_pr(TITLE, body, REPOSITORY, self.unexpected_lookup)

    def test_duplicates_and_too_many_links_never_reach_the_api(self):
        for body, reason in (
            ("Closes #8\nCloses #8", "distinct"),
            ("Closes #8\nCloses #9\ncloses #9", "distinct"),
            ("\n".join(f"Closes #{number}" for number in range(8, 19)), "at most ten"),
        ):
            with self.subTest(body=body), self.assertRaisesRegex(FormatError, reason):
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

    def test_incorporated_findings_and_ten_link_limit(self):
        for total in (2, 10):
            with self.subTest(total=total):
                findings = range(9, 8 + total)
                criteria = "\r\n".join(f"- [x] Incorporates review finding #{n}" for n in findings)
                issues = {
                    "8": {**ISSUE, "body": f"## Acceptance criteria\r\n### Findings\r\n{criteria}"},
                    **{str(n): {**FINDING, "number": n} for n in findings},
                }
                body = "\n".join(f"Closes #{number}" for number in issues)
                self.assertEqual(validate_pr(TITLE, body, REPOSITORY, issues.__getitem__), "8")

    def test_rejects_unincorporated_findings_before_lookup(self):
        for body in (
            "",
            "## Acceptance criteria\n- [ ] Incorporates review finding #99",
            f"## Evidence\n{INCORPORATION}",
            f"{INCORPORATION}\n## Acceptance criteria",
            f"## Acceptance criteria\n## Evidence\n{INCORPORATION}",
            f"## Acceptance criteria\n<!--\n{INCORPORATION}\n-->",
            f"## Acceptance criteria\n~~~md\n{INCORPORATION}\n~~~",
            f"~~~md\n## Acceptance criteria\n~~~\n{INCORPORATION}",
            f"## Acceptance criteria\n> {INCORPORATION}",
            f"## Acceptance criteria\n{INCORPORATION} (proposed)",
        ):
            with self.subTest(body=body), self.assertRaisesRegex(FormatError, "not incorporated"):
                lookup = {"8": {**ISSUE, "body": body}}.__getitem__
                validate_pr(TITLE, "Closes #8\nCloses #9", REPOSITORY, lookup)

    def test_invalid_finding_payloads_are_rejected(self):
        for fields, reason in (
            ({"state": "closed"}, "must be open"),
            ({"number": 99}, "issue in this repository"),
            ({"repository_url": f"{REPOSITORY}-other"}, "issue in this repository"),
            ({"pull_request": {}}, "issue in this repository"),
            ({"labels": []}, "must be labeled review-finding"),
            ({"labels": [{"name": "review-finding"}, {"name": "owner-task"}]}, "owner task"),
            ({"labels": [{"name": None}]}, "label data"),
            ({"title": "M0-T10: Other task"}, "without a milestone task ID"),
        ):
            with self.subTest(fields=fields), self.assertRaisesRegex(FormatError, reason):
                issues = {"8": APPROVED_TASK, "9": {**FINDING, **fields}}
                validate_pr(TITLE, "Closes #8\nCloses #9", REPOSITORY, issues.__getitem__)

    def test_primary_task_must_be_first(self):
        with self.assertRaisesRegex(FormatError, "same task ID"):
            issues = {"8": APPROVED_TASK, "9": FINDING}
            validate_pr(TITLE, "Closes #9\nCloses #8", REPOSITORY, issues.__getitem__)

    def test_malformed_acceptance_criteria_fail_closed(self):
        with self.assertRaisesRegex(FormatError, "usable task acceptance criteria"):
            validate_pr(TITLE, "Closes #8\nCloses #9", REPOSITORY, lambda number: ISSUE)

    def unexpected_lookup(self, number):
        self.fail(f"Invalid PR text triggered issue lookup for #{number}.")


class IssueLookupTests(unittest.TestCase):
    @patch("scripts.ci.pr_format.build_opener")
    def test_additional_issue_lookup_fails_closed(self, build_opener):
        opener = build_opener.return_value
        for code, reason in ((404, "not found"), (301, "HTTP 301"), (503, "HTTP 503")):
            with self.subTest(code=code), self.assertRaisesRegex(FormatError, reason):
                opener.open.side_effect = [
                    BytesIO(json.dumps(APPROVED_TASK).encode()),
                    HTTPError(REPOSITORY, code, "", {}, None),
                ]
                validate_pr(
                    TITLE, "Closes #8\nCloses #9", REPOSITORY,
                    lambda number: fetch_issue(REPOSITORY, number, "synthetic-token"),
                )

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
