"""Verify collected assets and run a network-isolated production settings check."""

import json
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

CSS = Path("theme/static/css/dist/styles.css")
OUTPUTS = (CSS.parent, Path("staticfiles"))
MANIFEST = Path("staticfiles/staticfiles.json")
CSS_KEY = "css/dist/styles.css"
HASHED_CSS = re.compile(r"css/dist/styles\.[0-9a-f]{12}\.css")
CANONICAL_HOST = "www.jessevahlfors.com"
RENDER_HOST = "portfolio-project-jn1z.onrender.com"
HSTS_WARNINGS = ["security.W005", "security.W021"]


def verify_outputs():
    if not CSS.is_file() or CSS.stat().st_size == 0:
        raise SystemExit(f"Missing or empty Tailwind output: {CSS}")

    try:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        entry = manifest["paths"][CSS_KEY]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"{MANIFEST} could not resolve {CSS_KEY}.") from error
    if not isinstance(entry, str) or not HASHED_CSS.fullmatch(entry):
        raise SystemExit(f"{MANIFEST} must map {CSS_KEY} to a hashed CSS path.")
    hashed = MANIFEST.parent / entry
    if not hashed.is_file():
        raise SystemExit(f"Manifest target was not collected: {hashed}")

    tracked = subprocess.check_output(["git", "ls-files", "--", *OUTPUTS], text=True)
    if tracked:
        raise SystemExit(f"Generated assets are tracked:\n{tracked}")
    for path in (*OUTPUTS, CSS, MANIFEST, hashed):
        ignored = subprocess.run(["git", "check-ignore", "--quiet", "--", path], check=False)
        if ignored.returncode != 0:
            raise SystemExit(f"Could not verify the Git ignore rule for {path}.")

    print(f"Verified {CSS} ({CSS.stat().st_size} bytes), manifest target {hashed}, and Git rules.")


def verify_security_defaults():
    from django.conf import settings
    from django.test import Client, override_settings

    assert settings.SECURE_PROXY_SSL_HEADER is None
    assert settings.SESSION_COOKIE_SECURE
    assert settings.CSRF_TRUSTED_ORIGINS == [f"https://{CANONICAL_HOST}"]

    client = Client(HTTP_HOST=CANONICAL_HOST)
    login = "/admin/login/?next=/admin/"
    response = client.get(login, HTTP_X_FORWARDED_PROTO="https")
    assert response.status_code == 301, response.status_code
    assert response["Location"] == f"https://{CANONICAL_HOST}{login}"
    assert "Strict-Transport-Security" not in response

    response = client.get(login, secure=True)
    assert response.status_code == 200, response.status_code
    assert response["Strict-Transport-Security"] == "max-age=3600"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Frame-Options"] == "DENY"
    assert response["Referrer-Policy"] == "same-origin"
    assert response.cookies[settings.CSRF_COOKIE_NAME]["secure"]

    with override_settings(SECURE_SSL_REDIRECT=False):
        response = Client(HTTP_HOST=CANONICAL_HOST).get(login)
        assert response.status_code == 200, response.status_code
        assert "Strict-Transport-Security" not in response


def verify_url_gating():
    from django.test import Client, override_settings
    from django.urls import get_resolver, reverse

    assert not get_resolver().namespace_dict.keys() & {"djdt", "django_browser_reload"}
    assert "debug_toolbar.urls" not in sys.modules
    assert "django_browser_reload.urls" not in sys.modules
    client = Client(HTTP_HOST=CANONICAL_HOST)
    for path in ("/__debug__/", "/__reload__/"):
        response = client.get(path, secure=True)
        assert response.status_code == 404, (path, response.status_code)

    with override_settings(DEBUG=True):
        # Load a separate URLconf with DEBUG=True, leaving the production URLconf cached.
        dev_urls = runpy.run_path("portfolio_project/urls.py")
        patterns = tuple(dev_urls["urlpatterns"])
        assert reverse("djdt:render_panel", urlconf=patterns).startswith("/__debug__/")
        assert reverse("django_browser_reload:events", urlconf=patterns) == "/__reload__/events/"


