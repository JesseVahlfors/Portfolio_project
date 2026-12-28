from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO, StringIO
from threading import Barrier, Event
from time import monotonic

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.test.utils import CaptureQueriesContext
from PIL import Image

from . import workflow_mutations as workflow
from .models import (
    WORKFLOW_IMAGE_PREFIX,
    WorkflowBlock,
    WorkflowCheckpoint,
    WorkflowPageRevision,
    WorkflowPageState,
)
from .workflow_images import WorkflowImageStorageError
from .workflow_snapshots import WorkflowHistoryError, snapshot

pytestmark = pytest.mark.django_db(transaction=True)
HEADING = {"heading_text": "Methods", "heading_level": 2}
IMAGE = {"image_alt": "Diagram", "image_layout": "standard"}


@pytest.fixture
def owner(django_user_model):
    return django_user_model.objects.create_user(
        username="synthetic-owner", is_superuser=True
    )


@pytest.fixture
def storage():
    class Storage:
        def __init__(self):
            self.objects = {}
            self.probed = []
            self.deleted = []
            self.listed = []

        def save(self, name, content, *, max_length):
            assert connection.get_autocommit() and not connection.in_atomic_block
            key = name.replace(".png", "_storage.png")
            self.objects[key] = content.read()
            return key

        def delete(self, key):
            assert connection.get_autocommit() and not connection.in_atomic_block
            self.deleted.append(key)
            del self.objects[key]

        def exists(self, key):
            self.probed.append(key)
            return key in self.objects

        def open(self, key, mode):
            return BytesIO(self.objects[key])

        def listdir(self, directory):
            self.listed.append(directory)
            return [], list(self.objects)

    return Storage()


def upload():
    with BytesIO() as data, Image.new("RGB", (20, 10), "green") as image:
        image.save(data, format="PNG")
        return SimpleUploadedFile("diagram.png", data.getvalue(), "image/png")


def add_heading(owner, revision=0, **fields):
    return workflow.add_block(
        owner, expected_revision=revision, block_type="heading", fields=HEADING | fields
    )


def add_image(owner, storage, revision=0, **fields):
    return workflow.add_block(
        owner,
        expected_revision=revision,
        block_type="image",
        fields=IMAGE | fields,
        upload=upload(),
        storage=storage,
    )


def database_state():
    return (
        list(WorkflowBlock.objects.values()),
        list(WorkflowPageState.objects.values()),
        list(WorkflowPageRevision.objects.values()),
        list(WorkflowCheckpoint.objects.values()),
    )


def restore(owner, current, target, storage=None):
    return workflow.restore_revision(
        owner, expected_revision=current, target_revision=target, storage=storage
    )


def test_full_page_checkpoints_noops_and_undo_preserve_identities(owner, storage):
    heading = add_heading(owner)
    original = WorkflowBlock.objects.get(pk=heading.block_id)
    image = add_image(owner, storage, heading.revision, is_visible=False)
    original_key = WorkflowBlock.objects.get(pk=image.block_id).image_key
    at_checkpoint = WorkflowPageState.objects.get().content_updated_at
    checkpoint = workflow.create_checkpoint(
        owner, expected_revision=2, name="  Partial session  "
    )
    assert (checkpoint.revision, checkpoint.changed) == (2, False)
    assert WorkflowPageState.objects.get().content_updated_at == at_checkpoint
    label = WorkflowCheckpoint.objects.get(pk=checkpoint.checkpoint_id)
    assert (label.name, label.revision_id, label.actor_username) == (
        "Partial session",
        2,
        owner.username,
    )
    recorded = label.revision
    assert recorded.block_count == 2 and recorded.image_count == 1
    assert recorded.payload["version"] == 1
    assert recorded.payload["blocks"][1]["is_visible"] is False
    assert recorded.payload == snapshot(WorkflowBlock.objects.all()).payload
    assert recorded.digest == snapshot(WorkflowBlock.objects.all()).digest
    assert WorkflowPageRevision.objects.count() == 3

    before = database_state()
    result = workflow.change_block(
        owner,
        expected_revision=2,
        block_id=original.pk,
        fields={"heading_text": "Methods"},
    )
    assert (result.changed, result.revision) == (False, 2)
    assert database_state() == before

    workflow.delete_block(owner, expected_revision=2, block_id=original.pk)
    replacement = workflow.change_block(
        owner,
        expected_revision=3,
        block_id=image.block_id,
        fields={"is_visible": True},
        upload=upload(),
        storage=storage,
    )
    replacement_key = WorkflowBlock.objects.get(pk=image.block_id).image_key
    extra = add_heading(owner, replacement.revision, heading_text="Later")
    reordered = workflow.reorder_blocks(
        owner,
        expected_revision=extra.revision,
        positions={extra.block_id: 0, image.block_id: 30},
    )
    assert list(WorkflowBlock.objects.values_list("pk", flat=True)) == [
        extra.block_id,
        image.block_id,
    ]
    assert storage.probed == storage.deleted == []
    assert original_key != replacement_key
    assert original_key.endswith("_storage.png")

    restored = restore(owner, reordered.revision, label.revision_id, storage)
    recovered = WorkflowBlock.objects.get(pk=original.pk)
    assert (recovered.pk, recovered.anchor, recovered.created_at) == (
        original.pk,
        original.anchor,
        original.created_at,
    )
    assert WorkflowBlock.objects.get(pk=image.block_id).image_key == original_key
    assert not WorkflowBlock.objects.get(pk=image.block_id).is_visible
    assert not WorkflowBlock.objects.filter(pk=extra.block_id).exists()
    assert (
        WorkflowPageRevision.objects.get(pk=restored.revision).payload
        == recorded.payload
    )
    before = database_state()
    assert not restore(owner, restored.revision, label.revision_id, storage).changed
    assert database_state() == before

    undone = restore(owner, restored.revision, reordered.revision, storage)
    assert WorkflowPageRevision.objects.get(pk=undone.revision).action == "restore"
    assert WorkflowPageRevision.objects.get(pk=undone.revision).payload == (
        WorkflowPageRevision.objects.get(pk=reordered.revision).payload
    )
    assert list(WorkflowBlock.objects.values_list("pk", flat=True)) == [
        extra.block_id,
        image.block_id,
    ]
    assert storage.probed == [original_key, original_key, replacement_key]
    assert storage.deleted == []


