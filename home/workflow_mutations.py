"""Guarded writes for the shared Workflow page and its recovery history."""

from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from time import monotonic
from uuid import UUID, uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.core.validators import ProhibitNullCharactersValidator
from django.db import (
    DEFAULT_DB_ALIAS,
    DatabaseError,
    IntegrityError,
    connections,
    transaction,
)
from django.db.models import Func, JSONField, Sum, Value
from django.db.models.expressions import RawSQL

from .markdown import MAX_MARKDOWN_BYTES
from .models import (
    WORKFLOW_CHECKPOINT_NAME_MAX,
    WORKFLOW_IMAGE_PREFIX,
    WorkflowBlock,
    WorkflowCheckpoint,
    WorkflowPageRevision,
    WorkflowPageState,
)
from .workflow_images import stage_workflow_image
from .workflow_restore_media import verify_workflow_images
from .workflow_snapshots import (
    CONTENT_FIELDS,
    EDITABLE_FIELDS,
    HISTORY_PAGE_SIZE,
    MAX_BLOCKS,
    MAX_CHECKPOINTS,
    MAX_IMAGES,
    MAX_PAGE_MARKDOWN_BYTES,
    MAX_RETAINED_IMAGES,
    MAX_REVISIONS,
    PageSnapshot,
    WorkflowHistoryError,
    decode_revision,
    retained_history,
    snapshot,
    validate_block,
)

LOCK_TIMEOUT_MS = 3000
RESTRICTED_MAX_REVISIONS = 160
RESTRICTED_MAX_RETAINED_IMAGES = 80
Action = WorkflowPageRevision.Action
EDITOR_PERMISSIONS = {
    Action.ADD: ("add",),
    Action.CHANGE: ("change",),
    Action.REORDER: ("change",),
}


class WorkflowConflict(RuntimeError):
    """The submitted revision is stale. Reload the page before retrying."""


class WorkflowLockTimeout(WorkflowConflict):
    """The Workflow page could not be locked before the deadline."""


class WorkflowDriftError(WorkflowHistoryError):
    """The current live Workflow page does not match the recorded revision."""


@dataclass(frozen=True)
class MutationResult:
    revision: int
    changed: bool
    warnings: tuple[str, ...]
    block_id: UUID | None = None
    checkpoint_id: int | None = None


@dataclass
class _LockedPage:
    state: WorkflowPageState
    actor: object
    blocks: dict[UUID, WorkflowBlock]
    snapshot: PageSnapshot
    revision_count: int
    retained_keys: set[str]
    checkpoint_count: int


def _require_owner(actor):
    if not (
        isinstance(actor, get_user_model())
        and actor.pk is not None
        and actor.is_active
        and actor.is_superuser
    ):
        raise PermissionDenied("Only the active owner can manage Workflow content.")


def _require_actor(actor, editor_permissions=()):
    if (
        editor_permissions
        and isinstance(actor, get_user_model())
        and actor.pk is not None
    ):
        if actor.is_active and actor.is_staff and any(
            actor.has_perm(f"home.{permission}_workflowblock")
            for permission in editor_permissions
        ):
            return
    _require_owner(actor)


def _current_actor(actor, using, editor_permissions=()):
    current = get_user_model()._default_manager.using(using).filter(pk=actor.pk).first()
    _require_actor(current, editor_permissions)
    return current


def _revision_number(number):
    if type(number) is not int or not 0 <= number <= 2**63 - 1:
        raise ValidationError("Supply a valid Workflow revision number.")
    return number


def _begin(actor, expected_revision, using, editor_permissions=()):
    _require_actor(actor, editor_permissions)
    _revision_number(expected_revision)
    connection = connections[using]
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError(
            "Run Workflow writes outside any existing database transaction."
        )
    if connection.vendor != "postgresql":
        raise RuntimeError("Workflow writes require PostgreSQL.")
    _current_actor(actor, using, editor_permissions)


def _baseline():
    return WorkflowPageRevision(
        number=0,
        action=Action.BASELINE,
        summary="Empty Workflow page",
        **snapshot([]).revision_fields,
    )