def verify_proxied_requests():
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.core import mail
    from django.test import Client, override_settings

    with override_settings(
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies",
    ):
        client = Client(enforce_csrf_checks=True, HTTP_HOST=CANONICAL_HOST)
        login = "/admin/login/"
        response = client.get(login, HTTP_X_FORWARDED_PROTO="http")
        assert response.status_code == 301, response.status_code

        # Model the next request after the edge terminates TLS.
        response = client.get(login, HTTP_X_FORWARDED_PROTO="https")
        assert response.status_code == 200, response.status_code
        assert response["Strict-Transport-Security"] == "max-age=3600"
        csrf = response.cookies[settings.CSRF_COOKIE_NAME]
        assert csrf["secure"]
        contact_data = {
            "name": "Synthetic Sender",
            "email": "sender@example.invalid",
            "message": "Synthetic contact submission.",
            "g-recaptcha-response": "synthetic-token",
            "csrfmiddlewaretoken": csrf.value,
        }
        response = client.post(
            "/contact/", contact_data, HTTP_X_FORWARDED_PROTO="https",
            HTTP_ORIGIN="https://untrusted.example.invalid", HTTP_HX_REQUEST="true",
        )
        assert response.status_code == 403, response.status_code
        assert "X-Contact-Fragment" not in response

        with patch("home.views.requests.post") as verify_recaptcha:
            verify_recaptcha.return_value.status_code = 200
            verify_recaptcha.return_value.json.return_value = {"success": True}
            response = client.post(
                "/contact/", contact_data, HTTP_X_FORWARDED_PROTO="https",
                HTTP_ORIGIN=f"https://{CANONICAL_HOST}", HTTP_HX_REQUEST="true",
            )
            assert response.status_code == 200, response.status_code
            assert response["X-Contact-Fragment"] == "true"
            # A different allowed host also exercises the CSRF trusted origin list.
            response = client.post(
                "/contact/", contact_data, HTTP_X_FORWARDED_PROTO="https",
                HTTP_ORIGIN=f"https://{CANONICAL_HOST}", HTTP_HOST=RENDER_HOST,
                HTTP_HX_REQUEST="true",
            )
            assert response.status_code == 200, response.status_code
            assert response["X-Contact-Fragment"] == "true"
            assert len(mail.outbox) == 2, len(mail.outbox)

        # Exercise the admin form, session and CSRF middleware without a database.
        user = get_user_model()(pk=1, username="synthetic", is_staff=True)
        login_data = {
            "username": user.username,
            "password": "synthetic",
            "csrfmiddlewaretoken": csrf.value,
            "next": "/admin/",
        }
        with (
            patch("django.contrib.auth.forms.authenticate", return_value=user) as authenticate,
            patch.object(user, "save"),  # The login signal would persist last_login.
        ):
            response = client.post(
                login, login_data, HTTP_X_FORWARDED_PROTO="https",
                HTTP_ORIGIN=f"https://{CANONICAL_HOST}",
            )
            authenticate.assert_called_once()
            assert response.status_code == 302, response.status_code
            assert response["Location"] == "/admin/", response["Location"]
            assert response.cookies[settings.SESSION_COOKIE_NAME]["secure"]
            assert response.cookies[settings.CSRF_COOKIE_NAME]["secure"]