def test_empty_read_does_not_initialize_and_permission_boundary_precedes_lookups(
    owner, django_user_model, storage
):
    WorkflowPageState.objects.all().delete()
    WorkflowPageRevision.objects.all().delete()
    assert workflow.current_workflow_revision(owner) == 0
    assert list(workflow.workflow_history(owner)) == []
    assert not WorkflowPageState.objects.exists()
    assert not WorkflowPageRevision.objects.exists()
    staff = django_user_model.objects.create_user(username="staff", is_staff=True)
    inactive = django_user_model.objects.create_user(
        username="inactive", is_active=False, is_superuser=True, is_staff=True
    )
    for actor in (None, staff, inactive):
        for operation in (
            lambda: add_image(actor, storage),
            lambda: workflow.change_block(
                actor, expected_revision=-1, block_id="invalid", fields={}
            ),
            lambda: workflow.reorder_blocks(actor, expected_revision=0, positions={}),
            lambda: workflow.delete_block(
                actor, expected_revision=0, block_id="invalid"
            ),
            lambda: workflow.create_checkpoint(
                actor, expected_revision=0, name="invalid"
            ),
            lambda: restore(actor, 0, 0, storage),
            lambda: workflow.current_workflow_revision(actor),
            lambda: workflow.workflow_history(actor),
        ):
            with CaptureQueriesContext(connection) as queries, pytest.raises(PermissionDenied):
                operation()
            # Staff permission checks can query Django auth, but never Workflow.
            assert all('"home_workflow' not in query["sql"] for query in queries)
    assert storage.objects == {}
    assert storage.probed == []

    stale_owner = django_user_model.objects.get(pk=owner.pk)
    django_user_model.objects.filter(pk=owner.pk).update(is_superuser=False)
    with pytest.raises(PermissionDenied):
        add_image(stale_owner, storage)
    assert not WorkflowPageState.objects.exists()
    assert storage.objects == {}


@pytest.mark.parametrize("timing", ["before", "between", "same_revision"])
def test_missing_image_replacement_distinguishes_stale_revision(
    timing, owner, storage, monkeypatch
):
    image = add_image(owner, storage)
    original_objects = storage.objects.copy()
    observed = workflow._observed_revision
    reads = []

    def remove_image():
        return workflow.delete_block(owner, expected_revision=1, block_id=image.block_id)

    if timing != "between":
        remove_image()
    else:
        def revision_then_delete(using):
            revision = observed(using)
            reads.append(revision)
            if len(reads) == 1:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    _, result = pool.submit(on_separate_connection, remove_image).result(timeout=10)
                assert result.revision == 2
            return revision

        monkeypatch.setattr(workflow, "_observed_revision", revision_then_delete)

    def unexpected_stage(*args, **kwargs):
        pytest.fail("A rejected replacement must not stage an upload.")

    monkeypatch.setattr(workflow, "stage_workflow_image", unexpected_stage)
    if timing == "same_revision":
        with pytest.raises(ValidationError, match="no longer exists"):
            workflow.change_block(
                owner, expected_revision=2, block_id=image.block_id, fields={},
                upload=upload(), storage=storage,
            )
    else:
        with pytest.raises(workflow.WorkflowConflict, match="Expected Workflow revision 1, found 2"):
            workflow.change_block(
                owner, expected_revision=1, block_id=image.block_id, fields={},
                upload=upload(), storage=storage,
            )
    if timing == "between":
        assert reads == [1, 2]
    assert not WorkflowBlock.objects.exists()
    assert list(WorkflowPageRevision.objects.values_list("action", flat=True)) == [
        "delete", "add", "baseline",
    ]
    assert WorkflowPageState.objects.get().current_revision_id == 2
    assert storage.objects == original_objects
    assert storage.deleted == []


@pytest.mark.parametrize("name", ["\ud800", "A\x00B", "a" * 101, " \n "])
def test_invalid_checkpoint_name_is_rejected_before_lock_or_name_query(owner, name, monkeypatch):
    add_heading(owner)
    before = database_state()

    def unexpected_lock(*args, **kwargs):
        pytest.fail("Checkpoint text must be validated before taking the page lock.")

    monkeypatch.setattr(workflow, "_lock_state", unexpected_lock)
    with CaptureQueriesContext(connection) as queries, pytest.raises(ValidationError):
        workflow.create_checkpoint(owner, expected_revision=1, name=name)
    assert all('"home_workflowcheckpoint' not in query["sql"] for query in queries)
    assert database_state() == before


def test_checkpoint_unicode_and_duplicate_preserve_page_and_revision(owner):
    add_heading(owner)
    before = database_state()
    workflow.create_checkpoint(owner, expected_revision=1, name=" Révision 安定 ")
    labeled = database_state()
    assert labeled[:3] == before[:3]
    assert WorkflowCheckpoint.objects.get().name == "Révision 安定"
    with pytest.raises(ValidationError, match="already exists"):
        workflow.create_checkpoint(owner, expected_revision=1, name="Révision 安定")
    assert database_state() == labeled


def test_history_page_count_and_lazy_rows_are_stable_across_concurrent_append(owner):
    first = add_heading(owner)
    for current in range(1, 25):
        workflow.change_block(
            owner, expected_revision=current, block_id=first.block_id,
            fields={"heading_text": f"Revision {current + 1}"},
        )

    with CaptureQueriesContext(connection) as queries:
        page = workflow.workflow_history(owner, page_number=2)
        assert page.paginator.count == 26 and page.paginator.num_pages == 2
        with ThreadPoolExecutor(max_workers=1) as pool:
            _, result = pool.submit(on_separate_connection, lambda: add_heading(owner, 25)).result(timeout=10)
        assert result.revision == 26
        rows = list(page)
        assert [row.number for row in rows] == [0]
        assert all("payload" in row.get_deferred_fields() for row in rows)
        fresh = workflow.workflow_history(owner, page_number=2)
        assert fresh.paginator.count == 27 and fresh.paginator.num_pages == 2
        assert [row.number for row in fresh] == [1, 0]
        assert all("payload" in row.get_deferred_fields() for row in fresh)
    assert all(query["sql"].lstrip().startswith("SELECT") for query in queries)
    assert WorkflowPageState.objects.get().current_revision_id == 26


def test_retired_actor_keeps_history_and_recovery_models_have_no_editor(
    owner, django_user_model
):
    add_heading(owner)
    workflow.create_checkpoint(owner, expected_revision=1, name="Checkpoint")
    username = owner.username
    owner.username = "renamed-owner"
    owner.save(update_fields=["username"])
    owner.delete()

    for record in (
        WorkflowPageRevision.objects.get(pk=1),
        WorkflowCheckpoint.objects.get(),
    ):
        assert record.actor_id is None
        assert record.actor_username == username
    revision = WorkflowPageRevision.objects.get(pk=1)
    with pytest.raises(ValidationError, match="append-only"):
        revision.save()
    with pytest.raises(ValidationError, match="retained"):
        revision.delete()
    for model in (
        WorkflowPageRevision,
        WorkflowPageState,
        WorkflowCheckpoint,
    ):
        assert not admin.site.is_registered(model)
    assert not Permission.objects.filter(
        content_type__app_label="home",
        content_type__model__in=[
            "workflowpagerevision",
            "workflowpagestate",
            "workflowcheckpoint",
        ],
    ).exists()
    next_owner = django_user_model.objects.create_superuser(username="next-owner")
    assert restore(next_owner, 1, 0).revision == 2
    assert not WorkflowBlock.objects.exists()


