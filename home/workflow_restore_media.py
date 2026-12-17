"""Deadline-bound, lightweight media checks shared by restoration and B2 verification."""

from queue import Empty, Queue
from threading import BoundedSemaphore, Thread
from time import monotonic

from botocore.config import Config
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError
from storages.backends.s3 import S3Storage

from .workflow_images import WorkflowImageStorageError, workflow_image_storage
from .workflow_snapshots import IMAGE_KEY_FIELD

RESTORE_PROBE_SECONDS = 15
_probe_slots = BoundedSemaphore(4)


class WorkflowImageMissing(WorkflowImageStorageError):
    """A lightweight probe confirmed that a referenced object was absent."""


def _remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Workflow media verification deadline expired.")
    return remaining


def _head_object(storage, key, deadline):
    session = storage._create_session()
    remaining = _remaining(deadline)
    config = storage.client_config.merge(
        Config(
            connect_timeout=min(3, remaining / 2),
            read_timeout=min(10, remaining / 2),
            retries={"mode": "standard", "total_max_attempts": 1},
        )
    )
    client = session.client(
        "s3",
        region_name=storage.region_name,
        use_ssl=storage.use_ssl,
        endpoint_url=storage.endpoint_url,
        config=config,
        verify=storage.verify,
    )
    sent = False

    def before_send(**kwargs):
        nonlocal sent
        _remaining(deadline)
        # A redirect handler can attempt another request independently of retries.
        if sent:
            raise WorkflowImageStorageError(
                "Workflow media probe attempted to redirect or retry."
            )
        sent = True

    try:
        client.meta.events.register("before-send.s3.HeadObject", before_send)
        response = client.head_object(
            Bucket=storage.bucket_name, Key=storage._normalize_name(key)
        )
    except ClientError as error:
        metadata = error.response.get("ResponseMetadata", {})
        code = str(error.response.get("Error", {}).get("Code"))
        region = metadata.get("HTTPHeaders", {}).get("x-amz-bucket-region")
        if (
            metadata.get("HTTPStatusCode") == 404
            and code in {"404", "NotFound", "NoSuchKey"}
            and (not region or region == storage.region_name)
        ):
            return False
        raise
    finally:
        client.close()
    if response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 200:
        raise WorkflowImageStorageError(
            "Workflow media probe returned an inconclusive response."
        )
    return True


def verify_workflow_images(keys, *, storage=None):
    """Require every distinct key to exist within one overall deadline."""
    keys = tuple(dict.fromkeys(keys))
    for key in keys:
        if not isinstance(key, str) or not key:
            raise WorkflowImageStorageError("Invalid Workflow media probe key.")
        IMAGE_KEY_FIELD.clean(key, None)
    if not keys:
        return
    if storage is None:
        storage = workflow_image_storage()

    deadline = monotonic() + RESTORE_PROBE_SECONDS
    if not _probe_slots.acquire(timeout=RESTORE_PROBE_SECONDS):
        raise WorkflowImageStorageError("Workflow media verification timed out.")
    result = Queue(maxsize=1)

    def probe():
        try:
            for key in keys:
                _remaining(deadline)
                if isinstance(storage, S3Storage):
                    exists = _head_object(storage, key, deadline)
                else:
                    exists = storage.exists(key)
                _remaining(deadline)
                if exists is False:
                    raise WorkflowImageMissing(f"Workflow image is missing: {key}")
                if exists is not True:
                    raise WorkflowImageStorageError(
                        "Workflow media probe was inconclusive."
                    )
        except Exception as error:
            result.put(error)
        else:
            result.put(None)
        finally:
            _probe_slots.release()

    # DNS, library code and filesystem calls may exceed their socket timeouts.
    # The caller still returns at the deadline. A stuck call holds its worker slot.
    worker = Thread(target=probe, daemon=True, name="workflow-media-probe")
    try:
        worker.start()
    except BaseException:
        _probe_slots.release()
        raise
    try:
        error = result.get(timeout=_remaining(deadline))
        _remaining(deadline)
    except (Empty, TimeoutError):
        raise WorkflowImageStorageError(
            "Workflow media verification timed out."
        ) from None
    if isinstance(error, (TimeoutError, ConnectTimeoutError, ReadTimeoutError)):
        raise WorkflowImageStorageError(
            "Workflow media verification timed out."
        ) from None
    if isinstance(error, WorkflowImageStorageError):
        raise error
    if error is not None:
        raise WorkflowImageStorageError(
            f"Workflow media verification failed ({type(error).__name__})."
        ) from None
