"""Validation for Project.link; other link fields retain their existing policy."""

import re
from unicodedata import category
from urllib.parse import unquote, urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from .markdown import is_safe_http_url, is_safe_root_relative_url

PROJECT_LINK_MAX_LENGTH = 200
_INVALID_PERCENT_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_ABSOLUTE_URL = URLValidator(schemes=["http", "https"])


def validate_project_link(value):
    """Accept an unchanged HTTP(S) URL or a safe root-relative path."""
    if value in ("", None):
        return

    invalid = ValidationError(
        "Enter a valid HTTP/HTTPS URL or safe root-relative path.",
        code="invalid",
    )
    # Bound decoding work even when called before Django's length validator.
    if len(value) > PROJECT_LINK_MAX_LENGTH:
        raise ValidationError(
            "Ensure this value has at most 200 characters.", code="max_length"
        )

    if (
        any(ch.isspace() for ch in value)
        or _INVALID_PERCENT_ESCAPE.search(value)
        or any(ch in '<>"{}|^' for ch in value)
    ):
        raise invalid

    # Check before parsing: urlsplit can silently discard some control
    # characters. Also reject encoded (including nested) unsafe characters.
    root_relative = value.startswith("/")
    candidate = value
    while True:
        if (
            any(ch == "\\" or category(ch) == "Cc" for ch in candidate)
            or (root_relative and candidate.startswith("//"))
        ):
            raise invalid
        decoded = unquote(candidate)
        if decoded == candidate:
            break
        candidate = decoded

    try:
        if root_relative:
            if not is_safe_root_relative_url(value):
                raise invalid
        else:
            if not is_safe_http_url(value, allow_http=True):
                raise invalid
            _ABSOLUTE_URL(value)
            parsed = urlsplit(value)
            if not parsed.hostname:
                raise invalid
            # Accessing port validates its syntax and range.
            _ = parsed.port
    except ValueError as error:
        raise invalid from error
