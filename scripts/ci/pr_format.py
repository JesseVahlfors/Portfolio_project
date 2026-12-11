"""Validate the single closing reference in a GitHub pull request."""

import json
import os
import re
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


def validate_pr(title, body, repository_url, lookup_issue):
    title_match = TASK_TITLE.match(title)
    if not title_match:
        raise FormatError("Start the PR title with its milestone task ID, e.g. 'M0-T07: Full CI'.")

    # Mask comments without joining text across them or changing line boundaries.
    visible_body = HTML_COMMENT.sub(
        lambda comment: re.sub(r"[^\n]", " ", comment[0]),
        (body or "").replace("\r\n", "\n"),
    )
    closing_lines = [
        match for _, line in unfenced_lines(visible_body) if (match := CLOSING_LINE.fullmatch(line))
    ]
    if len(closing_lines) != 1 or len(CLOSING_REFERENCE.findall(visible_body)) != 1:
        raise FormatError("Use exactly one issue-closing reference, 'Closes #N' on its own line.")

    number = closing_lines[0].group(1)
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

    issue_title = issue.get("title")
    issue_match = TASK_TITLE.match(issue_title) if isinstance(issue_title, str) else None
    if not issue_match or issue_match.group(1) != title_match.group(1):
        raise FormatError(f"Issue #{number} must start with the same task ID as the PR title.")

    labels = issue.get("labels")
    if not isinstance(labels, list) or not all(
        isinstance(label, dict) and isinstance(label.get("name"), str) for label in labels
    ):
        raise FormatError("GitHub issue lookup did not return usable label data.")
    if NON_TASK_LABELS.intersection(label["name"].casefold() for label in labels):
        raise FormatError(f"Issue #{number} is an owner task or a review finding.")

    return number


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
    print(f"PR format and closing target #{number} verified.")


if __name__ == "__main__":
    main()