def verify_production_settings():
    # base.py reads this file explicitly. Keep local configuration out of the probe.
    if Path(".env").exists():
        raise SystemExit("Run the production settings check in a clean checkout without .env.")

    with TemporaryDirectory(prefix="portfolio-prod-check-") as config_dir:
        env = {
            "DJANGO_SETTINGS_MODULE": "portfolio_project.settings.prod",
            "SECRET_KEY": "synthetic-check-only:HF!pCb6+fw^3YgZ4GnrF@JjM$33Xy7jK84N*7F",
            "DATABASE_URL": "postgres://synthetic:synthetic@127.0.0.1:1/synthetic",
            "B2_APPLICATION_KEY_ID": "synthetic-key-id",
            "B2_APPLICATION_KEY": "synthetic-key",
            "B2_BUCKET_NAME": "synthetic-portfolio-check",
            "EMAIL_HOST": "127.0.0.1",
            "EMAIL_PORT": "1",
            "EMAIL_HOST_USER": "mailer@example.invalid",
            "EMAIL_HOST_PASSWORD": "synthetic-password",
            "RECAPTCHA_SITE_KEY": "synthetic-site-key",
            "RECAPTCHA_SECRET_KEY": "synthetic-secret-key",
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_CONFIG_FILE": str(Path(config_dir) / "aws-config"),
            "AWS_SHARED_CREDENTIALS_FILE": str(Path(config_dir) / "aws-credentials"),
            "BOTO_CONFIG": str(Path(config_dir) / "boto-config"),
        }
        # Windows must locate its system libraries when initializing TLS.
        if os.name == "nt" and "SYSTEMROOT" in os.environ:
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        no_network = AssertionError("The production settings check must not contact a service.")
        with (
            patch.dict(os.environ, env, clear=True),
            patch("socket.getaddrinfo", side_effect=no_network),
            patch("socket.socket.connect", side_effect=no_network),
            patch("socket.socket.connect_ex", side_effect=no_network),
            patch(
                "django.db.backends.base.base.BaseDatabaseWrapper.ensure_connection",
                side_effect=no_network,
            ),
        ):
            import django
            from django.conf import settings
            from django.core.management import call_command
            from django.test import override_settings

            from portfolio_project.settings import static_build

            django.setup()
            # Both warnings are expected for the initial single-host HSTS stage.
            # Keep the exception local to this probe and fail on any other warning.
            with override_settings(SILENCED_SYSTEM_CHECKS=HSTS_WARNINGS):
                call_command("check", "--deploy", "--fail-level", "WARNING")
            verify_security_defaults()
            verify_url_gating()
            verify_proxied_requests()
            print("Verified HTTPS redirects, headers, URL gating, and admin and contact CSRF paths.")

            build_backend = static_build.STORAGES["staticfiles"]["BACKEND"]
            prod_backend = settings.STORAGES["staticfiles"]["BACKEND"]
            if build_backend != prod_backend:
                raise SystemExit(
                    f"Static storage mismatch: build uses {build_backend}, production uses {prod_backend}."
                )
            if settings.STORAGES["default"]["BACKEND"] != "storages.backends.s3boto3.S3Boto3Storage":
                raise SystemExit("Production default storage must remain S3Boto3Storage.")
            print(f"Verified production settings and shared static storage backend: {prod_backend}.")


