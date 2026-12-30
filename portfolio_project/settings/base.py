"""Shared environment-backed settings for development and production."""

import environ

from .common import *

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

# Production requires its own secret key in prod.py.
SECRET_KEY = env("SECRET_KEY", default="django-insecure-local-testing-key")

# Recaptcha (provide empty defaults for local runs)
RECAPTCHA_PUBLIC_KEY = env("RECAPTCHA_SITE_KEY", default="")
RECAPTCHA_PRIVATE_KEY = env("RECAPTCHA_SECRET_KEY", default="")

# CORS settings
CORS_ALLOWED_ORIGINS = env.list(
    "CORS_ALLOWED_ORIGINS",
    default=[
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
)
SORTING_CORS_ALLOWED_ORIGINS = env.list("SORTING_CORS_ALLOWED_ORIGINS", default=[])