def _lock_state(using):
    connection = connections[using]
    states = WorkflowPageState.objects.using(using)
    revisions = WorkflowPageRevision.objects.using(using)
    locked = states.select_for_update().filter(pk=1)
    deadline = monotonic() + LOCK_TIMEOUT_MS / 1000

    def set_remaining_timeout():
        remaining_ms = int((deadline - monotonic()) * 1000)
        if remaining_ms <= 0:
            raise WorkflowLockTimeout("Timed out acquiring the Workflow page lock.")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('statement_timeout', %s, true), "
                "set_config('lock_timeout', %s, true)",
                [str(remaining_ms), str(remaining_ms)],
            )

    try:
        with connection.cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            statement_timeout = cursor.fetchone()[0]
        set_remaining_timeout()
        state = locked.first()
        if state is None:
            set_remaining_timeout()
            has_history = revisions.exists()
            has_blocks = False
            if not has_history:
                set_remaining_timeout()
                has_blocks = WorkflowBlock.objects.using(using).exists()
            if has_history or has_blocks:
                # Another request may have initialized and committed since the first read.
                set_remaining_timeout()
                state = locked.first()
                if state is None:
                    raise WorkflowDriftError(
                        "Workflow state is missing for existing content or history."
                    )
            else:
                # Both rows are committed together; competing first writers wait on the
                # unique baseline insert and then lock the same state row.
                set_remaining_timeout()
                revisions.bulk_create([_baseline()], ignore_conflicts=True)
                set_remaining_timeout()
                states.bulk_create(
                    [WorkflowPageState(pk=1, current_revision_id=0)],
                    ignore_conflicts=True,
                )
                set_remaining_timeout()
                state = locked.get()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('statement_timeout', %s, true), "
                "set_config('lock_timeout', %s, true)",
                [statement_timeout, str(LOCK_TIMEOUT_MS)],
            )
        return state
    except DatabaseError as error:
        if getattr(error.__cause__, "pgcode", None) in {"55P03", "57014"}:
            raise WorkflowLockTimeout(
                "Timed out acquiring the Workflow page lock."
            ) from error
        raise


def _check_expected(actual, expected):
    if actual != expected:
        raise WorkflowConflict(
            f"Expected Workflow revision {expected}, found {actual}."
        )


@contextmanager
def _locked_page(actor, expected_revision, using, editor_permissions=()):
    try:
        with transaction.atomic(using=using, durable=True):
            state = _lock_state(using)
            actor = _current_actor(actor, using, editor_permissions)
            _check_expected(state.current_revision_id, expected_revision)
            blocks = {
                block.pk: block
                for block in WorkflowBlock.objects.using(using).select_for_update()
            }
            live = snapshot(blocks.values())
            revision_count, retained_keys = retained_history(using)
            latest = state.current_revision
            if (
                revision_count != latest.number + 1
                or latest.digest != live.digest
                or latest.payload != live.payload
            ):
                raise WorkflowDriftError(
                    "Live Workflow content differs from its latest snapshot."
                )
            checkpoint_count = WorkflowCheckpoint.objects.using(using).count()
            yield _LockedPage(
                state,
                actor,
                blocks,
                live,
                revision_count,
                retained_keys,
                checkpoint_count,
            )
    except DatabaseError as error:
        if getattr(error.__cause__, "pgcode", None) == "55P03":
            raise WorkflowLockTimeout(
                "Timed out waiting for a Workflow database lock."
            ) from error
        raise


def _actor_fields(actor):
    return {"actor": actor, "actor_username": actor.get_username()}


def _limit_values(
    blocks,
    images,
    largest_value,
    markdown_bytes,
    revision_count,
    retained_count,
    checkpoint_count,
    *,
    restricted=False,
):
    return (
        ("blocks", blocks, MAX_BLOCKS),
        ("images", images, MAX_IMAGES),
        ("Markdown value bytes", largest_value, MAX_MARKDOWN_BYTES),
        ("page Markdown bytes", markdown_bytes, MAX_PAGE_MARKDOWN_BYTES),
        (
            "retained revisions",
            revision_count,
            RESTRICTED_MAX_REVISIONS if restricted else MAX_REVISIONS,
        ),
        (
            "retained image keys",
            retained_count,
            RESTRICTED_MAX_RETAINED_IMAGES if restricted else MAX_RETAINED_IMAGES,
        ),
        ("named checkpoints", checkpoint_count, MAX_CHECKPOINTS),
    )


