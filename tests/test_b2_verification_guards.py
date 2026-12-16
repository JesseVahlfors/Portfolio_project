"""Offline unit tests for fail-closed guards in scripts.verify_b2_storage."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from scripts.verify_b2_storage import (
    B2IsolationError,
    B2VerificationConfigError,
    _object_exists_in_b2,
    load_isolated_config,
    main,
    verify_credential_isolation,
)


def valid_env(**overrides):
    env = {
        "B2_ISOLATED_TEST_BUCKET_NAME": "synthetic-isolated-test-bucket",
        "B2_ISOLATED_TEST_KEY_ID": "test-key-id",
        "B2_ISOLATED_TEST_KEY": "test-key-secret",
        "B2_ISOLATED_TEST_REGION": "synthetic-region-1",
        "B2_ISOLATED_TEST_PREFIX": "media/b2-verify-test/",
        "B2_FORBIDDEN_BUCKETS": "synthetic-prod-bucket",
    }
    env.update(overrides)
    return env


def fake_b2_api(allowed):
    api = MagicMock()
    api.account_info.get_allowed.return_value = allowed
    return lambda: api


def s3_error(status, code, operation="HeadBucket", *, region=None):
    metadata = {"HTTPStatusCode": status}
    if region is not None:
        metadata["HTTPHeaders"] = {"x-amz-bucket-region": region}
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": metadata}, operation)


def fake_s3_client(*, allow_forbidden=False):
    client = MagicMock()
    if allow_forbidden:
        client.head_bucket.return_value = {}
        client.list_objects_v2.return_value = {"KeyCount": 0}
    else:
        client.head_bucket.side_effect = s3_error(403, "403")
        client.list_objects_v2.side_effect = s3_error(403, "AccessDenied", "ListObjectsV2")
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


@pytest.mark.parametrize("forbidden_value", ["", "   ", " , "])
def test_load_isolated_config_requires_at_least_one_forbidden_bucket(forbidden_value):
    env = valid_env(B2_FORBIDDEN_BUCKETS=forbidden_value)
    with pytest.raises(B2VerificationConfigError, match="B2_FORBIDDEN_BUCKETS"):
        load_isolated_config(env, allow_in_pytest=True)

    env.pop("B2_FORBIDDEN_BUCKETS")
    with pytest.raises(B2VerificationConfigError, match="B2_FORBIDDEN_BUCKETS"):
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
        {"B2_ISOLATED_TEST_BUCKET_NAME": "synthetic-prod-bucket"},
        {"B2_ISOLATED_TEST_BUCKET_NAME": "SYNTHETIC-PROD-BUCKET"},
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
    for bad_bucket in ("synthetic-prod-bucket", "some-other-bucket"):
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
        "bucketName": "synthetic-isolated-test-bucket",
        "capabilities": ["readFiles", "writeFiles", "deleteFiles", "writeKeys"],
    }
    with pytest.raises(B2IsolationError, match="administrative capabilities"):
        verify_credential_isolation(
            config,
            b2_api_factory=fake_b2_api(admin_allowed),
            s3_client_factory=fake_s3_client(),
        )

    valid_allowed = {
        "bucketName": "synthetic-isolated-test-bucket",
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
        "bucketName": "synthetic-isolated-test-bucket",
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
    assert result["bucket_name"] == "synthetic-isolated-test-bucket"
    assert SimpleNamespace(**result).bucket_name == "synthetic-isolated-test-bucket"


@pytest.fixture
def isolation_probes():
    config = load_isolated_config(valid_env(), allow_in_pytest=True)
    allowed = {
        "bucketName": config.bucket_name,
        "capabilities": ["readFiles", "writeFiles", "deleteFiles"],
        "namePrefix": config.prefix,
    }
    return config, allowed, fake_s3_client()(config)


@pytest.mark.parametrize("missing", ["readFiles", "writeFiles", "deleteFiles"])
def test_missing_data_capability_fails_native_guard_before_s3(isolation_probes, missing):
    config, allowed, client = isolation_probes
    allowed["capabilities"].remove(missing)
    factory = MagicMock(return_value=client)
    with pytest.raises(B2IsolationError, match=rf"lacks required file capabilities: {missing}"):
        verify_credential_isolation(
            config, b2_api_factory=fake_b2_api(allowed), s3_client_factory=factory
        )
    factory.assert_not_called()


def test_mismatched_name_prefix_fails_native_guard_before_s3(isolation_probes):
    config, allowed, client = isolation_probes
    allowed["namePrefix"] = "media/other-isolated-test/"
    factory = MagicMock(return_value=client)
    with pytest.raises(B2IsolationError, match="namePrefix.*does not permit"):
        verify_credential_isolation(
            config, b2_api_factory=fake_b2_api(allowed), s3_client_factory=factory
        )
    factory.assert_not_called()


def test_list_succeeding_after_head_denial_fails_isolation(isolation_probes):
    config, allowed, client = isolation_probes
    client.list_objects_v2.side_effect = None
    client.list_objects_v2.return_value = {"KeyCount": 0}
    with pytest.raises(B2IsolationError, match="S3 list_objects_v2 succeeded"):
        verify_credential_isolation(
            config, b2_api_factory=fake_b2_api(allowed), s3_client_factory=lambda _: client
        )
    client.list_objects_v2.assert_called_once_with(Bucket="synthetic-prod-bucket", MaxKeys=1)


@pytest.mark.parametrize("operation", ["head_bucket", "list_objects_v2"])
@pytest.mark.parametrize(
    ("status", "code", "region", "message"),
    [
        (404, "NoSuchBucket", None, "did not confirm access denial"),
        (400, "InvalidRequest", None, "did not confirm access denial"),
        (403, "InvalidAccessKeyId", None, "did not confirm access denial"),
        (503, "SlowDown", None, "did not confirm access denial"),
        (500, "AccessDenied", None, "did not confirm access denial"),
        (None, "403", None, "did not confirm access denial"),
        (301, "PermanentRedirect", None, "region mismatch"),
        (400, "AuthorizationHeaderMalformed", None, "region mismatch"),
        (403, "Forbidden", "other-region-2", "region mismatch"),
    ],
)
def test_inconclusive_bucket_errors_fail_closed(isolation_probes, operation, status, code, region, message):
    config, allowed, client = isolation_probes
    getattr(client, operation).side_effect = s3_error(status, code, operation, region=region)
    with pytest.raises(B2IsolationError, match=rf"S3 {operation}.*{message}"):
        verify_credential_isolation(
            config, b2_api_factory=fake_b2_api(allowed), s3_client_factory=lambda _: client
        )
    if operation == "head_bucket":
        client.list_objects_v2.assert_not_called()
    else:
        client.head_bucket.assert_called_once()


def test_transport_error_fails_closed_after_head_denial(isolation_probes):
    config, allowed, client = isolation_probes
    client.list_objects_v2.side_effect = EndpointConnectionError(endpoint_url="https://test.invalid")
    with pytest.raises(B2IsolationError, match="S3 list_objects_v2.*could not be completed"):
        verify_credential_isolation(
            config, b2_api_factory=fake_b2_api(allowed), s3_client_factory=lambda _: client
        )
    client.head_bucket.assert_called_once()


def test_both_probes_must_confirm_denial_for_every_forbidden_bucket(isolation_probes):
    _, allowed, client = isolation_probes
    config = load_isolated_config(
        valid_env(B2_FORBIDDEN_BUCKETS="synthetic-prod-bucket,second-bucket"), allow_in_pytest=True
    )
    client.list_objects_v2.side_effect = s3_error(403, "Forbidden", "ListObjectsV2", region=config.region_name)
    verify_credential_isolation(
        config, b2_api_factory=fake_b2_api(allowed), s3_client_factory=lambda _: client
    )
    for probe in (client.head_bucket, client.list_objects_v2):
        assert [call.kwargs["Bucket"] for call in probe.call_args_list] == [
            "second-bucket", "synthetic-prod-bucket"
        ]


def test_object_probe_distinguishes_existing_missing_and_denied():
    client = MagicMock()
    key = "media/isolated-test/object.png"
    bucket = "synthetic-isolated-bucket"
    assert _object_exists_in_b2(client, bucket, key) is True
    client.head_object.side_effect = s3_error(404, "404", "HeadObject")
    assert _object_exists_in_b2(client, bucket, key) is False
    for status, code in ((403, "AccessDenied"), (404, "NoSuchBucket"), (500, "NoSuchKey")):
        client.head_object.side_effect = s3_error(status, code, "HeadObject")
        with pytest.raises(ClientError):
            _object_exists_in_b2(client, bucket, key)