@pytest.mark.parametrize("operation", ["change", "checkpoint", "restore"])
def test_out_of_band_drift_rejects_each_path_without_reconciling(owner, operation):
    result = add_heading(owner)
    workflow.create_checkpoint(owner, expected_revision=1, name="Original")
    WorkflowBlock.objects.filter(pk=result.block_id).update(
        heading_text="Unsnapshotted text"
    )
    before = database_state()
    with pytest.raises(workflow.WorkflowDriftError):
        if operation == "change":
            workflow.change_block(
                owner,
                expected_revision=1,
                block_id=result.block_id,
                fields={"is_visible": False},
            )
        elif operation == "checkpoint":
            workflow.create_checkpoint(owner, expected_revision=1, name="Rejected")
        else:
            restore(owner, 1, 0)
    assert database_state() == before


def test_copy_hide_replace_and_delete_live_missing_image_without_probing(
    owner, storage
):
    image = add_image(owner, storage)
    key = WorkflowBlock.objects.get(pk=image.block_id).image_key
    del storage.objects[key]
    workflow.change_block(
        owner,
        expected_revision=1,
        block_id=image.block_id,
        fields={"image_caption": "Changed", "is_visible": False},
        storage=storage,
    )
    workflow.change_block(
        owner,
        expected_revision=2,
        block_id=image.block_id,
        fields={},
        storage=storage,
        upload=upload(),
    )
    workflow.delete_block(owner, expected_revision=3, block_id=image.block_id)
    assert WorkflowPageRevision.objects.count() == 5
    assert storage.probed == storage.deleted == []


def test_failed_snapshot_rolls_back_rows_and_compensates_after_transaction(
    owner, storage, monkeypatch
):
    add_image(owner, storage)
    original_keys = set(storage.objects)
    before = database_state()

    def fail_save(*args, **kwargs):
        assert connection.in_atomic_block
        assert WorkflowPageRevision.objects.count() == 3
        assert WorkflowBlock.objects.count() == 2
        raise OperationalError("synthetic write failure")

    monkeypatch.setattr(WorkflowPageState, "save", fail_save)
    with pytest.raises(OperationalError, match="write failure"):
        add_image(owner, storage, 1)
    assert database_state() == before
    assert len(storage.deleted) == 1
    assert set(storage.objects) == original_keys


def test_ambiguous_commit_retains_object_and_committed_reference(
    owner, storage, monkeypatch, caplog
):
    commit = connection.commit

    def lose_acknowledgement():
        commit()
        raise OperationalError("synthetic acknowledgement failure")

    monkeypatch.setattr(connection, "commit", lose_acknowledgement)
    with pytest.raises(OperationalError, match="acknowledgement"):
        add_image(owner, storage)
    assert WorkflowPageRevision.objects.count() == 2
    assert WorkflowPageState.objects.get().current_revision_id == 1
    key = WorkflowBlock.objects.get().image_key
    assert key in storage.objects
    assert storage.deleted == []
    assert "reference status is uncertain" in caplog.text and key in caplog.text


def test_conflict_after_staging_discards_only_new_key(owner, storage, monkeypatch):
    save = storage.save

    def stage_while_another_write_wins(key, content, *, max_length):
        staged = save(key, content, max_length=max_length)
        add_heading(owner)
        return staged

    monkeypatch.setattr(storage, "save", stage_while_another_write_wins)
    with pytest.raises(workflow.WorkflowConflict):
        add_image(owner, storage)
    assert WorkflowBlock.objects.get().block_type == "heading"
    assert WorkflowPageRevision.objects.count() == 2
    assert len(storage.deleted) == 1
    assert storage.objects == {}


def test_staged_upload_rechecks_owner_under_lock_and_compensates(
    owner, storage, monkeypatch
):
    save = storage.save

    def stage_then_retire_owner(key, content, *, max_length):
        staged = save(key, content, max_length=max_length)
        type(owner).objects.filter(pk=owner.pk).update(is_active=False)
        return staged

    before = database_state()
    monkeypatch.setattr(storage, "save", stage_then_retire_owner)
    with pytest.raises(PermissionDenied):
        add_image(owner, storage)
    assert database_state() == before
    assert len(storage.deleted) == 1
    assert storage.objects == {}


def test_staged_upload_rejects_live_drift_and_compensates(owner, storage):
    heading = add_heading(owner)
    WorkflowBlock.objects.filter(pk=heading.block_id).update(is_visible=False)
    before = database_state()
    with pytest.raises(workflow.WorkflowDriftError):
        add_image(owner, storage, 1)
    assert database_state() == before
    assert len(storage.deleted) == 1
    assert storage.objects == {}


def test_storage_failure_leaves_no_database_write_and_reports_candidate(
    owner, storage, monkeypatch, caplog
):
    original = storage.save

    def fail_after_writing(*args, **kwargs):
        original(*args, **kwargs)
        raise TimeoutError("synthetic secret")

    before = database_state()
    monkeypatch.setattr(storage, "save", fail_after_writing)
    with pytest.raises(WorkflowImageStorageError):
        add_image(owner, storage)
    assert database_state() == before
    assert len(storage.objects) == 1
    assert storage.deleted == []
    assert "Workflow image write failed" in caplog.text
    assert "synthetic secret" not in caplog.text


def on_separate_connection(operation):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pid = cursor.fetchone()[0]
        try:
            return pid, operation()
        except (
            workflow.WorkflowConflict,
            ValidationError,
            WorkflowHistoryError,
        ) as error:
            return pid, error
    finally:
        connections.close_all()


def test_two_first_writers_race_after_flush_on_different_postgresql_connections(
    owner, monkeypatch
):
    WorkflowPageState.objects.all().delete()
    WorkflowPageRevision.objects.all().delete()
    initializers = Barrier(2, timeout=5)
    baseline = workflow._baseline

    def wait_for_both():
        initializers.wait()
        return baseline()

    monkeypatch.setattr(workflow, "_baseline", wait_for_both)
    with ThreadPoolExecutor(max_workers=2) as workers:
        attempts = [
            workers.submit(on_separate_connection, lambda: add_heading(owner))
            for _ in range(2)
        ]
        results = [attempt.result(timeout=10) for attempt in attempts]

    assert results[0][0] != results[1][0]
    assert (
        sum(isinstance(result, workflow.WorkflowConflict) for _, result in results) == 1
    )
    assert (
        sum(isinstance(result, workflow.MutationResult) for _, result in results) == 1
    )
    assert WorkflowPageState.objects.get().current_revision_id == 1
    assert WorkflowBlock.objects.count() == 1
    assert list(
        WorkflowPageRevision.objects.order_by("pk").values_list("pk", flat=True)
    ) == [0, 1]