def _warnings(page, revision_count, retained_count, checkpoint_count, *, actor):
    return tuple(
        f"{label}: {count}/{limit}"
        for label, count, limit in _limit_values(
            page.block_count,
            page.image_count,
            page.largest_value,
            page.markdown_bytes,
            revision_count,
            retained_count,
            checkpoint_count,
            restricted=not actor.is_superuser,
        )
        if count * 5 >= limit * 4
    )


def _check_content_limits(before, after, *, restoring=False):
    limits = (
        ("blocks", before.block_count, after.block_count, MAX_BLOCKS),
        ("images", before.image_count, after.image_count, MAX_IMAGES),
        (
            "page Markdown bytes",
            before.markdown_bytes,
            after.markdown_bytes,
            MAX_PAGE_MARKDOWN_BYTES,
        ),
    )
    for label, previous, proposed, limit in limits:
        if proposed > limit and (restoring or proposed > previous):
            raise ValidationError(f"Workflow {label} exceeds the limit of {limit}.")


def _check_history_limits(
    revision_count, retained_keys, after, *, actor, restoring=False
):
    retained_count = len(retained_keys | after.image_keys)
    if not actor.is_superuser:
        if revision_count >= RESTRICTED_MAX_REVISIONS:
            raise ValidationError(
                f"Restricted editors share a limit of {RESTRICTED_MAX_REVISIONS} retained "
                "Workflow revisions. Ask the owner to make the change if capacity remains.",
                code="workflow_editor_revision_limit",
            )
        if retained_count > max(RESTRICTED_MAX_RETAINED_IMAGES, len(retained_keys)):
            raise ValidationError(
                f"Restricted editors share a limit of {RESTRICTED_MAX_RETAINED_IMAGES} "
                "retained Workflow image keys. Save without a new upload or ask the owner "
                "to upload the image if capacity remains.",
                code="workflow_editor_image_limit",
            )
    if revision_count >= MAX_REVISIONS and not restoring:
        raise ValidationError("The Workflow revision history limit has been reached.")
    if retained_count > MAX_RETAINED_IMAGES and (
        restoring or retained_count > len(retained_keys)
    ):
        raise ValidationError("The retained Workflow image key limit has been reached.")
    return retained_count


def _apply_page(before, after, using):
    """Write the validated differences while preserving existing row identities."""
    blocks = WorkflowBlock.objects.using(using)
    removed = before.keys() - after.keys()
    if removed:
        blocks.filter(pk__in=removed).delete()
    additions = [block for pk, block in after.items() if pk not in before]
    updates = [
        block
        for pk, block in after.items()
        if pk in before
        and any(
            getattr(before[pk], field) != getattr(block, field)
            for field in CONTENT_FIELDS
        )
    ]
    if additions:
        blocks.bulk_create(additions)
    if updates:
        blocks.bulk_update(updates, ("image_key", *EDITABLE_FIELDS))


def _append(page, proposed, action, summary, using, *, block_id=None):
    after = snapshot(proposed.values())
    current = page.state.current_revision_id
    if after.payload == page.snapshot.payload:
        return MutationResult(
            current,
            False,
            _warnings(
                after,
                page.revision_count,
                len(page.retained_keys),
                page.checkpoint_count,
                actor=page.actor,
            ),
            block_id=block_id,
        )
    restoring = action == Action.RESTORE
    _check_content_limits(page.snapshot, after, restoring=restoring)
    retained_count = _check_history_limits(
        page.revision_count, page.retained_keys, after,
        actor=page.actor, restoring=restoring,
    )
    _apply_page(page.blocks, proposed, using)
    revision = WorkflowPageRevision.objects.using(using).create(
        number=current + 1,
        action=action,
        summary=summary,
        **_actor_fields(page.actor),
        **after.revision_fields,
    )
    page.state.current_revision = revision
    page.state.content_updated_at = revision.created_at
    page.state.save(
        using=using, update_fields=["current_revision", "content_updated_at"]
    )
    return MutationResult(
        revision.number,
        True,
        _warnings(
            after, page.revision_count + 1, retained_count, page.checkpoint_count,
            actor=page.actor,
        ),
        block_id=block_id,
    )


