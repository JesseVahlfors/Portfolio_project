"""Test settings that use only disposable local services."""

import os
from tempfile import TemporaryDirectory

from django.core.exceptions import ImproperlyConfigured

from .common import *

# libpq independently reads PG* variables. That includes connection service
# files and PGHOSTADDR, which can bypass an otherwise safe Django HOST.
if any(name.upper().startswith("PG") for name in os.environ):
    raise ImproperlyConfigured("Unset inherited PG* variables before running tests.")

_test_host = os.environ.get("TEST_DATABASE_HOST", "127.0.0.1")
if _test_host not in {"127.0.0.1", "::1"}:
    raise ImproperlyConfigured("TEST_DATABASE_HOST must be 127.0.0.1 or ::1.")

_test_port = os.environ.get("TEST_DATABASE_PORT", "55432")
if not (
    _test_port.isascii()
    and _test_port.isdecimal()
    and len(_test_port) <= 5
    and 1 <= int(_test_port) <= 65535
):
    raise ImproperlyConfigured("TEST_DATABASE_PORT must be a TCP port from 1 to 65535.")

SECRET_KEY = "django-insecure-portfolio-test-only"
DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "portfolio_test",
        "USER": "portfolio_test",
        "PASSWORD": "portfolio-test-only",
        "HOST": _test_host,
        "PORT": _test_port,
        "OPTIONS": {
            "hostaddr": _test_host,
            "connect_timeout": 5,
            "sslmode": "disable",
            "gssencmode": "disable",
        },
        "TEST": {"NAME": "test_portfolio_test"},
    },
}

_test_media = TemporaryDirectory(prefix="portfolio-test-media-")
MEDIA_ROOT = _test_media.name
MEDIA_URL = "/media/"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
DEFAULT_FROM_EMAIL = "portfolio@example.invalid"
CONTACT_TO_EMAIL = "contact@example.invalid"

RECAPTCHA_PUBLIC_KEY = ""
RECAPTCHA_PRIVATE_KEY = ""
RECAPTCHA_VERIFY_URL = None
