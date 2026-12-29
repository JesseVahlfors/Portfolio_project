"""Production settings for Render (or other hosts).

Set DJANGO_SETTINGS_MODULE to portfolio_project.settings.prod in production.
"""

import os

import dj_database_url
from boto3 import session
from botocore.config import Config

from .base import *

# Production flags
DEBUG = False
SECRET_KEY = env("SECRET_KEY")

# Allowed hosts can be provided via env or fallback to common host
ALLOWED_HOSTS = env.list(
    "ALLOWED_HOSTS",
    default=["portfolio-project-jn1z.onrender.com", "www.jessevahlfors.com"],
)

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
CSRF_TRUSTED_ORIGINS = env.list(
    "CSRF_TRUSTED_ORIGINS", default=["https://www.jessevahlfors.com"]
)

# Enable trust only after verifying that all ingress paths replace
# X-Forwarded-Proto and that untrusted callers cannot reach Gunicorn directly.
# See deployment_checklist.md for the Render release gate.
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if env.bool("TRUST_X_FORWARDED_PROTO", default=False)
    else None
)
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=3600)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=False)
SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", default=False)

# Database: use dj-database-url for Render-style DATABASE_URL
DATABASES = {"default": dj_database_url.config(conn_max_age=600, ssl_require=True)}

# AWS / S3 storage (Backblaze B2 via S3 compatible endpoint)
AWS_ACCESS_KEY_ID = os.getenv("B2_APPLICATION_KEY_ID")
AWS_SECRET_ACCESS_KEY = os.getenv("B2_APPLICATION_KEY")
AWS_STORAGE_BUCKET_NAME = os.getenv("B2_BUCKET_NAME")
AWS_S3_REGION_NAME = os.getenv("B2_REGION_NAME", "us-west-002")
AWS_S3_ENDPOINT_URL = f"https://s3.{AWS_S3_REGION_NAME}.backblazeb2.com"
AWS_S3_ADDRESSING_STYLE = "virtual"
AWS_QUERYSTRING_AUTH = False
AWS_LOCATION = "media/"

AWS_REQUEST_CHECKSUM_CALCULATION = os.getenv(
    "AWS_REQUEST_CHECKSUM_CALCULATION", "WHEN_REQUIRED"
)
AWS_RESPONSE_CHECKSUM_VALIDATION = os.getenv(
    "AWS_RESPONSE_CHECKSUM_VALIDATION", "WHEN_REQUIRED"
)

boto3_session = session.Session()
boto3_session._session.set_config_variable(
    "s3",
    {
        "checksum_calculation": AWS_REQUEST_CHECKSUM_CALCULATION,
        "checksum_validation": AWS_RESPONSE_CHECKSUM_VALIDATION,
    },
)

STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
    },
    "project_diagrams": {
        "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
        "OPTIONS": {"file_overwrite": False},
    },
    "workflow_images": {
        "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
        "OPTIONS": {
            "file_overwrite": False,
            "client_config": Config(
                connect_timeout=3,
                read_timeout=10,
                # An ambiguous PUT must not be replayed against a versioned bucket.
                retries={"mode": "standard", "total_max_attempts": 1},
                s3={"addressing_style": AWS_S3_ADDRESSING_STYLE},
                request_checksum_calculation=AWS_REQUEST_CHECKSUM_CALCULATION,
                response_checksum_validation=AWS_RESPONSE_CHECKSUM_VALIDATION,
            ),
        },
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# Email backend for production
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"

EMAIL_HOST = os.getenv("EMAIL_HOST")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "true").lower() == "true"

EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD")

DEFAULT_FROM_EMAIL = os.getenv(
    "DEFAULT_FROM_EMAIL",
    EMAIL_HOST_USER,  # sensible fallback
)

CONTACT_TO_EMAIL = os.getenv(
    "CONTACT_TO_EMAIL",
    EMAIL_HOST_USER,  # sensible fallback
)

# Production logging
import logging

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "level": "ERROR",
            "class": "logging.StreamHandler",
        },
        "mail_admins": {
            "level": "ERROR",
            "class": "django.utils.log.AdminEmailHandler",
        },
    },
    "root": {
        "handlers": ["console", "mail_admins"],
        "level": "ERROR",
    },
    "loggers": {
        "django": {
            "handlers": ["console", "mail_admins"],
            "level": "ERROR",
            "propagate": True,
        },
        "django.request": {
            "handlers": ["console", "mail_admins"],
            "level": "ERROR",
            "propagate": False,
        },
        "django.security": {
            "handlers": ["console", "mail_admins"],
            "level": "ERROR",
            "propagate": False,
        },
        "boto3": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "botocore": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}