def _compensate(staged, using):
    try:
        live_reference = (
            WorkflowBlock.objects.using(using).filter(image_key=staged.key).exists()
        )
        _, historical_keys = retained_history(using)
    except Exception:
        staged.retain_if_uncertain()
        return
    if live_reference or staged.key in historical_keys:
        staged.retain_if_uncertain()
    else:
        staged.discard_after_failure()


def _edit(
    actor,
    expected_revision,
    using,
    action,
    summary,
    propose,
    *,
    block_id=None,
    upload=None,
    storage=None,
):
    permissions = EDITOR_PERMISSIONS.get(action, ())
    _begin(actor, expected_revision, using, permissions)
    staged = None
    if upload is not None:
        _check_expected(_observed_revision(using), expected_revision)
        live = {block.pk: block for block in WorkflowBlock.objects.using(using)}
        # If another writer deleted the block between the reads, report a stale
        # submission before trying to validate a proposal against the new page.
        _check_expected(_observed_revision(using), expected_revision)
        # Check the proposed input and capacity with a placeholder for one fresh key.
        placeholder = f"{WORKFLOW_IMAGE_PREFIX}{uuid4().hex}.png"
        predicted = snapshot(propose(live, placeholder).values())
        _check_content_limits(snapshot(live.values()), predicted)
        count, retained_keys = retained_history(using)
        _check_expected(_observed_revision(using), expected_revision)
        current_actor = _current_actor(actor, using, permissions)
        _check_history_limits(max(count, 1), retained_keys, predicted, actor=current_actor)
        staged = stage_workflow_image(upload, using=using, storage=storage)

    committing = False
    try:
        with _locked_page(actor, expected_revision, using, permissions) as page:
            proposed = propose(page.blocks, staged.key if staged else None)
            result = _append(page, proposed, action, summary, using, block_id=block_id)
            committing = True
    except BaseException as error:
        if staged:
            # A PostgreSQL integrity failure is an explicit rejection. A lost
            # connection during COMMIT may mean the server committed successfully.
            database_error = (
                error.__cause__
                if isinstance(error, WorkflowLockTimeout) and error.__cause__ is not None
                else error
            )
            sqlstate = getattr(database_error.__cause__, "pgcode", None)
            rejected = sqlstate in {"40001", "40P01", "55P03"} or bool(
                isinstance(database_error, IntegrityError)
                and sqlstate
                and sqlstate.startswith("23")
            )
            if committing and not rejected:
                staged.retain_if_uncertain()
            else:
                _compensate(staged, using)
        raise
    if staged and not result.changed:
        _compensate(staged, using)
    return result


def _block_id(value):
    try:
        return value if isinstance(value, UUID) else UUID(value)
    except (ValueError, AttributeError, TypeError) as error:
        raise ValidationError("Supply a valid Workflow block ID.") from error


def _get_block(blocks, block_id):
    try:
        return blocks[block_id]
    except KeyError:
        raise ValidationError("The Workflow block no longer exists.") from None


def _check_fields(fields):
    if fields.keys() - set(EDITABLE_FIELDS):
        raise ValidationError("Only editable Workflow block fields may be supplied.")


def add_block(
    actor,
    *,
    expected_revision,
    block_type,
    fields,
    upload=None,
    storage=None,
    using=DEFAULT_DB_ALIAS,
):
    _require_actor(actor, EDITOR_PERMISSIONS[Action.ADD])
    _check_fields(fields)
    block_id = uuid4()

    def propose(blocks, key):
        block = WorkflowBlock(id=block_id, block_type=block_type, **fields)
        if block.block_type == WorkflowBlock.Type.OVERVIEW:
            if any(row.block_type == block.block_type for row in blocks.values()):
                raise ValidationError(
                    "An overview already exists. Edit the existing Workflow Overview."
                )
            if block.position is None:
                block.position = 0
        if block.position is None:
            block.position = WorkflowBlock.next_position(using=using)
        if key is not None:
            block.image_key = key
        validate_block(block)
        return {**blocks, block_id: block}

    return _edit(
        actor,
        expected_revision,
        using,
        Action.ADD,
        f"Add block {block_id}",
        propose,
        block_id=block_id,
        upload=upload,
        storage=storage,
    )


