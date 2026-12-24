"""Exercise settings in fresh processes before pytest-django can mask them."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_LIKE_ENV = {
    "DJANGO_SETTINGS_MODULE": "portfolio_project.settings.prod",
    "DATABASE_URL": "postgresql://prod_user:fake@db.example.invalid/prod",
    "DATABASE_HOST": "db.example.invalid",
    "DATABASE_PORT": "5432",
    "DATABASE_NAME": "prod",
    "DATABASE_USER": "prod_user",
    "DATABASE_PASSWORD": "fake-prod-password",
    "TEST_DATABASE_NAME": "prod",
    "TEST_DATABASE_USER": "prod_user",
    "TEST_DATABASE_PASSWORD": "fake-prod-password",
    "DEFAULT_FILE_STORAGE": "storages.backends.s3boto3.S3Boto3Storage",
    "B2_APPLICATION_KEY_ID": "fake-access-key",
    "B2_APPLICATION_KEY": "fake-secret-key",
    "B2_BUCKET_NAME": "fake-production-bucket",
    "AWS_ENDPOINT_URL": "https://s3.example.invalid",
    "MEDIA_ROOT": "live-media",
    "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
    "EMAIL_HOST": "smtp.example.invalid",
    "EMAIL_HOST_USER": "owner@example.invalid",
    "EMAIL_HOST_PASSWORD": "fake-smtp-password",
    "CONTACT_TO_EMAIL": "owner@example.invalid",
    "DEFAULT_FROM_EMAIL": "owner@example.invalid",
    "RECAPTCHA_SITE_KEY": "fake-prod-site-key",
    "RECAPTCHA_SECRET_KEY": "fake-prod-secret-key",
    "SECRET_KEY": "fake-prod-django-key",
}


def run_child(*args, **overrides):
    excluded = {"DJANGO_SETTINGS_MODULE", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"}
    env = {
        name: value
        for name, value in os.environ.items()
        if name.upper() not in excluded
        and not name.upper().startswith(("PG", "TEST_DATABASE_"))
    }
    env.update(PRODUCTION_LIKE_ENV)
    env.update(overrides)
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_test_settings_keep_database_media_mail_and_recaptcha_local():
    result = run_child(
        "-c",
        textwrap.dedent(
            r"""
            import os
            from pathlib import Path
            import sys
            from unittest.mock import patch

            import django
            from django.core import mail
            from django.core.files.base import ContentFile
            from django.core.files.storage import FileSystemStorage, default_storage
            from django.db import connection
            from django.test import RequestFactory

            os.environ["DJANGO_SETTINGS_MODULE"] = "portfolio_project.settings.test"
            forbidden = AssertionError("Unexpected external access")
            with (
                patch("environ.Env.read_env", side_effect=forbidden),
                patch("socket.getaddrinfo", side_effect=forbidden),
                patch("socket.socket.connect", side_effect=forbidden),
                patch("psycopg2.connect", side_effect=forbidden),
            ):
                django.setup()
                from django.conf import settings
                from home.views import ContactView

                db = connection.get_connection_params()
                assert db["host"] == db["hostaddr"] == "127.0.0.1"
                assert db["port"] == "55432"
                assert db["dbname"] == db["user"] == "portfolio_test"
                assert db["password"] == "portfolio-test-only"
                assert connection.settings_dict["TEST"]["NAME"] == "test_portfolio_test"

                assert isinstance(default_storage, FileSystemStorage)
                name = default_storage.save("probe.txt", ContentFile(b"isolated media"))
                stored_path = Path(default_storage.path(name))
                assert stored_path.parent == Path(settings.MEDIA_ROOT)
                assert settings.MEDIA_ROOT != os.environ["MEDIA_ROOT"]
                assert stored_path.read_bytes() == b"isolated media"

                assert settings.CONTACT_TO_EMAIL == "contact@example.invalid"
                assert settings.DEFAULT_FROM_EMAIL == "portfolio@example.invalid"
                mail.send_mail("Probe", "Isolated email", None, [settings.CONTACT_TO_EMAIL])
                assert len(mail.outbox) == 1
                assert mail.outbox[0].to == ["contact@example.invalid"]
                assert mail.outbox[0].from_email == "portfolio@example.invalid"

                assert settings.SECRET_KEY != os.environ["SECRET_KEY"]
                assert settings.RECAPTCHA_PUBLIC_KEY == settings.RECAPTCHA_PRIVATE_KEY == ""
                with patch("home.views.requests.post", side_effect=forbidden):
                    response = ContactView.as_view()(RequestFactory().post(
                        "/contact/", {"g-recaptcha-response": "ignored-token"},
                        HTTP_HX_REQUEST="true",
                    ))
                assert response.status_code == 502
                assert response["X-Contact-Fragment"] == "true"
                assert "portfolio_project.settings.prod" not in sys.modules
                assert "portfolio_project.settings.base" not in sys.modules
                print(settings.MEDIA_ROOT)
            """
        ),
    )
    assert result.returncode == 0, result.stderr
    assert not Path(result.stdout.strip()).exists(), "Test media must be removed at exit"


@pytest.mark.parametrize(
    ("variable", "value", "message"),
    [
        ("TEST_DATABASE_HOST", "", "TEST_DATABASE_HOST must be"),
        ("TEST_DATABASE_HOST", "db.example.invalid", "TEST_DATABASE_HOST must be"),
        ("TEST_DATABASE_HOST", "127.0.0.1,db.example.invalid", "TEST_DATABASE_HOST must be"),
        ("TEST_DATABASE_HOST", "/var/run/postgresql", "TEST_DATABASE_HOST must be"),
        ("TEST_DATABASE_PORT", "", "TEST_DATABASE_PORT must be"),
        ("TEST_DATABASE_PORT", "65536", "TEST_DATABASE_PORT must be"),
        ("TEST_DATABASE_PORT", "5432,5433", "TEST_DATABASE_PORT must be"),
        ("PGHOSTADDR", "192.0.2.1", "Unset inherited PG* variables"),
        ("PGSERVICE", "fake-production-service", "Unset inherited PG* variables"),
        ("PGSERVICEFILE", "fake-production-service.conf", "Unset inherited PG* variables"),
    ],
)
def test_unsafe_database_settings_abort_before_django_setup(variable, value, message):
    result = run_child(
        "-c",
        "from portfolio_project.settings import test",
        **{variable: value},
    )
    assert result.returncode != 0
    assert f"ImproperlyConfigured: {message}" in result.stderr
    if value:
        assert value not in result.stderr


def test_pytest_ignores_inherited_production_settings_module():
    result = run_child("-m", "pytest", "--collect-only", "home/tests.py")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "settings: portfolio_project.settings.test" in result.stdout
    assert "test_profile_upload_is_saved_and_readable" in result.stdout


@pytest.mark.parametrize("from_environment", [False, True])
def test_pytest_rejects_production_settings_override(from_environment):
    override = "--ds=portfolio_project.settings.prod"
    if from_environment:
        result = run_child("-m", "pytest", "--collect-only", PYTEST_ADDOPTS=override)
    else:
        result = run_child("-m", "pytest", "--collect-only", override)
    assert result.returncode == 4, result.stdout + result.stderr
    assert "Portfolio pytest requires portfolio_project.settings.test." in result.stderr


def test_manage_test_selects_isolated_settings_with_inherited_production_module():
    result = run_child("manage.py", "test", "--noinput", TEST_DATABASE_HOST="db.example.invalid")
    assert result.returncode != 0
    assert "ImproperlyConfigured: TEST_DATABASE_HOST must be" in result.stderr


def test_manage_test_rejects_production_settings_override():
    result = run_child("manage.py", "test", "--settings", "portfolio_project.settings.prod")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Portfolio tests require portfolio_project.settings.test." in result.stderr


@pytest.mark.parametrize("use_overrides", [False, True])
def test_production_settings_parse_env_overrides_in_isolation(tmp_path, use_overrides):
    cleared_vars = {
        "TRUST_X_FORWARDED_PROTO",
        "SECURE_SSL_REDIRECT",
        "SECURE_HSTS_SECONDS",
        "SECURE_HSTS_INCLUDE_SUBDOMAINS",
        "SECURE_HSTS_PRELOAD",
        "CSRF_TRUSTED_ORIGINS",
    }
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in {"DJANGO_SETTINGS_MODULE", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"}
        and key not in cleared_vars
        and not key.upper().startswith(("PG", "TEST_DATABASE_"))
    }
    env.update(PRODUCTION_LIKE_ENV)
    env.update(
        {
            "DJANGO_SETTINGS_MODULE": "portfolio_project.settings.prod",
            "SECRET_KEY": "synthetic-prod-override-check:HF!pCb6+fw^3YgZ4GnrF@JjM$33",
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_CONFIG_FILE": str(tmp_path / "aws-config"),
            "AWS_SHARED_CREDENTIALS_FILE": str(tmp_path / "aws-credentials"),
            "BOTO_CONFIG": str(tmp_path / "boto-config"),
        }
    )
    if use_overrides:
        env.update(
            {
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
        )

    script = textwrap.dedent(
        f"""
        from unittest.mock import patch

        import django
        from django.test import Client

        forbidden = AssertionError("Unexpected external access")
        with (
            patch("environ.Env.read_env", return_value=None),
            patch("socket.getaddrinfo", side_effect=forbidden),
            patch("socket.socket.connect", side_effect=forbidden),
            patch("socket.socket.connect_ex", side_effect=forbidden),
            patch("psycopg2.connect", side_effect=forbidden),
            patch(
                "django.db.backends.base.base.BaseDatabaseWrapper.ensure_connection",
                side_effect=forbidden,
            ),
        ):
            django.setup()
            from django.conf import settings
            from django.core.files.storage import storages

            assert settings.DEBUG is False
            assert settings.STORAGES["default"]["BACKEND"] == "storages.backends.s3boto3.S3Boto3Storage"
            assert (
                settings.STORAGES["staticfiles"]["BACKEND"]
                == "whitenoise.storage.CompressedManifestStaticFilesStorage"
            )
            workflow_storage = storages["workflow_images"]
            assert workflow_storage.location == storages["default"].location
            assert workflow_storage.bucket_name == storages["default"].bucket_name
            assert workflow_storage.file_overwrite is False
            assert workflow_storage.client_config.connect_timeout == 3
            assert workflow_storage.client_config.read_timeout == 10
            assert workflow_storage.client_config.retries["total_max_attempts"] == 1
            assert workflow_storage.transfer_config.multipart_threshold > 5 * 1024 * 1024
            use_overrides = {use_overrides!r}
            if use_overrides:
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
                    "/robots.txt", HTTP_X_FORWARDED_PROTO="https"
                )
                assert response.status_code == 200
                assert (
                    response["Strict-Transport-Security"]
                    == "max-age=7200; includeSubDomains; preload"
                )
            else:
                assert settings.SECURE_PROXY_SSL_HEADER is None
                assert settings.SECURE_SSL_REDIRECT is True
                assert settings.SECURE_HSTS_SECONDS == 3600
                assert settings.SECURE_HSTS_INCLUDE_SUBDOMAINS is False
                assert settings.SECURE_HSTS_PRELOAD is False
                assert settings.CSRF_TRUSTED_ORIGINS == ["https://www.jessevahlfors.com"]
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_development_settings_with_debug_true_run_checks_and_mount_dev_urls(tmp_path):
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in {"DJANGO_SETTINGS_MODULE", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"}
        and not key.upper().startswith(("PG", "TEST_DATABASE_"))
    }
    env.update(PRODUCTION_LIKE_ENV)
    env.update(
        {
            "DJANGO_SETTINGS_MODULE": "portfolio_project.settings.dev",
            "DEBUG": "True",
            "PYTHONPATH": str(ROOT),
        }
    )

    script = textwrap.dedent(
        """
        from unittest.mock import patch

        import django
        from django.core.management import call_command
        from django.urls import get_resolver, reverse

        forbidden = AssertionError("Unexpected external access")
        with (
            patch("environ.Env.read_env", return_value=None),
            patch("socket.getaddrinfo", side_effect=forbidden),
            patch("socket.socket.connect", side_effect=forbidden),
            patch("socket.socket.connect_ex", side_effect=forbidden),
            patch("psycopg2.connect", side_effect=forbidden),
            patch(
                "django.db.backends.base.base.BaseDatabaseWrapper.ensure_connection",
                side_effect=forbidden,
            ),
        ):
            django.setup()
            from django.conf import settings

            assert settings.DEBUG is True
            assert "debug_toolbar" in settings.INSTALLED_APPS
            assert "django_browser_reload" in settings.INSTALLED_APPS
            assert "debug_toolbar.middleware.DebugToolbarMiddleware" in settings.MIDDLEWARE
            assert "django_browser_reload.middleware.BrowserReloadMiddleware" in settings.MIDDLEWARE
            call_command("check", "--fail-level", "WARNING")
            namespaces = set(get_resolver().namespace_dict)
            assert {"djdt", "django_browser_reload"} <= namespaces
            assert reverse("djdt:render_panel").startswith("/__debug__/")
            assert reverse("django_browser_reload:events") == "/__reload__/events/"
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_production_workflow_storage_alias_stages_and_compensates_offline():
    result = run_child(
        "-c",
        textwrap.dedent(r"""
            from io import BytesIO
            from uuid import UUID
            from unittest.mock import patch

            import django
            from botocore.stub import ANY, Stubber
            from django.core.files.uploadedfile import SimpleUploadedFile
            from PIL import Image

            forbidden = AssertionError("Unexpected external access")
            with (
                patch("environ.Env.read_env", return_value=None),
                patch("socket.getaddrinfo", side_effect=forbidden),
                patch("socket.socket.connect", side_effect=forbidden),
                patch("socket.socket.connect_ex", side_effect=forbidden),
                patch("psycopg2.connect", side_effect=forbidden),
                patch("django.db.backends.base.base.BaseDatabaseWrapper.ensure_connection", side_effect=forbidden),
            ):
                django.setup()
                from django.core.files.storage import storages
                from home.workflow_images import stage_workflow_image

                storage = storages["workflow_images"]
                identifier = UUID(int=1)
                key = f"workflow_images/uploads/{identifier.hex}.png"
                params = {"Bucket": storage.bucket_name, "Key": f"media/{key}"}
                with BytesIO() as data, Image.new("RGB", (20, 10), "green") as image:
                    image.save(data, format="PNG")
                    upload = SimpleUploadedFile("diagram.png", data.getvalue(), "image/png")
                with Stubber(storage.connection.meta.client) as stub:
                    stub.add_client_error("head_object", service_error_code="404", http_status_code=404, expected_params=params)
                    stub.add_response("put_object", {}, {**params, "Body": ANY, "ContentType": "image/png"})
                    stub.add_response("delete_object", {}, params)
                    with patch("home.workflow_images.uuid4", return_value=identifier):
                        staged = stage_workflow_image(upload, storage=None)
                    assert staged.key == key
                    assert staged.discard_after_failure()
                    stub.assert_no_pending_responses()
            """),
        AWS_EC2_METADATA_DISABLED="true",
    )
    assert result.returncode == 0, result.stdout + result.stderr
