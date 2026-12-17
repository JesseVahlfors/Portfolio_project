from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError
from django.core.files.storage import FileSystemStorage
from storages.backends.s3 import S3Storage

from home.models import WORKFLOW_IMAGE_PREFIX, WorkflowBlock, WorkflowPageRevision
from home.workflow_images import WorkflowImageStorageError
from home.workflow_restore_media import WorkflowImageMissing, verify_workflow_images
from scripts.verify_b2_storage import (
    B2VerificationError,
    _expect_workflow_image_missing,
    _verify_workflow_storage,
)

KEY = f"{WORKFLOW_IMAGE_PREFIX}test.png"
OTHER_KEY = f"{WORKFLOW_IMAGE_PREFIX}other.png"


def s3_failure(status, code, *, region=None):
    return ClientError(
        {
            "Error": {"Code": code},
            "ResponseMetadata": {
                "HTTPStatusCode": status,
                "HTTPHeaders": {"x-amz-bucket-region": region} if region else {},
            },
        },
        "HeadObject",
    )


@pytest.fixture
def fake_s3(monkeypatch):
    storage = S3Storage(
        bucket_name="isolated-test",
        region_name="us-west-002",
        location="media/synthetic/run/",
        endpoint_url="https://storage.example.invalid",
        file_overwrite=True,
        client_config=Config(
            connect_timeout=40, read_timeout=40, retries={"total_max_attempts": 9}
        ),
    )
    calls = SimpleNamespace(
        client=[],
        head=[],
        closed=0,
        reply={"ResponseMetadata": {"HTTPStatusCode": 200}},
    )

    def create_client(service, **options):
        calls.client.append((service, options))

        def register(event, handler):
            assert event == "before-send.s3.HeadObject"
            client.before_send = handler

        def head(**kwargs):
            client.before_send()
            calls.head.append(kwargs)
            if isinstance(calls.reply, Exception):
                raise calls.reply
            if callable(calls.reply):
                return calls.reply(client.before_send)
            return calls.reply

        def close():
            calls.closed += 1

        client = SimpleNamespace(
            head_object=head,
            close=close,
            meta=SimpleNamespace(events=SimpleNamespace(register=register)),
        )
        return client

    monkeypatch.setattr(
        storage, "_create_session", lambda: SimpleNamespace(client=create_client)
    )
    return storage, calls


def test_workflow_restore_uses_ordered_deduplicated_head_with_scoped_keys_and_no_retries(
    fake_s3,
):
    storage, calls = fake_s3
    verify_workflow_images([KEY, KEY, OTHER_KEY, KEY], storage=storage)
    assert calls.head == [
        {"Bucket": "isolated-test", "Key": f"media/synthetic/run/{key}"}
        for key in (KEY, OTHER_KEY)
    ]
    assert calls.closed == 2
    for service, options in calls.client:
        assert service == "s3"
        assert options["endpoint_url"] == "https://storage.example.invalid"
        config = options["config"]
        assert 0 < config.connect_timeout <= 3
        assert 0 < config.read_timeout <= 10
        assert config.connect_timeout + config.read_timeout <= 15
        assert config.retries["total_max_attempts"] == 1


@pytest.mark.parametrize(
    ("reply", "failure"),
    [
        (s3_failure(404, "404"), WorkflowImageMissing),
        (s3_failure(404, "NoSuchKey"), WorkflowImageMissing),
        (s3_failure(403, "AccessDenied"), WorkflowImageStorageError),
        (s3_failure(404, "AccessDenied"), WorkflowImageStorageError),
        (s3_failure(404, "404", region="us-west-004"), WorkflowImageStorageError),
        (s3_failure(301, "PermanentRedirect"), WorkflowImageStorageError),
        (
            EndpointConnectionError(endpoint_url="https://storage.example.invalid"),
            WorkflowImageStorageError,
        ),
        (
            ReadTimeoutError(endpoint_url="https://storage.example.invalid"),
            WorkflowImageStorageError,
        ),
        (RuntimeError("unexpected offline failure"), WorkflowImageStorageError),
        ({}, WorkflowImageStorageError),
    ],
)
def test_offline_b2_probe_only_classifies_confirmed_absence_as_missing(
    fake_s3, reply, failure
):
    storage, calls = fake_s3
    calls.reply = reply
    with pytest.raises(failure) as raised:
        verify_workflow_images([KEY, OTHER_KEY], storage=storage)
    assert type(raised.value) is failure
    assert len(calls.head) == calls.closed == 1


def test_verifier_missing_expectation_never_accepts_authorization_denial(fake_s3):
    storage, calls = fake_s3
    with pytest.raises(B2VerificationError):
        _expect_workflow_image_missing(KEY, storage)
    calls.reply = s3_failure(404, "404")
    _expect_workflow_image_missing(KEY, storage)
    calls.reply = s3_failure(403, "AccessDenied")
    with pytest.raises(WorkflowImageStorageError):
        _expect_workflow_image_missing(KEY, storage)


def test_sdk_region_redirect_cannot_send_a_second_http_request(fake_s3):
    storage, calls = fake_s3
    calls.reply = lambda before_send: before_send()
    with pytest.raises(WorkflowImageStorageError, match="redirect or retry"):
        verify_workflow_images([KEY], storage=storage)
    assert len(calls.head) == calls.closed == 1


def test_slow_second_b2_probe_only_gets_remaining_budget_and_cannot_hold_caller(
    fake_s3, monkeypatch
):
    from home import workflow_restore_media

    storage, calls = fake_s3
    release = Event()
    exited = Event()
    monkeypatch.setattr(workflow_restore_media, "RESTORE_PROBE_SECONDS", 0.3)

    def slow_response(before_send):
        if len(calls.head) == 1:
            release.wait(0.08)
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}
        release.wait(4)
        exited.set()
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    calls.reply = slow_response
    started = monotonic()
    try:
        with pytest.raises(WorkflowImageStorageError, match="timed out"):
            verify_workflow_images(
                [KEY, OTHER_KEY, KEY.replace("test", "never")], storage=storage
            )
        assert monotonic() - started < 1.5
    finally:
        release.set()
    assert exited.wait(1)
    assert len(calls.head) == 2
    first, second = [options["config"] for _, options in calls.client]
    assert (
        second.connect_timeout + second.read_timeout
        < first.connect_timeout + first.read_timeout
    )


@pytest.mark.django_db(transaction=True)
def test_offline_verifier_exercises_real_workflow_lifecycle_and_retains_two_keys(
    tmp_path,
):
    storage = FileSystemStorage(location=tmp_path)
    created = []
    _verify_workflow_storage(storage, created)
    assert len(created) == 2 and created[0] != created[1]
    assert all(
        key.startswith(WORKFLOW_IMAGE_PREFIX) and storage.exists(key) for key in created
    )
    assert WorkflowBlock.objects.get().image_key == created[1]
    assert list(WorkflowPageRevision.objects.values_list("action", flat=True)) == [
        "restore",
        "restore",
        "change",
        "add",
        "baseline",
    ]