def change_block(
    actor,
    *,
    expected_revision,
    block_id,
    fields,
    upload=None,
    storage=None,
    using=DEFAULT_DB_ALIAS,
):
    """Apply copy, position, visibility, layout and optional image changes together."""
    _require_actor(actor, EDITOR_PERMISSIONS[Action.CHANGE])
    _check_fields(fields)
    block_id = _block_id(block_id)
    summary = (
        f"Replace image in block {block_id}"
        if upload is not None
        else f"Change block {block_id}"
    )

    def propose(blocks, key):
        block = copy(_get_block(blocks, block_id))
        for field, value in fields.items():
            setattr(block, field, value)
        if key is not None:
            block.image_key = key
        validate_block(block)
        return {**blocks, block_id: block}

    return _edit(
        actor,
        expected_revision,
        using,
        Action.CHANGE,
        summary,
        propose,
        block_id=block_id,
        upload=upload,
        storage=storage,
    )


def reorder_blocks(actor, *, expected_revision, positions, using=DEFAULT_DB_ALIAS):
    """Assign positions to one or more blocks in one revision, including hidden blocks."""
    _require_actor(actor, EDITOR_PERMISSIONS[Action.REORDER])
    by_id = {_block_id(key): position for key, position in positions.items()}
    if len(by_id) != len(positions):
        raise ValidationError("Each Workflow block can receive only one position.")

    def propose(blocks, key):
        proposed = blocks.copy()
        for identifier, position in by_id.items():
            block = copy(_get_block(blocks, identifier))
            block.position = position
            validate_block(block)
            proposed[identifier] = block
        return proposed

    return _edit(
        actor,
        expected_revision,
        using,
        Action.REORDER,
        "Reorder Workflow blocks",
        propose,
    )


def delete_block(actor, *, expected_revision, block_id, using=DEFAULT_DB_ALIAS):
    _require_owner(actor)
    block_id = _block_id(block_id)

    def propose(blocks, key):
        _get_block(blocks, block_id)
        return {pk: block for pk, block in blocks.items() if pk != block_id}

    return _edit(
        actor,
        expected_revision,
        using,
        Action.DELETE,
        f"Delete block {block_id}",
        propose,
        block_id=block_id,
    )


def create_checkpoint(actor, *, expected_revision, name, using=DEFAULT_DB_ALIAS):
    _begin(actor, expected_revision, using)
    if (
        not isinstance(name, str)
        or not 1 <= len(name.strip()) <= WORKFLOW_CHECKPOINT_NAME_MAX
    ):
        raise ValidationError(
            f"Enter a checkpoint name of 1–{WORKFLOW_CHECKPOINT_NAME_MAX} characters."
        )
    name = name.strip()
    ProhibitNullCharactersValidator()(name)
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValidationError("Enter a valid UTF-8 checkpoint name.") from error
    with _locked_page(actor, expected_revision, using) as page:
        if page.checkpoint_count >= MAX_CHECKPOINTS:
            raise ValidationError("The Workflow checkpoint limit has been reached.")
        checkpoints = WorkflowCheckpoint.objects.using(using)
        if checkpoints.filter(name=name).exists():
            raise ValidationError("This Workflow checkpoint name already exists.")
        checkpoint = checkpoints.create(
            name=name,
            revision_id=page.state.current_revision_id,
            **_actor_fields(page.actor),
        )
        return MutationResult(
            checkpoint.revision_id,
            False,
            _warnings(
                page.snapshot,
                page.revision_count,
                len(page.retained_keys),
                page.checkpoint_count + 1,
                actor=page.actor,
            ),
            checkpoint_id=checkpoint.pk,
        )