def test_checkpoint_races_at_one_name_without_new_revision(owner, monkeypatch):
    add_heading(owner)
    entrants = Barrier(2, timeout=5)
    lock = workflow._lock_state

    def lock_together(using):
        entrants.wait()
        return lock(using)

    monkeypatch.setattr(workflow, "_lock_state", lock_together)

    def label():
        return workflow.create_checkpoint(
            owner, expected_revision=1, name="Same checkpoint"
        )

    with ThreadPoolExecutor(max_workers=2) as workers:
        attempts = [workers.submit(on_separate_connection, label) for _ in range(2)]
        results = [attempt.result(timeout=10) for attempt in attempts]

    assert results[0][0] != results[1][0]
    assert sum(isinstance(result, ValidationError) for _, result in results) == 1
    assert (
        sum(isinstance(result, workflow.MutationResult) for _, result in results) == 1
    )
    assert WorkflowCheckpoint.objects.get().revision_id == 1
    assert WorkflowPageRevision.objects.count() == 2


def test_real_row_lock_wait_times_out_and_changes_nothing(owner):
    add_heading(owner)
    before = database_state()
    with ThreadPoolExecutor(max_workers=1) as workers:
        with transaction.atomic():
            state = WorkflowPageState.objects.select_for_update().get()
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                locker = cursor.fetchone()[0]
            started = monotonic()
            worker = workers.submit(
                on_separate_connection, lambda: add_heading(owner, 1)
            )
            pid, result = worker.result(timeout=7)
            elapsed = monotonic() - started
            assert pid != locker
            assert isinstance(result, workflow.WorkflowLockTimeout)
            assert 2.5 <= elapsed < 6
            assert state.current_revision_id == 1
    assert database_state() == before


def test_checkpoints_wait_for_restore_then_reject_stale_revision(owner, monkeypatch):
    add_heading(owner)
    restore_writing = Event()
    checkpoint_waiting = Event()
    release_restore = Event()
    append = workflow._append
    lock = workflow._lock_state

    def paused_append(*args, **kwargs):
        result = append(*args, **kwargs)
        restore_writing.set()
        assert release_restore.wait(8)
        return result

    def signal_checkpoint_lock(using):
        if restore_writing.is_set():
            checkpoint_waiting.set()
        return lock(using)

    monkeypatch.setattr(workflow, "_append", paused_append)
    monkeypatch.setattr(workflow, "_lock_state", signal_checkpoint_lock)
    with ThreadPoolExecutor(max_workers=2) as workers:
        restoration = workers.submit(
            on_separate_connection, lambda: restore(owner, 1, 0)
        )
        try:
            assert restore_writing.wait(5)
            checkpoint = workers.submit(
                on_separate_connection,
                lambda: workflow.create_checkpoint(
                    owner, expected_revision=1, name="Stale"
                ),
            )
            assert checkpoint_waiting.wait(5)
            assert WorkflowPageState.objects.get().current_revision_id == 1
        finally:
            release_restore.set()
        restore_pid, result = restoration.result(timeout=10)
        checkpoint_pid, conflict = checkpoint.result(timeout=10)
    assert restore_pid != checkpoint_pid
    assert result.revision == 2
    assert isinstance(conflict, workflow.WorkflowConflict)
    assert not WorkflowBlock.objects.exists()
    assert not WorkflowCheckpoint.objects.exists()
    assert WorkflowPageRevision.objects.count() == 3


@pytest.mark.parametrize("concurrent_change", ["write", "target"])
def test_restore_rechecks_expected_revision_and_target_after_unlocked_probe(
    owner, storage, monkeypatch, concurrent_change
):
    image = add_image(owner, storage)
    workflow.delete_block(owner, expected_revision=1, block_id=image.block_id)
    probe_started = Event()
    release_probe = Event()
    exists = storage.exists

    def blocking_probe(key):
        probe_started.set()
        assert release_probe.wait(5)
        return exists(key)

    monkeypatch.setattr(storage, "exists", blocking_probe)
    with ThreadPoolExecutor(max_workers=1) as workers:
        worker = workers.submit(
            on_separate_connection, lambda: restore(owner, 2, 1, storage)
        )
        try:
            assert probe_started.wait(5)
            if concurrent_change == "write":
                add_heading(owner, 2)
            else:
                historical = WorkflowPageRevision.objects.get(pk=1)
                _, blocks = workflow.decode_revision(historical)
                blocks[0].image_alt = "Out-of-band target rewrite"
                WorkflowPageRevision.objects.filter(pk=1).update(
                    **snapshot(blocks).revision_fields
                )
            before = database_state()
        finally:
            release_probe.set()
        _, error = worker.result(timeout=10)
    assert isinstance(
        error,
        workflow.WorkflowConflict
        if concurrent_change == "write"
        else WorkflowHistoryError,
    )
    assert database_state() == before
    assert storage.deleted == []


@pytest.mark.parametrize(
    "failure", ["missing", "authorization", "transport", "unexpected", "timeout"]
)
def test_failed_restore_probes_leave_live_and_history_untouched(
    owner, storage, monkeypatch, failure
):
    from . import workflow_restore_media

    image = add_image(owner, storage)
    workflow.delete_block(owner, expected_revision=1, block_id=image.block_id)
    before = database_state()
    release = Event()
    probed = Event()

    def failing_probe(key):
        probed.set()
        if failure == "timeout":
            release.wait(5)
            return True
        if failure == "missing":
            return False
        raise {
            "authorization": PermissionError,
            "transport": ConnectionError,
            "unexpected": RuntimeError,
        }[failure]("offline probe failure")

    monkeypatch.setattr(storage, "exists", failing_probe)
    if failure == "timeout":
        monkeypatch.setattr(workflow_restore_media, "RESTORE_PROBE_SECONDS", 0.1)
    started = monotonic()
    try:
        with pytest.raises(WorkflowImageStorageError):
            restore(owner, 2, 1, storage)
        if failure == "timeout":
            assert monotonic() - started < 1.5
    finally:
        release.set()
    assert probed.is_set()
    assert database_state() == before
    assert storage.deleted == []