def verify_settings_matrix():
    if Path(".env").exists():
        raise SystemExit("Run the settings matrix check in a clean checkout without .env.")

    with TemporaryDirectory(prefix="portfolio-settings-matrix-") as work_dir:
        repo_root = str(Path.cwd())
        base_env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": repo_root,
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_CONFIG_FILE": str(Path(work_dir) / "aws-config"),
            "AWS_SHARED_CREDENTIALS_FILE": str(Path(work_dir) / "aws-credentials"),
            "BOTO_CONFIG": str(Path(work_dir) / "boto-config"),
        }
        if os.name == "nt" and "SYSTEMROOT" in os.environ:
            base_env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]

        prod_env = {
            **base_env,
            "DJANGO_SETTINGS_MODULE": "portfolio_project.settings.prod",
            "SECRET_KEY": "synthetic-check-only:HF!pCb6+fw^3YgZ4GnrF@JjM$33Xy7jK84N*7F",
            "DATABASE_URL": "postgres://synthetic:synthetic@127.0.0.1:1/synthetic",
            "B2_APPLICATION_KEY_ID": "synthetic-key-id",
            "B2_APPLICATION_KEY": "synthetic-key",
            "B2_BUCKET_NAME": "synthetic-portfolio-check",
            "TRUST_X_FORWARDED_PROTO": "True",
            "SECURE_SSL_REDIRECT": "False",
            "SECURE_HSTS_SECONDS": "7200",
            "SECURE_HSTS_INCLUDE_SUBDOMAINS": "True",
            "SECURE_HSTS_PRELOAD": "True",
            "CSRF_TRUSTED_ORIGINS": (
                "https://www.jessevahlfors.com,"
                "https://portfolio-project-jn1z.onrender.com"
            ),
        }
        prod_probe = """
from unittest.mock import patch
import django
from django.test import Client

no_network = AssertionError("The settings probe must not contact a service.")
with (
    patch("socket.getaddrinfo", side_effect=no_network),
    patch("socket.socket.connect", side_effect=no_network),
    patch("socket.socket.connect_ex", side_effect=no_network),
    patch("django.db.backends.base.base.BaseDatabaseWrapper.ensure_connection", side_effect=no_network),
):
    django.setup()
    from django.conf import settings
    assert settings.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")
    assert settings.SECURE_SSL_REDIRECT is False
    assert settings.SECURE_HSTS_SECONDS == 7200
    assert settings.SECURE_HSTS_INCLUDE_SUBDOMAINS is True
    assert settings.SECURE_HSTS_PRELOAD is True
    assert settings.CSRF_TRUSTED_ORIGINS == [
        "https://www.jessevahlfors.com",
        "https://portfolio-project-jn1z.onrender.com",
    ]
    response = Client(HTTP_HOST="www.jessevahlfors.com").get(
        "/admin/login/", HTTP_X_FORWARDED_PROTO="https"
    )
    assert response.status_code == 200
    assert response["Strict-Transport-Security"] == "max-age=7200; includeSubDomains; preload"
"""
        subprocess.run(
            [sys.executable, "-c", prod_probe],
            cwd=repo_root,
            env=prod_env,
            check=True,
        )

        dev_env = {
            **base_env,
            "DJANGO_SETTINGS_MODULE": "portfolio_project.settings.dev",
            "DEBUG": "True",
            "DATABASE_NAME": "synthetic_dev",
            "DATABASE_USER": "synthetic_dev",
            "DATABASE_PASSWORD": "synthetic-password",
            "DATABASE_HOST": "127.0.0.1",
            "DATABASE_PORT": "1",
        }
        dev_probe = """
from unittest.mock import patch
import django
from django.core.management import call_command
from django.urls import get_resolver, reverse

no_network = AssertionError("The dev settings probe must not contact a service.")
with (
    patch("socket.getaddrinfo", side_effect=no_network),
    patch("socket.socket.connect", side_effect=no_network),
    patch("socket.socket.connect_ex", side_effect=no_network),
    patch("django.db.backends.base.base.BaseDatabaseWrapper.ensure_connection", side_effect=no_network),
):
    django.setup()
    from django.conf import settings
    assert settings.DEBUG is True
    assert "debug_toolbar" in settings.INSTALLED_APPS
    assert "django_browser_reload" in settings.INSTALLED_APPS
    call_command("check", "--fail-level", "WARNING")
    assert {"djdt", "django_browser_reload"} <= set(get_resolver().namespace_dict)
    assert reverse("djdt:render_panel").startswith("/__debug__/")
    assert reverse("django_browser_reload:events") == "/__reload__/events/"
"""
        subprocess.run(
            [sys.executable, "-c", dev_probe],
            cwd=work_dir,
            env=dev_env,
            check=True,
        )
    print("Verified production env overrides and DEBUG=True development settings.")


if __name__ == "__main__":
    verify_outputs()
    verify_production_settings()
    verify_settings_matrix()