def _restore_target(number, using, *, allow_empty=False):
    revisions = WorkflowPageRevision.objects.using(using)
    revision = revisions.filter(pk=number).first()
    if revision is None:
        if allow_empty and number == 0 and not revisions.exists():
            revision = _baseline()
        else:
            raise WorkflowHistoryError(f"Workflow revision {number} is unavailable.")
    page, blocks = decode_revision(revision)
    _check_content_limits(page, page, restoring=True)
    return page, blocks


def restore_revision(
    actor, *, expected_revision, target_revision, storage=None, using=DEFAULT_DB_ALIAS
):
    _begin(actor, expected_revision, using)
    target_revision = _revision_number(target_revision)
    observed = _observed_revision(using)
    _check_expected(observed, expected_revision)
    target, blocks = _restore_target(target_revision, using, allow_empty=True)
    verify_workflow_images(
        (block.image_key for block in blocks if block.image_key), storage=storage
    )

    with _locked_page(actor, expected_revision, using) as page:
        confirmed, blocks = _restore_target(target_revision, using)
        if confirmed != target:
            raise WorkflowHistoryError(
                "The Workflow restore target changed during media verification."
            )
        for block in blocks:
            previous = page.blocks.get(block.pk)
            if previous and (
                previous.block_type != block.block_type
                or previous.created_at != block.created_at
            ):
                raise WorkflowHistoryError(
                    "A historical Workflow block has inconsistent identity."
                )
        return _append(
            page,
            {block.pk: block for block in blocks},
            Action.RESTORE,
            f"Restore Workflow revision {target_revision}",
            using,
        )


def _observed_revision(using):
    number = (
        WorkflowPageState.objects.using(using)
        .filter(pk=1)
        .values_list("current_revision_id", flat=True)
        .first()
    )
    return 0 if number is None else number


def current_workflow_revision(actor, *, using=DEFAULT_DB_ALIAS):
    """Read the edit token without granting access to history."""
    permissions = ("add", "change")
    _require_actor(actor, permissions)
    _current_actor(actor, using, permissions)
    return _observed_revision(using)


def workflow_history(actor, *, page_number=1, using=DEFAULT_DB_ALIAS):
    _require_owner(actor)
    _current_actor(actor, using)
    upper_bound = _observed_revision(using)
    revisions = (
        WorkflowPageRevision.objects.using(using)
        .filter(number__lte=upper_bound)
        .defer("payload")
        .prefetch_related("checkpoints")
    )
    return Paginator(revisions, HISTORY_PAGE_SIZE).get_page(page_number)


def workflow_history_usage(actor, history_page):
    """Project metrics in PostgreSQL without loading any snapshot documents."""
    _require_owner(actor)
    revisions = history_page.paginator.object_list
    _current_actor(actor, revisions.db)
    latest = revisions.prefetch_related(None).first()
    totals = revisions.aggregate(
        payload_bytes=Sum("payload_bytes", default=0),
        markdown_bytes=Sum("markdown_bytes", default=0),
    )
    keys = revisions.order_by().values_list(
        Func(
            "payload",
            Value('$.blocks[*].image_key ? (@ != "")'),
            function="jsonb_path_query",
            output_field=JSONField(),
        ),
        flat=True,
    ).distinct()
    checkpoint_count = WorkflowCheckpoint.objects.using(revisions.db).filter(
        revision_id__in=revisions.values("pk")
    ).count()
    largest_value = 0
    if latest is not None:
        lengths = revisions.filter(pk=latest.pk).order_by().values_list(
            RawSQL(
                "octet_length(jsonb_path_query(payload, %s) #>> '{}')",
                ["$.blocks[*].body_markdown"],
            ),
            flat=True,
        )
        largest_value = max(lengths, default=0)
    retained_count = len(list(keys))
    limits = _limit_values(
        latest.block_count if latest else 0,
        latest.image_count if latest else 0,
        largest_value,
        latest.markdown_bytes if latest else 0,
        history_page.paginator.count,
        retained_count,
        checkpoint_count,
    )
    reservations = (
        ("retained revisions", history_page.paginator.count, RESTRICTED_MAX_REVISIONS),
        ("retained image keys", retained_count, RESTRICTED_MAX_RETAINED_IMAGES),
    )
    return latest, totals, limits, reservations