def test_failed_restore_write_rolls_back_recreated_and_removed_rows(owner, monkeypatch):
    first = add_heading(owner)
    workflow.delete_block(owner, expected_revision=1, block_id=first.block_id)
    later = add_heading(owner, 2)
    before = database_state()

    def fail_save(*args, **kwargs):
        assert WorkflowBlock.objects.get().pk == first.block_id
        assert not WorkflowBlock.objects.filter(pk=later.block_id).exists()
        raise OperationalError("restore snapshot failed")

    monkeypatch.setattr(WorkflowPageRevision, "save", fail_save)
    with pytest.raises(OperationalError, match="restore snapshot failed"):
        restore(owner, 3, 1)
    assert database_state() == before


@pytest.mark.parametrize(
    "corruption", ["version", "foreign", "bad_hash", "duplicate", "missing_revision"]
)
def test_malformed_history_blocks_restore_and_orphan_reporting(
    owner, storage, monkeypatch, corruption
):
    image = add_image(owner, storage)
    workflow.delete_block(owner, expected_revision=1, block_id=image.block_id)
    historical = WorkflowPageRevision.objects.get(pk=1)
    payload = deepcopy(historical.payload)
    revisions = WorkflowPageRevision.objects.filter(pk=1)
    if corruption == "version":
        payload["version"] = True
    elif corruption == "foreign":
        payload["blocks"][0]["image_key"] = "profile_images/uploads/not-workflow.png"
    elif corruption == "duplicate":
        payload["blocks"].append(payload["blocks"][0])
    elif corruption == "missing_revision":
        revisions.delete()
    else:
        revisions.update(digest="0" * 64)
    if corruption != "missing_revision":
        revisions.update(payload=payload)

    before = database_state()
    with pytest.raises(WorkflowHistoryError):
        restore(owner, 2, 1, storage)
    monkeypatch.setattr(
        "home.management.commands.list_orphaned_workflow_uploads.workflow_image_storage",
        lambda: storage,
    )
    output = StringIO()
    with pytest.raises(CommandError, match="references safely"):
        call_command("list_orphaned_workflow_uploads", stdout=output)
    assert output.getvalue() == ""
    assert storage.listed == storage.probed == storage.deleted == []
    assert database_state() == before


def seed_retained_page(blocks, history):
    """Set up valid retained pages near large caps without hundreds of service calls."""
    WorkflowPageState.objects.all().delete()
    WorkflowPageRevision.objects.all().delete()
    WorkflowBlock.objects.bulk_create(blocks)
    pages = [snapshot([]), *history, snapshot(blocks)]
    WorkflowPageRevision.objects.bulk_create(
        [
            WorkflowPageRevision(
                number=number,
                action="change" if number else "baseline",
                summary="Synthetic history",
                **page.revision_fields,
            )
            for number, page in enumerate(pages)
        ]
    )
    WorkflowPageState.objects.create(current_revision_id=len(pages) - 1)
    return len(pages) - 1


def image_block(number, **fields):
    return WorkflowBlock(
        block_type="image",
        position=number,
        image_key=f"{WORKFLOW_IMAGE_PREFIX}test-{number}.png",
        **(IMAGE | fields),
    )


@pytest.fixture
def restricted_editors(django_user_model):
    permissions = Permission.objects.filter(content_type__app_label="home")
    adder = django_user_model.objects.create_user("synthetic-adder", is_staff=True)
    adder.user_permissions.add(permissions.get(codename="add_workflowblock"))
    changer = django_user_model.objects.create_user("synthetic-changer", is_staff=True)
    group = Group.objects.create(name="Workflow editors")
    group.permissions.add(permissions.get(codename="change_workflowblock"))
    changer.groups.add(group)
    return adder, changer


def seed_editor_capacity(*, revisions, keys=0):
    heading = WorkflowBlock(block_type="heading", position=100, **HEADING)
    images = [image_block(index) for index in range(keys)]
    history = [
        snapshot(images[start : start + 20]) for start in range(0, len(images), 20)
    ]
    for index in range(len(history), revisions - 2):
        earlier = deepcopy(heading)
        earlier.heading_text = f"Earlier heading {index}"
        history.append(snapshot([earlier]))
    current = seed_retained_page([heading, *images[:1]], history)
    assert current + 1 == revisions
    return current, heading


def test_shared_revision_reservation_counts_baseline_and_preserves_noops(
    owner,
    restricted_editors,
    storage,
):
    adder, changer = restricted_editors
    current, heading = seed_editor_capacity(revisions=159)
    with pytest.raises(PermissionDenied):
        workflow.change_block(
            adder, expected_revision=current, block_id=heading.pk, fields={}
        )
    with pytest.raises(PermissionDenied):
        add_heading(changer, current)

    last = workflow.change_block(
        changer,
        expected_revision=current,
        block_id=heading.pk,
        fields={"heading_text": "Last editor revision"},
    )
    assert last.revision == 159
    assert "retained revisions: 160/160" in last.warnings
    assert WorkflowPageRevision.objects.get(number=159).actor == changer

    for revision in (159, 160):
        before = database_state()
        assert not workflow.reorder_blocks(
            changer,
            expected_revision=revision,
            positions={heading.pk: heading.position},
        ).changed
        for edit in (
            lambda: add_heading(adder, revision),
            lambda: add_image(adder, storage, revision),
            lambda: workflow.reorder_blocks(
                changer, expected_revision=revision, positions={heading.pk: 50}
            ),
        ):
            with pytest.raises(
                ValidationError, match="160 retained Workflow revisions"
            ):
                edit()
        assert database_state() == before
        assert storage.objects == {}
        if revision == 159:
            assert add_heading(owner, revision).revision == 160
    assert WorkflowPageRevision.objects.count() == 161


def test_shared_image_reservation_preserves_non_increasing_edits_and_owner_headroom(
    owner,
    restricted_editors,
    storage,
):
    adder, changer = restricted_editors
    current, _ = seed_editor_capacity(revisions=10, keys=79)
    last = add_image(adder, storage, current)
    assert "retained image keys: 80/80" in last.warnings
    image = WorkflowBlock.objects.get(pk=last.block_id)
    original_objects = storage.objects.copy()

    def replace(actor, revision):
        return workflow.change_block(
            actor,
            expected_revision=revision,
            block_id=image.pk,
            fields={},
            upload=upload(),
            storage=storage,
        )

    for at_cap in (True, False):
        current = WorkflowPageState.objects.get().current_revision_id
        before = database_state()
        before_objects = storage.objects.copy()
        for edit in (
            lambda: replace(changer, current),
            lambda: add_image(adder, storage, current),
        ):
            with pytest.raises(
                ValidationError, match="80 retained Workflow image keys"
            ):
                edit()
        assert database_state() == before
        assert storage.objects == before_objects
        copy_edit = workflow.change_block(
            changer,
            expected_revision=current,
            block_id=image.pk,
            fields={"image_caption": f"Copy edit at {current}"},
        )
        assert copy_edit.changed
        if at_cap:
            assert replace(owner, copy_edit.revision).changed

    assert len(storage.objects) == 2 and storage.deleted == []
    assert all(storage.objects[key] == data for key, data in original_objects.items())
    assert len(workflow.retained_history("default")[1]) == 81


