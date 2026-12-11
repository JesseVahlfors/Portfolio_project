"""Verify collected assets and run a network-isolated production settings check."""

import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

CSS = Path("theme/static/css/dist/styles.css")
OUTPUTS = (CSS.parent, Path("staticfiles"))
MANIFEST = Path("staticfiles/staticfiles.json")
CSS_KEY = "css/dist/styles.css"
HASHED_CSS = re.compile(r"css/dist/styles\.[0-9a-f]{12}\.css")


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


def verify_production_settings():
    # base.py reads this file explicitly. Keep local configuration out of the probe.
    if Path(".env").exists():
        raise SystemExit("Run the production settings check in a clean checkout without .env.")

    with TemporaryDirectory(prefix="portfolio-prod-check-") as config_dir:
        env = {
            "DJANGO_SETTINGS_MODULE": "portfolio_project.settings.prod",
            "SECRET_KEY": "django-insecure-synthetic-production-check",
            "ALLOWED_HOSTS": "example.invalid",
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

            from portfolio_project.settings import static_build

            django.setup()
            call_command("check")

            build_backend = static_build.STORAGES["staticfiles"]["BACKEND"]
            prod_backend = settings.STORAGES["staticfiles"]["BACKEND"]
            if build_backend != prod_backend:
                raise SystemExit(
                    f"Static storage mismatch: build uses {build_backend}, production uses {prod_backend}."
                )
            print(f"Verified production settings and shared static storage backend: {prod_backend}.")


if __name__ == "__main__":
    verify_outputs()
    verify_production_settings()
