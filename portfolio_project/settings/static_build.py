"""Settings for building and checking static assets in a clean checkout."""

from .base import *  # noqa: F403

SECRET_KEY = "django-insecure-static-build-only"
DEBUG = False

DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