@pytest.mark.parametrize(
    ("revisions", "keys", "error"),
    [
        (160, 0, "workflow_editor_revision_limit"),
        (10, 80, "workflow_editor_image_limit"),
    ],
)
@pytest.mark.parametrize("when", ["before_preflight", "after_staging"])
def test_upload_capacity_uses_fresh_role_before_staging_and_under_lock(
    owner,
    storage,
    monkeypatch,
    revisions,
    keys,
    error,
    when,
):
    current, _ = seed_editor_capacity(revisions=revisions, keys=keys)
    owner.is_staff = True
    owner.save(update_fields=["is_staff"])
    owner.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="home", codename="add_workflowblock"
        )
    )
    before = database_state()
    writes = []
    save = storage.save

    def demote():
        type(owner).objects.filter(pk=owner.pk).update(is_superuser=False)

    def record_save(key, content, *, max_length):
        staged = save(key, content, max_length=max_length)
        writes.append(staged)
        demote()
        return staged

    monkeypatch.setattr(storage, "save", record_save)
    if when == "before_preflight":
        demote()
    with pytest.raises(ValidationError) as failure:
        add_image(owner, storage, current)
    assert failure.value.code == error
    assert len(writes) == (1 if when == "after_staging" else 0)
    assert storage.deleted == writes and storage.objects == {}
    assert database_state() == before


@pytest.mark.parametrize(
    ("revisions", "keys", "message"),
    [
        (159, 1, "160 retained Workflow revisions"),
        (10, 79, "80 retained Workflow image keys"),
    ],
)
def test_concurrent_uploads_share_last_editor_slot_and_only_loser_is_compensated(
    restricted_editors,
    storage,
    monkeypatch,
    revisions,
    keys,
    message,
):
    adder, changer = restricted_editors
    current, _ = seed_editor_capacity(revisions=revisions, keys=keys)
    live = WorkflowBlock.objects.get(block_type="image")
    storage.objects[live.image_key] = b"previous image bytes"
    historical = storage.objects.copy()
    barrier = Barrier(2, timeout=10)
    save = storage.save

    def pause_after_stage(key, content, *, max_length):
        staged = save(key, content, max_length=max_length)
        barrier.wait()
        return staged

    def replace():
        return workflow.change_block(
            changer,
            expected_revision=current,
            block_id=live.pk,
            fields={},
            upload=upload(),
            storage=storage,
        )

    with monkeypatch.context() as patch:
        patch.setattr(storage, "save", pause_after_stage)
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [
                pool.submit(
                    on_separate_connection, lambda: add_image(adder, storage, current)
                ),
                pool.submit(on_separate_connection, replace),
            ]
            (first_pid, first), (second_pid, second) = [
                call.result(timeout=20) for call in calls
            ]
    assert first_pid != second_pid
    (winner,) = [
        result
        for result in (first, second)
        if isinstance(result, workflow.MutationResult)
    ]
    (loser,) = [
        result
        for result in (first, second)
        if isinstance(result, workflow.WorkflowConflict)
    ]
    assert str(winner.revision) in str(loser)
    assert WorkflowPageRevision.objects.count() == revisions + 1
    assert winner.revision == current + 1
    assert WorkflowPageRevision.objects.get(number=winner.revision).actor in (
        adder,
        changer,
    )
    committed = WorkflowBlock.objects.get(pk=winner.block_id)
    assert (storage.objects.keys() - historical.keys()) == {committed.image_key}
    assert all(storage.objects[key] == value for key, value in historical.items())
    (deleted,) = storage.deleted
    assert deleted not in workflow.retained_history("default")[1]

    before = database_state()
    with pytest.raises(ValidationError, match=message):
        add_image(adder, storage, winner.revision)
    assert database_state() == before
    assert storage.deleted == [deleted]
    assert (storage.objects.keys() - historical.keys()) == {committed.image_key}


def test_hidden_blocks_and_images_count_at_limits_and_copy_edits_still_work(
    owner, storage
):
    images = [image_block(number, is_visible=False) for number in range(20)]
    headings = [
        WorkflowBlock(
            block_type="heading", position=number, is_visible=False, **HEADING
        )
        for number in range(79)
    ]
    current = seed_retained_page(images + headings, [])
    filled = add_heading(owner, current, is_visible=False)
    assert "blocks: 100/100" in filled.warnings and "images: 20/20" in filled.warnings
    before = database_state()
    with pytest.raises(ValidationError, match="blocks exceeds"):
        add_heading(owner, filled.revision)
    assert database_state() == before

    deleted = workflow.delete_block(
        owner, expected_revision=filled.revision, block_id=filled.block_id
    )
    before = database_state()
    with pytest.raises(ValidationError, match="images exceeds"):
        add_image(owner, storage, deleted.revision)
    assert storage.objects == {}
    assert database_state() == before
    changed = workflow.change_block(
        owner,
        expected_revision=deleted.revision,
        block_id=images[0].pk,
        fields={"image_caption": "New caption"},
    )
    assert changed.changed and changed.revision == deleted.revision + 1


