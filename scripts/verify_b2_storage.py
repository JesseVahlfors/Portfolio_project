"""Opt-in, fail-closed Backblaze B2 storage verification against an isolated test bucket.

This script is excluded from default pytest and GitHub Actions CI. It requires
explicit opt-in (`--confirm-isolated-b2-test`), dedicated isolated test-bucket
environment variables, B2 credential-level isolation checks (via both B2 native
key metadata and S3 cross-bucket probes), and a disposable local PostgreSQL
test database (`portfolio_project.settings.test`).
The Profile verifier runs by default. Also pass `--verify-workflow` after
obtaining separate authorization for the Workflow release checks.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Mapping
from uuid import uuid4

import boto3
from b2sdk.v2 import B2Api, InMemoryAccountInfo
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image

REQUIRED_TEST_ENV_VARS = (
    "B2_ISOLATED_TEST_BUCKET_NAME",
    "B2_ISOLATED_TEST_KEY_ID",
    "B2_ISOLATED_TEST_KEY",
    "B2_ISOLATED_TEST_REGION",
    "B2_ISOLATED_TEST_PREFIX",
)
FORBIDDEN_ADMIN_CAPABILITIES = frozenset(
    {"deleteBuckets", "writeKeys", "deleteKeys", "listKeys"}
)
REQUIRED_DATA_CAPABILITIES = frozenset({"readFiles", "writeFiles", "deleteFiles"})
S3_DENIAL_CODES = frozenset({"403", "AccessDenied", "Forbidden"})
S3_REGION_ERROR_CODES = frozenset(
    {"PermanentRedirect", "TemporaryRedirect", "AuthorizationHeaderMalformed", "IncorrectEndpoint"}
)


class B2VerificationError(RuntimeError):
    """Base error for fail-closed isolated B2 storage verification."""


class B2VerificationConfigError(B2VerificationError):
    """Raised when required isolated B2 test configuration is missing or unsafe."""


class B2IsolationError(B2VerificationError):
    """Raised when the supplied B2 credentials fail credential-level isolation checks."""


@dataclass(frozen=True)
class IsolatedB2Config:
    bucket_name: str
    key_id: str
    key: str
    region_name: str
    prefix: str
    forbidden_buckets: frozenset[str]

    @property
    def endpoint_url(self) -> str:
        return f"https://s3.{self.region_name}.backblazeb2.com"


def _normalize_prefix(raw_prefix: str) -> str:
    prefix = raw_prefix.strip()
    if not prefix:
        raise B2VerificationConfigError("B2_ISOLATED_TEST_PREFIX must not be empty.")
    if prefix.startswith("/") or "\\" in prefix or ".." in prefix.split("/"):
        raise B2VerificationConfigError(
            "B2_ISOLATED_TEST_PREFIX must be a relative key prefix without '..'."
        )
    if any(ch.isspace() for ch in prefix):
        raise B2VerificationConfigError(
            "B2_ISOLATED_TEST_PREFIX must not contain whitespace."
        )
    normalized = prefix.rstrip("/") + "/"
    if not normalized.startswith("media/") or normalized == "media/":
        raise B2VerificationConfigError(
            "B2_ISOLATED_TEST_PREFIX must sit under an isolated subpath of media/, "
            "for example 'media/b2-verify-test/'."
        )
    return normalized


def _collect_forbidden_buckets(environ: Mapping[str, str]) -> frozenset[str]:
    buckets: set[str] = set()
    prod_bucket = environ.get("B2_BUCKET_NAME", "").strip()
    if prod_bucket:
        buckets.add(prod_bucket.casefold())
    extra_forbidden = environ.get("B2_FORBIDDEN_BUCKETS", "")
    for item in extra_forbidden.split(","):
        cleaned = item.strip()
        if cleaned:
            buckets.add(cleaned.casefold())
    return frozenset(buckets)


def load_isolated_config(
    environ: Mapping[str, str] | None = None,
    *,
    allow_in_pytest: bool = False,
) -> IsolatedB2Config:
    env = os.environ if environ is None else environ

    if not allow_in_pytest and env.get("PYTEST_CURRENT_TEST"):
        raise B2VerificationConfigError(
            "Live B2 verification cannot run inside pytest."
        )
    if env.get("CI") or env.get("GITHUB_ACTIONS"):
        raise B2VerificationConfigError(
            "Live B2 verification is forbidden in CI environments."
        )

    missing = [name for name in REQUIRED_TEST_ENV_VARS if not env.get(name, "").strip()]
    if missing:
        raise B2VerificationConfigError(
            "Missing required isolated B2 test environment variable(s): "
            + ", ".join(missing)
        )

    bucket_name = env["B2_ISOLATED_TEST_BUCKET_NAME"].strip()
    key_id = env["B2_ISOLATED_TEST_KEY_ID"].strip()
    key = env["B2_ISOLATED_TEST_KEY"].strip()
    region_name = env["B2_ISOLATED_TEST_REGION"].strip()
    prefix = _normalize_prefix(env["B2_ISOLATED_TEST_PREFIX"])

    forbidden_buckets = _collect_forbidden_buckets(env)
    if not forbidden_buckets:
        raise B2VerificationConfigError(
            "At least one forbidden production bucket name must be supplied via "
            "B2_FORBIDDEN_BUCKETS or B2_BUCKET_NAME."
        )
    if bucket_name.casefold() in forbidden_buckets:
        raise B2VerificationConfigError(
            f"Target bucket '{bucket_name}' is forbidden for isolated test verification."
        )

    prod_key_id = env.get("B2_APPLICATION_KEY_ID", "").strip()
    prod_key = env.get("B2_APPLICATION_KEY", "").strip()
    if (prod_key_id and key_id == prod_key_id) or (prod_key and key == prod_key):
        raise B2VerificationConfigError(
            "Isolated test credentials must not match production B2_APPLICATION_KEY* variables."
        )

    return IsolatedB2Config(
        bucket_name=bucket_name,
        key_id=key_id,
        key=key,
        region_name=region_name,
        prefix=prefix,
        forbidden_buckets=forbidden_buckets,
    )


def verify_credential_isolation(
    config: IsolatedB2Config,
    *,
    b2_api_factory=None,
    s3_client_factory=None,
) -> dict[str, object]:
    """Verify at the B2 key/IAM level that credentials are restricted strictly to the test bucket."""
    if b2_api_factory is None:
        b2_api_factory = lambda: B2Api(InMemoryAccountInfo())  # noqa: E731
    if s3_client_factory is None:
        s3_client_factory = lambda cfg: boto3.client(  # noqa: E731
            "s3",
            endpoint_url=cfg.endpoint_url,
            region_name=cfg.region_name,
            aws_access_key_id=cfg.key_id,
            aws_secret_access_key=cfg.key,
        )

    api = b2_api_factory()
    try:
        api.authorize_account("production", config.key_id, config.key)
        allowed = api.account_info.get_allowed()
    except Exception as exc:
        raise B2IsolationError(
            "Failed to authorize isolated B2 test credentials."
        ) from exc

    allowed_bucket = allowed.get("bucketName") if isinstance(allowed, dict) else None
    if not allowed_bucket:
        raise B2IsolationError(
            "B2 credential is not bucket-scoped (account-wide keys are rejected)."
        )
    if allowed_bucket.casefold() in config.forbidden_buckets:
        raise B2IsolationError(
            f"B2 credential is scoped to forbidden bucket '{allowed_bucket}'."
        )
    if allowed_bucket != config.bucket_name:
        raise B2IsolationError(
            f"B2 credential is scoped to '{allowed_bucket}', expected '{config.bucket_name}'."
        )

    capabilities = frozenset((allowed or {}).get("capabilities") or ())
    admin_caps = sorted(capabilities & FORBIDDEN_ADMIN_CAPABILITIES)
    if admin_caps:
        raise B2IsolationError(
            "B2 test credential has forbidden administrative capabilities: "
            + ", ".join(admin_caps)
        )
    missing_caps = sorted(REQUIRED_DATA_CAPABILITIES - capabilities)
    if missing_caps:
        raise B2IsolationError(
            "B2 test credential lacks required file capabilities: "
            + ", ".join(missing_caps)
        )

    name_prefix = (allowed or {}).get("namePrefix")
    if name_prefix and not config.prefix.startswith(name_prefix):
        raise B2IsolationError(
            f"B2 key namePrefix '{name_prefix}' does not permit configured prefix '{config.prefix}'."
        )

    s3 = s3_client_factory(config)
    for forbidden_bucket in sorted(config.forbidden_buckets):
        for op_name, probe in (
            ("head_bucket", lambda b=forbidden_bucket: s3.head_bucket(Bucket=b)),
            (
                "list_objects_v2",
                lambda b=forbidden_bucket: s3.list_objects_v2(Bucket=b, MaxKeys=1),
            ),
        ):
            try:
                probe()
            except ClientError as exc:
                metadata = exc.response.get("ResponseMetadata", {})
                status = metadata.get("HTTPStatusCode")
                code = str(exc.response.get("Error", {}).get("Code", ""))
                region = metadata.get("HTTPHeaders", {}).get("x-amz-bucket-region")
                context = f"S3 {op_name} on forbidden bucket '{forbidden_bucket}'"
                if (
                    status in {301, 307}
                    or code in S3_REGION_ERROR_CODES
                    or (region and region != config.region_name)
                ):
                    raise B2IsolationError(
                        f"{context} returned a redirect, region mismatch, or malformed "
                        "authorization. Use an existing forbidden control bucket in the "
                        "isolated test bucket's region and verify the endpoint and signing region."
                    ) from exc
                if status == 403 and code in S3_DENIAL_CODES:
                    continue
                raise B2IsolationError(
                    f"{context} did not confirm access denial (HTTP {status}, code {code!r})."
                ) from exc
            except BotoCoreError as exc:
                raise B2IsolationError(
                    f"S3 {op_name} on forbidden bucket '{forbidden_bucket}' could not be completed."
                ) from exc
            raise B2IsolationError(
                f"S3 {op_name} succeeded on forbidden bucket '{forbidden_bucket}'; "
                "credential is not isolated."
            )

    return {
        "bucket_name": allowed_bucket,
        "capabilities": sorted(capabilities),
        "name_prefix": name_prefix,
    }


def _make_png_bytes(color: str, size: tuple[int, int] = (600, 300)) -> bytes:
    buffer = BytesIO()
    with Image.new("RGB", size, color) as img:
        img.save(buffer, "PNG")
    return buffer.getvalue()


def _object_exists_in_b2(s3_client, bucket_name: str, full_key: str) -> bool:
    try:
        s3_client.head_object(Bucket=bucket_name, Key=full_key)
        return True
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status == 404 and code in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise


def _expect_workflow_image_missing(key, storage):
    from home.workflow_restore_media import WorkflowImageMissing, verify_workflow_images

    try:
        verify_workflow_images([key], storage=storage)
    except WorkflowImageMissing:
        return
    raise B2VerificationError(f"Workflow probe found an object expected to be absent: {key}")


def _verify_workflow_storage(storage, created_keys):
    from django.contrib.auth import get_user_model
    from django.core.files.uploadedfile import SimpleUploadedFile

    from home.models import WORKFLOW_IMAGE_PREFIX, WorkflowBlock
    from home.workflow_mutations import add_block, change_block, restore_revision

    owner = get_user_model().objects.create_superuser(
        username=f"b2-workflow-{uuid4().hex}", email="b2-verify@example.invalid"
    )
    _expect_workflow_image_missing(f"{WORKFLOW_IMAGE_PREFIX}{uuid4().hex}.png", storage)

    def upload(color):
        return SimpleUploadedFile("verify.png", _make_png_bytes(color), "image/png")

    def checked_key(block_id, color):
        key = WorkflowBlock.objects.get(pk=block_id).image_key
        if not key.startswith(WORKFLOW_IMAGE_PREFIX):
            raise B2VerificationError("Workflow upload escaped the managed prefix.")
        created_keys.append(key)
        with storage.open(key, "rb") as file, Image.open(file) as image:
            if image.size != (600, 300) or image.format != "PNG" or image.getpixel((0, 0)) != color:
                raise B2VerificationError("Workflow image readback did not preserve the full-resolution image.")
        return key

    first = add_block(
        owner, expected_revision=0, block_type="image", storage=storage,
        fields={"image_layout": "standard", "image_alt": "Isolated diagram"},
        upload=upload("blue"),
    )
    original = checked_key(first.block_id, (0, 0, 255))
    second = change_block(
        owner, expected_revision=first.revision, block_id=first.block_id,
        fields={"image_alt": "Replacement diagram"}, upload=upload("green"), storage=storage,
    )
    replacement = checked_key(first.block_id, (0, 128, 0))
    if original == replacement:
        raise B2VerificationError("Workflow replacement did not create an immutable new key.")

    restored = restore_revision(
        owner, expected_revision=second.revision, target_revision=first.revision, storage=storage
    )
    if WorkflowBlock.objects.get(pk=first.block_id).image_key != original:
        raise B2VerificationError("Workflow restore did not recover the retained original key.")
    restore_revision(
        owner, expected_revision=restored.revision, target_revision=second.revision, storage=storage
    )
    if WorkflowBlock.objects.get(pk=first.block_id).image_key != replacement:
        raise B2VerificationError("Workflow restore undo did not recover the replacement key.")


def _setup_django():
    repo_root = str(Path(__file__).resolve().parents[1])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    os.environ["DJANGO_SETTINGS_MODULE"] = "portfolio_project.settings.test"
    os.environ.setdefault("AWS_REQUEST_CHECKSUM_CALCULATION", "WHEN_REQUIRED")
    os.environ.setdefault("AWS_RESPONSE_CHECKSUM_VALIDATION", "WHEN_REQUIRED")

    import django

    django.setup()


def _isolated_s3_storage(config, run_prefix, **options):
    return {
        "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
        "OPTIONS": {
            "access_key": config.key_id,
            "secret_key": config.key,
            "bucket_name": config.bucket_name,
            "region_name": config.region_name,
            "endpoint_url": config.endpoint_url,
            "addressing_style": "virtual",
            "querystring_auth": False,
            "location": run_prefix,
            **options,
        },
    }


def verify_django_storage_lifecycle(config: IsolatedB2Config) -> dict[str, object]:
    """Run the isolated Profile upload, replacement, readback and cleanup checks."""
    _setup_django()

    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.test import override_settings
    from django.test.utils import setup_databases, teardown_databases

    from home.models import Profile

    s3_probe = boto3.client(
        "s3",
        endpoint_url=config.endpoint_url,
        region_name=config.region_name,
        aws_access_key_id=config.key_id,
        aws_secret_access_key=config.key,
    )

    run_prefix = f"{config.prefix}{uuid4().hex}/"
    storages_override = {
        "default": _isolated_s3_storage(config, run_prefix),
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    old_config = setup_databases(verbosity=0, interactive=False)
    created_keys: list[str] = []
    profile = None
    try:
        with override_settings(STORAGES=storages_override):
            storage = Profile._meta.get_field("profile_image").storage
            upload1 = SimpleUploadedFile(
                "verify-1.png", _make_png_bytes("blue"), content_type="image/png"
            )
            profile = Profile.objects.create(
                name="B2 Verification",
                email="b2-verify@example.invalid",
                bio="Initial isolated B2 check",
                profile_image=upload1,
            )
            key1 = profile.profile_image.name
            created_keys.append(key1)
            if not key1.startswith("profile_images/uploads/"):
                raise B2VerificationError(f"Unexpected initial storage key: {key1}")
            full_key1 = f"{run_prefix}{key1}"
            if not full_key1.startswith("media/"):
                raise B2VerificationError(f"Uploaded key is not under media/: {full_key1}")
            if not _object_exists_in_b2(s3_probe, config.bucket_name, full_key1):
                raise B2VerificationError(f"Uploaded key missing after create: {full_key1}")
            with storage.open(key1, "rb") as fh, Image.open(fh) as img:
                if img.size != (240, 120) or img.format != "PNG":
                    raise B2VerificationError(
                        f"Unexpected readback thumbnail properties: {img.size} {img.format}"
                    )

            # Copy-only save must keep key1 intact.
            profile.bio = "Copy-only update"
            profile.save()
            profile.refresh_from_db()
            if profile.profile_image.name != key1 or not _object_exists_in_b2(
                s3_probe, config.bucket_name, full_key1
            ):
                raise B2VerificationError("Copy-only save altered or removed existing image.")

            # Safe replacement must write key2, read back valid thumbnail, and delete key1 on commit.
            upload2 = SimpleUploadedFile(
                "verify-2.png", _make_png_bytes("green"), content_type="image/png"
            )
            profile.profile_image = upload2
            profile.save()
            key2 = profile.profile_image.name
            created_keys.append(key2)
            if key2 == key1 or not key2.startswith("profile_images/uploads/"):
                raise B2VerificationError(f"Unexpected replacement key: {key2}")
            full_key2 = f"{run_prefix}{key2}"
            if not _object_exists_in_b2(s3_probe, config.bucket_name, full_key2):
                raise B2VerificationError(f"Replacement key missing: {full_key2}")
            with storage.open(key2, "rb") as fh, Image.open(fh) as img:
                if img.size != (240, 120) or img.format != "PNG" or img.getpixel((0, 0)) != (0, 128, 0):
                    raise B2VerificationError(
                        f"Replacement readback mismatch: {img.size} {img.format}"
                    )
            if _object_exists_in_b2(s3_probe, config.bucket_name, full_key1):
                raise B2VerificationError(
                    f"Superseded key was not deleted after commit: {full_key1}"
                )

            # Clear image and confirm key2 is cleaned up post-commit.
            profile.profile_image = None
            profile.save(update_fields=["profile_image"])
            if _object_exists_in_b2(s3_probe, config.bucket_name, full_key2):
                raise B2VerificationError(
                    f"Cleared key was not deleted after commit: {full_key2}"
                )

            return {
                "run_prefix": run_prefix,
                "initial_full_key": full_key1,
                "replacement_full_key": full_key2,
                "cleaned_keys": [full_key1, full_key2],
            }
    finally:
        try:
            with override_settings(STORAGES=storages_override):
                storage = Profile._meta.get_field("profile_image").storage
                for key in created_keys:
                    if key:
                        try:
                            storage.delete(key)
                        except Exception:
                            pass
                if profile is not None and profile.pk is not None:
                    profile.delete()
        finally:
            teardown_databases(old_config, verbosity=0)


def verify_django_workflow_lifecycle(config: IsolatedB2Config) -> str:
    """Run the Workflow checks and verify cleanup before reporting success."""
    _setup_django()

    from django.conf import settings
    from django.core.files.storage import storages
    from django.test import override_settings
    from django.test.utils import setup_databases, teardown_databases

    run_prefix = f"{config.prefix}{uuid4().hex}/"
    workflow_storage = _isolated_s3_storage(
        config,
        run_prefix,
        file_overwrite=False,
        client_config=Config(
            connect_timeout=3,
            read_timeout=10,
            retries={"mode": "standard", "total_max_attempts": 1},
            s3={"addressing_style": "virtual"},
            request_checksum_calculation="WHEN_REQUIRED",
            response_checksum_validation="WHEN_REQUIRED",
        ),
    )
    tracked_keys: list[str] = []
    storage_settings = {**settings.STORAGES, "workflow_images": workflow_storage}
    old_config = setup_databases(verbosity=0, interactive=False)
    try:
        with override_settings(STORAGES=storage_settings):
            storage = storages["workflow_images"]
            try:
                _verify_workflow_storage(storage, tracked_keys)
            except B2VerificationError:
                raise
            except Exception as error:
                raise B2VerificationError(
                    f"Workflow lifecycle under '{run_prefix}' failed ({type(error).__name__})."
                ) from None
            finally:
                failed_cleanup = []
                for key in dict.fromkeys(tracked_keys):
                    try:
                        storage.delete(key)
                        _expect_workflow_image_missing(key, storage)
                    except Exception:
                        failed_cleanup.append(f"{run_prefix}{key}")
                if failed_cleanup:
                    raise B2VerificationError(
                        f"Workflow test cleanup could not be verified for {failed_cleanup}."
                    )
    finally:
        teardown_databases(old_config, verbosity=0)
    return run_prefix


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Opt-in, fail-closed Backblaze B2 storage verification against an "
            "isolated test bucket."
        )
    )
    parser.add_argument(
        "--confirm-isolated-b2-test",
        action="store_true",
        help="Explicit opt-in required before touching isolated B2 test storage.",
    )
    parser.add_argument(
        "--verify-workflow",
        action="store_true",
        help="Also run the separately authorized M3-T07 Workflow checks.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.confirm_isolated_b2_test:
        print(
            "Refusing to run without explicit --confirm-isolated-b2-test opt-in.",
            file=sys.stderr,
        )
        return 2

    try:
        config = load_isolated_config()
        isolation = verify_credential_isolation(config)
        lifecycle = verify_django_storage_lifecycle(config)
    except B2VerificationError as exc:
        print(f"Fail-closed B2 verification aborted: {exc}", file=sys.stderr)
        return 1

    print(
        f"Verified B2 credential isolation for bucket '{isolation['bucket_name']}' "
        f"(region={config.region_name}, capabilities={','.join(isolation['capabilities'])})."
    )
    print(
        f"Verified upload, copy-only preservation, replacement, readback, and cleanup "
        f"under '{lifecycle['run_prefix']}'."
    )
    print(f"Initial key (deleted on replace): {lifecycle['initial_full_key']}")
    print(f"Replacement key (deleted on clear): {lifecycle['replacement_full_key']}", flush=True)

    if args.verify_workflow:
        try:
            run_prefix = verify_django_workflow_lifecycle(config)
        except B2VerificationError as exc:
            print(f"Workflow B2 verification failed: {exc}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"Workflow B2 verification failed ({type(exc).__name__}).", file=sys.stderr)
            return 1
        print(
            f"Verified Workflow upload, full-resolution readback, retention, restore, "
            f"undo and cleanup under '{run_prefix}'."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
