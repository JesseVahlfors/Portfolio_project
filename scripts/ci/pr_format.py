"""Validate the task and incorporated finding closures in a pull request."""

import json
import os
import re
from html import unescape
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scripts.ci.markdown import unfenced_lines

TASK_TITLE = re.compile(r"^(M[0-9]+-T[0-9]{2,}[a-z]?): \S")
HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
CLOSING_LINE = re.compile(r"^closes[ \t]+#([1-9][0-9]*)[ \t]*$", re.IGNORECASE)
CLOSING_REFERENCE = re.compile(
    r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)(?:\s*:\s*|\s+)"
    r"[\[<]?(?:"
    r"(?:[a-z0-9_.-]+/[a-z0-9_.-]+)?#[0-9]+"
    r"|https?://[^\s/<>]+/[a-z0-9_.-]+/[a-z0-9_.-]+/(?:issues|pull)/[0-9]+"
    r")",
    re.IGNORECASE,
)
NON_TASK_LABELS = {"owner-task", "review-finding"}
MAX_LINKED_ISSUES = 10
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
ACCEPTANCE_CRITERIA = re.compile(
    r"Acceptance criteria(?: [—–-] \S.*)?", re.IGNORECASE
)
INCORPORATED_FINDING = re.compile(
    r"^- \[[ xX]\] Incorporates review finding #([1-9][0-9]*)[ \t]*$"
)


class FormatError(Exception):
    """The PR or its closing target failed validation."""


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A transferred issue no longer belongs to the repository in the request.
        return None


def fetch_issue(repository_url, number, token):
    request = Request(
        f"{repository_url}/issues/{number}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with build_opener(RejectRedirects()).open(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 404:
            raise FormatError(f"Issue #{number} was not found in this repository.") from error
        raise FormatError(f"GitHub issue lookup failed (HTTP {error.code}).") from error
    except (OSError, HTTPException, ValueError) as error:
        raise FormatError("GitHub issue lookup did not return usable data.") from error


def visible_markdown(body):
    # Mask comments without joining text across them or changing line boundaries.
    return HTML_COMMENT.sub(
        lambda comment: re.sub(r"[^\n]", " ", comment[0]),
        (body or "").replace("\r\n", "\n"),
    )


def closing_numbers(body):
    remaining = body.splitlines()
    numbers = []
    for line_number, line in unfenced_lines(body):
        if match := CLOSING_LINE.fullmatch(line):
            numbers.append(match[1])
            remaining[line_number - 1] = ""

    other_text = "\n".join(remaining)
    normalized = re.sub(r"[`*_~\\]", "", unescape(other_text))
    if not numbers or CLOSING_REFERENCE.search(other_text) or CLOSING_REFERENCE.search(normalized):
        raise FormatError("Use only standalone 'Closes #N' lines, with the primary task first.")
    if len(set(numbers)) != len(numbers):
        raise FormatError("Closing references must be distinct.")
    if len(numbers) > MAX_LINKED_ISSUES:
        raise FormatError("GitHub allows at most ten linked issues per PR.")
    return numbers


def incorporated_findings(body):
    if not isinstance(body, str):
        raise FormatError("GitHub issue lookup did not return usable task acceptance criteria.")

    findings = set()
    criteria_level = None
    for _, line in unfenced_lines(visible_markdown(body)):
        if heading := HEADING.fullmatch(line):
            level = len(heading[1])
            if criteria_level is not None and level <= criteria_level:
                break
            if criteria_level is None and ACCEPTANCE_CRITERIA.fullmatch(heading[2]):
                criteria_level = level
        elif criteria_level is not None and (match := INCORPORATED_FINDING.fullmatch(line)):
            findings.add(match[1])
    return findings


def open_issue(number, repository_url, lookup_issue):
    issue = lookup_issue(number)
    if (
        not isinstance(issue, dict)
        or str(issue.get("number")) != number
        or str(issue.get("repository_url", "")).casefold() != repository_url.casefold()
        or "pull_request" in issue
    ):
        raise FormatError(f"#{number} must be an issue in this repository.")
    if issue.get("state") != "open":
        raise FormatError(f"Issue #{number} must be open.")

    return issue


def issue_labels(issue):
    labels = issue.get("labels")
    if not isinstance(labels, list) or not all(
        isinstance(label, dict) and isinstance(label.get("name"), str) for label in labels
    ):
        raise FormatError("GitHub issue lookup did not return usable label data.")
    return {label["name"].casefold() for label in labels}


def validate_pr(title, body, repository_url, lookup_issue):
    title_match = TASK_TITLE.match(title)
    if not title_match:
        raise FormatError("Start the PR title with its milestone task ID, e.g. 'M0-T07: Full CI'.")

    primary, *findings = closing_numbers(visible_markdown(body))
    issue = open_issue(primary, repository_url, lookup_issue)
    issue_title = issue.get("title")
    issue_match = TASK_TITLE.match(issue_title) if isinstance(issue_title, str) else None
    if not issue_match or issue_match.group(1) != title_match.group(1):
        raise FormatError(f"Issue #{primary} must start with the same task ID as the PR title.")
    if NON_TASK_LABELS & issue_labels(issue):
        raise FormatError(f"Issue #{primary} is an owner task or a review finding.")

    if findings:
        incorporated = incorporated_findings(issue.get("body"))
        for number in findings:
            if number not in incorporated:
                raise FormatError(f"Review finding #{number} is not incorporated into task acceptance criteria.")
            finding = open_issue(number, repository_url, lookup_issue)
            labels = issue_labels(finding)
            if "review-finding" not in labels or "owner-task" in labels:
                raise FormatError(f"Issue #{number} must be labeled review-finding and cannot be an owner task.")
            finding_title = finding.get("title")
            if not isinstance(finding_title, str) or TASK_TITLE.match(finding_title):
                raise FormatError(f"Issue #{number} must be a review finding without a milestone task ID.")

    return primary


def main():
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        pr = event["pull_request"]
        api_url = os.environ["GITHUB_API_URL"].rstrip("/")
        repository_url = f'{api_url}/repos/{os.environ["GITHUB_REPOSITORY"]}'
        token = os.environ["GITHUB_TOKEN"]
        number = validate_pr(
            pr["title"],
            pr["body"],
            repository_url,
            lambda number: fetch_issue(repository_url, number, token),
        )
    except FormatError as error:
        raise SystemExit(str(error)) from error
    except (KeyError, OSError, TypeError, ValueError) as error:
        raise SystemExit("Unable to read the pull request event or API configuration.") from error
    print(f"PR format and closing references verified for primary task #{number}.")


if __name__ == "__main__":
    main()