def test_markdown_utf8_value_and_aggregate_caps_include_hidden_companion(
    owner, storage
):
    def body(size):
        return "é" * (size // 2) + "x" * (size % 2)

    one = workflow.add_block(
        owner,
        expected_revision=0,
        block_type="markdown",
        fields={"body_markdown": body(102_400), "is_visible": False},
    )
    assert "Markdown value bytes: 102400/102400" in one.warnings
    before = database_state()
    with pytest.raises(ValidationError, match="100 KiB"):
        workflow.change_block(
            owner,
            expected_revision=one.revision,
            block_id=one.block_id,
            fields={"body_markdown": body(102_401)},
        )
    assert database_state() == before
    two = add_image(
        owner,
        storage,
        one.revision,
        image_layout="paired",
        body_markdown=body(102_400),
        is_visible=False,
    )
    remaining = 256 * 1024 - 2 * 102_400
    three = workflow.add_block(
        owner,
        expected_revision=two.revision,
        block_type="markdown",
        fields={"body_markdown": body(remaining)},
    )
    assert "page Markdown bytes: 262144/262144" in three.warnings
    assert WorkflowPageRevision.objects.get(pk=three.revision).markdown_bytes == 262_144
    before = database_state()
    with pytest.raises(ValidationError, match="page Markdown bytes"):
        workflow.change_block(
            owner,
            expected_revision=three.revision,
            block_id=three.block_id,
            fields={"body_markdown": body(remaining + 1)},
        )
    assert database_state() == before
    assert workflow.change_block(
        owner,
        expected_revision=three.revision,
        block_id=two.block_id,
        fields={"image_alt": "Edited at the aggregate cap"},
    ).changed


def test_retained_key_ceiling_protects_history_and_checks_before_staging(
    owner, storage
):
    history = [
        snapshot([image_block(index) for index in range(start, start + 20)])
        for start in range(0, 100, 20)
    ]
    live = image_block(0)
    current = seed_retained_page([live], history)
    before = database_state()
    with pytest.raises(ValidationError, match="retained Workflow image key limit"):
        workflow.change_block(
            owner,
            expected_revision=current,
            block_id=live.pk,
            fields={},
            upload=upload(),
            storage=storage,
        )
    assert storage.objects == {}
    assert database_state() == before
    result = workflow.change_block(
        owner, expected_revision=current, block_id=live.pk, fields={"is_visible": False}
    )
    assert "retained image keys: 100/100" in result.warnings
    removal = workflow.delete_block(
        owner, expected_revision=result.revision, block_id=live.pk
    )
    assert "retained image keys: 100/100" in removal.warnings
    with pytest.raises(ValidationError, match="retained Workflow image key limit"):
        add_image(owner, storage, removal.revision)


def test_owner_can_restore_and_undo_above_revision_ceiling_and_history_pages_are_bounded(
    owner,
):
    heading = WorkflowBlock(block_type="heading", position=10, **HEADING)
    history = [
        snapshot(
            [
                WorkflowBlock(
                    id=heading.pk,
                    created_at=heading.created_at,
                    block_type="heading",
                    position=10,
                    heading_level=2,
                    heading_text=f"Earlier heading {index}",
                )
            ]
        )
        for index in range(197)
    ]
    current = seed_retained_page([heading], history)
    assert current == 198
    at_cap = workflow.change_block(
        owner,
        expected_revision=current,
        block_id=heading.pk,
        fields={"heading_text": "At cap"},
    )
    assert at_cap.revision == 199 and "retained revisions: 200/200" in at_cap.warnings
    before = database_state()
    with pytest.raises(ValidationError, match="revision history limit"):
        add_heading(owner, 199)
    assert database_state() == before

    restored = restore(owner, 199, 198)
    assert (
        restored.revision == 200 and "retained revisions: 201/200" in restored.warnings
    )
    assert WorkflowBlock.objects.get().heading_text == "Methods"
    assert restore(owner, 200, 199).revision == 201
    assert WorkflowBlock.objects.get().heading_text == "At cap"
    with pytest.raises(ValidationError, match="revision history limit"):
        workflow.delete_block(owner, expected_revision=201, block_id=heading.pk)
    assert WorkflowPageRevision.objects.count() == 202
    first = workflow.workflow_history(owner)
    second = workflow.workflow_history(owner, page_number=2)
    assert len(first) == len(second) == 25
    assert [first[0].number, first[-1].number, second[0].number] == [201, 177, 176]


def test_checkpoint_name_and_count_caps_preserve_revision_and_updated_at(owner):
    add_heading(owner)
    WorkflowCheckpoint.objects.bulk_create(
        [
            WorkflowCheckpoint(
                name=f"Checkpoint {i}",
                revision_id=1,
                actor=owner,
                actor_username=owner.username,
            )
            for i in range(79)
        ]
    )
    updated = WorkflowPageState.objects.get().content_updated_at
    result = workflow.create_checkpoint(owner, expected_revision=1, name="界" * 100)
    assert "named checkpoints: 80/100" in result.warnings
    for label in ("界" * 101, " ", "界" * 100):
        with pytest.raises(ValidationError):
            workflow.create_checkpoint(owner, expected_revision=1, name=label)
    for index in range(80, 100):
        workflow.create_checkpoint(
            owner, expected_revision=1, name=f"Checkpoint {index}"
        )
    with pytest.raises(ValidationError, match="checkpoint limit"):
        workflow.create_checkpoint(owner, expected_revision=1, name="Overflow")
    assert WorkflowCheckpoint.objects.count() == 100
    assert WorkflowPageRevision.objects.count() == 2
    assert WorkflowPageState.objects.get().content_updated_at == updated


def test_orphan_report_scopes_listing_and_protects_live_hidden_history_and_drift_keys(
    owner, storage, monkeypatch
):
    original = add_image(owner, storage)
    historical_key = WorkflowBlock.objects.get(pk=original.block_id).image_key
    workflow.delete_block(owner, expected_revision=1, block_id=original.block_id)
    add_image(owner, storage, 2, is_visible=False)
    add_image(owner, storage, 3)
    drift_key = f"{WORKFLOW_IMAGE_PREFIX}unsnapshotted.png"
    image = image_block(99, is_visible=False)
    image.image_key = drift_key
    image.save()
    storage.objects[drift_key] = b"live unsnapshotted bytes"
    orphan = f"{WORKFLOW_IMAGE_PREFIX}orphan.png"
    storage.objects[orphan] = b"orphan bytes"
    filenames = [key.removeprefix(WORKFLOW_IMAGE_PREFIX) for key in storage.objects]

    def listing(directory):
        storage.listed.append(directory)
        return ["nested"], filenames + [
            historical_key,
            "../foreign.png",
            "/foreign.png",
            "nested/f.png",
        ]

    monkeypatch.setattr(storage, "listdir", listing)
    monkeypatch.setattr(
        "home.management.commands.list_orphaned_workflow_uploads.workflow_image_storage",
        lambda: storage,
    )
    output, notices = StringIO(), StringIO()
    before = database_state()
    call_command("list_orphaned_workflow_uploads", stdout=output, stderr=notices)
    assert output.getvalue().splitlines() == [orphan]
    assert "Pause and drain editorial writes" in notices.getvalue()
    assert storage.listed == [WORKFLOW_IMAGE_PREFIX.rstrip("/")]
    assert storage.deleted == storage.probed == []
    assert database_state() == before

    def fail_listing(directory):
        raise PermissionError("offline")

    monkeypatch.setattr(storage, "listdir", fail_listing)
    output = StringIO()
    with pytest.raises(CommandError, match="Could not list"):
        call_command("list_orphaned_workflow_uploads", stdout=output)
    assert output.getvalue() == ""

    monkeypatch.setattr(storage, "listdir", lambda directory: ([], "ambiguous.png"))
    with pytest.raises(CommandError, match="Could not read"):
        call_command("list_orphaned_workflow_uploads", stdout=output)
    assert output.getvalue() == ""


WORKFLOW_BLOCK_MIGRATION = ("home", "0022_workflowblock")
WORKFLOW_HISTORY_MIGRATION = ("home", "0023_workflow_page_history")
NONEMPTY_WORKFLOW_ERROR = "requires an empty WorkflowBlock table"


def assert_history_migration_unapplied():
    applied = MigrationRecorder(connection).applied_migrations()
    assert WORKFLOW_BLOCK_MIGRATION in applied
    assert WORKFLOW_HISTORY_MIGRATION not in applied
    tables = set(connection.introspection.table_names())
    assert WorkflowBlock._meta.db_table in tables
    assert tables.isdisjoint(
        model._meta.db_table
        for model in (WorkflowPageRevision, WorkflowCheckpoint, WorkflowPageState)
    )


def restore_latest_schema():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def test_empty_workflow_migration_seeds_revision_zero_and_enables_first_write(owner):
    try:
        MigrationExecutor(connection).migrate([WORKFLOW_BLOCK_MIGRATION])
        assert not WorkflowBlock.objects.exists()
        MigrationExecutor(connection).migrate([WORKFLOW_HISTORY_MIGRATION])
        state = WorkflowPageState.objects.get()
        assert state.current_revision_id == 0 and state.content_updated_at is None
        assert state.current_revision.payload == {"version": 1, "blocks": []}
        assert state.current_revision.digest == snapshot([]).digest
        assert WorkflowPageRevision.objects.count() == 1
        assert workflow.current_workflow_revision(owner) == 0

        restore_latest_schema()
        mutation = add_heading(owner, revision=0)
        assert mutation.revision == 1
        assert WorkflowBlock.objects.get().pk == mutation.block_id
        assert WorkflowPageState.objects.get().current_revision_id == 1
        assert (
            WorkflowPageRevision.objects.get(number=1).payload
            == snapshot(WorkflowBlock.objects.all()).payload
        )
    finally:
        restore_latest_schema()


@pytest.mark.parametrize("is_visible", [True, False], ids=["visible", "hidden-only"])
def test_populated_workflow_migration_rolls_back_and_can_retry_when_empty(is_visible):
    block = None
    try:
        executor = MigrationExecutor(connection)
        executor.migrate([WORKFLOW_BLOCK_MIGRATION])
        before_apps = executor.loader.project_state([WORKFLOW_BLOCK_MIGRATION]).apps
        historical_block = before_apps.get_model("home", "WorkflowBlock")
        block = historical_block.objects.create(
            block_type="image",
            position=10,
            is_visible=is_visible,
            image_key=f"{WORKFLOW_IMAGE_PREFIX}synthetic-before-migration.png",
            **IMAGE,
        )
        before = list(historical_block.objects.values())

        with pytest.raises(RuntimeError, match=NONEMPTY_WORKFLOW_ERROR) as error:
            MigrationExecutor(connection).migrate([WORKFLOW_HISTORY_MIGRATION])
        assert "Preserve the existing rows and media" in str(error.value)
        assert "separately reviewed recovery decision" in str(error.value)
        assert_history_migration_unapplied()
        assert list(historical_block.objects.values()) == before

        # Prepare an empty synthetic table explicitly before retrying.
        historical_block.objects.filter(pk=block.pk).delete()
        MigrationExecutor(connection).migrate([WORKFLOW_HISTORY_MIGRATION])
        assert WorkflowPageState.objects.get().current_revision_id == 0
        assert WorkflowPageRevision.objects.get().payload == snapshot([]).payload
    finally:
        if block is not None:
            WorkflowBlock.objects.filter(pk=block.pk).delete()
        restore_latest_schema()


def test_workflow_migration_reversal_preserves_live_rows_and_reapply_rejects_them(
    owner,
):
    block_id = None
    try:
        executor = MigrationExecutor(connection)
        before_apps = executor.loader.project_state([WORKFLOW_BLOCK_MIGRATION]).apps
        historical_block = before_apps.get_model("home", "WorkflowBlock")
        block_id = add_heading(owner, is_visible=False).block_id
        workflow.create_checkpoint(owner, expected_revision=1, name="Before reversal")
        before = list(historical_block.objects.values())

        MigrationExecutor(connection).migrate([WORKFLOW_BLOCK_MIGRATION])
        assert_history_migration_unapplied()
        assert list(historical_block.objects.values()) == before

        with pytest.raises(RuntimeError, match=NONEMPTY_WORKFLOW_ERROR):
            MigrationExecutor(connection).migrate([WORKFLOW_HISTORY_MIGRATION])
        assert_history_migration_unapplied()
        assert list(historical_block.objects.values()) == before
    finally:
        if block_id is not None:
            WorkflowBlock.objects.filter(pk=block_id).delete()
        restore_latest_schema()


def test_invalid_replacement_does_not_scan_history_or_stage(
    owner, storage, monkeypatch
):
    image = add_image(owner, storage)
    before = database_state()
    original_objects = storage.objects.copy()

    def unexpected(*args, **kwargs):
        pytest.fail("Invalid proposals must not scan history or stage uploads.")

    monkeypatch.setattr(workflow, "retained_history", unexpected)
    monkeypatch.setattr(workflow, "stage_workflow_image", unexpected)
    with pytest.raises(ValidationError):
        workflow.change_block(
            owner,
            expected_revision=1,
            block_id=image.block_id,
            fields={"image_alt": ""},
            upload=upload(),
            storage=storage,
        )
    assert database_state() == before
    assert storage.objects == original_objects


def test_upload_preflight_rechecks_revision_after_history_scan(
    owner, storage, monkeypatch
):
    image = add_image(owner, storage)
    original_objects = storage.objects.copy()
    scan = workflow.retained_history
    scanning = False

    def scan_then_change(using):
        nonlocal scanning
        result = scan(using)
        if not scanning:
            scanning = True
            with ThreadPoolExecutor(max_workers=1) as pool:
                _, changed = pool.submit(
                    on_separate_connection,
                    lambda: workflow.change_block(
                        owner,
                        expected_revision=1,
                        block_id=image.block_id,
                        fields={"image_alt": "Winner"},
                    ),
                ).result(timeout=10)
            assert changed.revision == 2
        return result

    def unexpected_stage(*args, **kwargs):
        pytest.fail("A stale upload must not be staged.")

    monkeypatch.setattr(workflow, "retained_history", scan_then_change)
    monkeypatch.setattr(workflow, "stage_workflow_image", unexpected_stage)
    with pytest.raises(
        workflow.WorkflowConflict, match="Expected Workflow revision 1, found 2"
    ):
        workflow.change_block(
            owner,
            expected_revision=1,
            block_id=image.block_id,
            fields={"image_alt": "Draft"},
            upload=upload(),
            storage=storage,
        )
    assert WorkflowBlock.objects.get().image_alt == "Winner"
    assert WorkflowPageState.objects.get().current_revision_id == 2
    assert WorkflowPageRevision.objects.count() == 3
    assert storage.objects == original_objects
    assert storage.deleted == []
