"""Offline unit tests for fail-closed guards in scripts.verify_b2_storage."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from scripts.verify_b2_storage import (
    B2IsolationError,
    B2VerificationConfigError,
    load_isolated_config,
    main,
    verify_credential_isolation,
)


def valid_env(**overrides):
    env = {
        "B2_ISOLATED_TEST_BUCKET_NAME": "portfolio-storage-test",
        "B2_ISOLATED_TEST_KEY_ID": "test-key-id",
        "B2_ISOLATED_TEST_KEY": "test-key-secret",
        "B2_ISOLATED_TEST_REGION": "eu-central-003",
        "B2_ISOLATED_TEST_PREFIX": "media/b2-verify-test/",
    }
    env.update(overrides)
    return env


def fake_b2_api(allowed):
    api = MagicMock()
    api.account_info.get_allowed.return_value = allowed
    return lambda: api


def fake_s3_client(*, allow_forbidden=False):
    client = MagicMock()
    if allow_forbidden:
        client.head_bucket.return_value = {}
        client.list_objects_v2.return_value = {"KeyCount": 0}
    else:
        error = ClientError(
            {"Error": {"Code": "403", "Message": "Forbidden"}}, "HeadBucket"
        )
        client.head_bucket.side_effect = error
        client.list_objects_v2.side_effect = error
    return lambda _config: client


def test_cli_requires_explicit_opt_in_flag(capsys):
    with patch("scripts.verify_b2_storage.load_isolated_config") as loader:
        exit_code = main([])
    assert exit_code == 2
    loader.assert_not_called()
    assert "--confirm-isolated-b2-test" in capsys.readouterr().err


@pytest.mark.parametrize(
    "missing_var",
    [
        "B2_ISOLATED_TEST_BUCKET_NAME",
        "B2_ISOLATED_TEST_KEY_ID",
        "B2_ISOLATED_TEST_KEY",
        "B2_ISOLATED_TEST_REGION",
        "B2_ISOLATED_TEST_PREFIX",
    ],
)
def test_load_isolated_config_rejects_missing_or_blank_vars(missing_var):
    env = valid_env(**{missing_var: "   "})
    with pytest.raises(B2VerificationConfigError, match=missing_var):
        load_isolated_config(env, allow_in_pytest=True)

    env.pop(missing_var)
    with pytest.raises(B2VerificationConfigError, match=missing_var):
        load_isolated_config(env, allow_in_pytest=True)


@pytest.mark.parametrize(
    "bad_prefix",
    ["", "media", "media/", "/media/test/", "other/test/", "media/../test/", "media/a b/"],
)
def test_load_isolated_config_rejects_unsafe_or_missing_test_prefix(bad_prefix):
    with pytest.raises(B2VerificationConfigError, match="B2_ISOLATED_TEST_PREFIX"):
        load_isolated_config(
            valid_env(B2_ISOLATED_TEST_PREFIX=bad_prefix),
            allow_in_pytest=True,
        )


@pytest.mark.parametrize(
    "env_overrides",
    [
        {"B2_ISOLATED_TEST_BUCKET_NAME": "portfolio-storage"},
        {"B2_ISOLATED_TEST_BUCKET_NAME": "PORTFOLIO-STORAGE"},
        {
            "B2_ISOLATED_TEST_BUCKET_NAME": "custom-prod-bucket",
            "B2_BUCKET_NAME": "custom-prod-bucket",
        },
        {
            "B2_ISOLATED_TEST_BUCKET_NAME": "secondary-prod",
            "B2_FORBIDDEN_BUCKETS": "other, secondary-prod",
        },
    ],
)
def test_load_isolated_config_rejects_forbidden_buckets(env_overrides):
    with pytest.raises(B2VerificationConfigError, match="forbidden"):
        load_isolated_config(valid_env(**env_overrides), allow_in_pytest=True)


def test_load_isolated_config_rejects_production_key_collision():
    with pytest.raises(B2VerificationConfigError, match="must not match production"):
        load_isolated_config(
            valid_env(B2_APPLICATION_KEY_ID="test-key-id"),
            allow_in_pytest=True,
        )


def test_load_isolated_config_refuses_ci_and_default_pytest():
    with pytest.raises(B2VerificationConfigError, match="pytest"):
        load_isolated_config(valid_env(PYTEST_CURRENT_TEST="1"), allow_in_pytest=False)
    with pytest.raises(B2VerificationConfigError, match="CI"):
        load_isolated_config(valid_env(CI="true"), allow_in_pytest=True)


def test_verify_credential_isolation_rejects_account_wide_key():
    config = load_isolated_config(valid_env(), allow_in_pytest=True)
    allowed = {
        "bucketName": None,
        "capabilities": ["readFiles", "writeFiles", "deleteFiles"],
    }
    with pytest.raises(B2IsolationError, match="not bucket-scoped"):
        verify_credential_isolation(
            config,
            b2_api_factory=fake_b2_api(allowed),
            s3_client_factory=fake_s3_client(),
        )


def test_verify_credential_isolation_rejects_mismatched_or_forbidden_bucket_key():
    config = load_isolated_config(valid_env(), allow_in_pytest=True)
    for bad_bucket in ("portfolio-storage", "some-other-bucket"):
        allowed = {
            "bucketName": bad_bucket,
            "capabilities": ["readFiles", "writeFiles", "deleteFiles"],
        }
        with pytest.raises(B2IsolationError):
            verify_credential_isolation(
                config,
                b2_api_factory=fake_b2_api(allowed),
                s3_client_factory=fake_s3_client(),
            )


def test_verify_credential_isolation_rejects_admin_capabilities_and_cross_bucket_s3():
    config = load_isolated_config(valid_env(), allow_in_pytest=True)
    admin_allowed = {
        "bucketName": "portfolio-storage-test",
        "capabilities": ["readFiles", "writeFiles", "deleteFiles", "writeKeys"],
    }
    with pytest.raises(B2IsolationError, match="administrative capabilities"):
        verify_credential_isolation(
            config,
            b2_api_factory=fake_b2_api(admin_allowed),
            s3_client_factory=fake_s3_client(),
        )

    valid_allowed = {
        "bucketName": "portfolio-storage-test",
        "capabilities": ["listBuckets", "listFiles", "readFiles", "writeFiles", "deleteFiles"],
    }
    with pytest.raises(B2IsolationError, match="S3 head_bucket succeeded"):
        verify_credential_isolation(
            config,
            b2_api_factory=fake_b2_api(valid_allowed),
            s3_client_factory=fake_s3_client(allow_forbidden=True),
        )


def test_verify_credential_isolation_succeeds_for_least_privilege_test_key():
    config = load_isolated_config(valid_env(), allow_in_pytest=True)
    valid_allowed = {
        "bucketName": "portfolio-storage-test",
        "capabilities": [
            "listBuckets",
            "listFiles",
            "readFiles",
            "writeBuckets",
            "writeFiles",
            "deleteFiles",
        ],
        "namePrefix": None,
    }
    result = verify_credential_isolation(
        config,
        b2_api_factory=fake_b2_api(valid_allowed),
        s3_client_factory=fake_s3_client(allow_forbidden=False),
    )
    assert result["bucket_name"] == "portfolio-storage-test"
    assert SimpleNamespace(**result).bucket_name == "portfolio-storage-test"
