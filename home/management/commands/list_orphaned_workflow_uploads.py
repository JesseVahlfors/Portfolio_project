from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, DatabaseError

from home.models import WORKFLOW_IMAGE_PREFIX, WorkflowBlock, WorkflowPageState
from home.workflow_images import workflow_image_storage
from home.workflow_snapshots import (
    IMAGE_KEY_FIELD,
    WorkflowHistoryError,
    retained_history,
)


class Command(BaseCommand):
    help = "Report potential orphan Workflow uploads for owner review without deleting files."

    def add_arguments(self, parser):
        parser.add_argument("--database", default=DEFAULT_DB_ALIAS)

    def handle(self, *args, **options):
        using = options["database"]
        try:
            count, referenced = retained_history(using, validate_content=True)
            current = (
                WorkflowPageState.objects.using(using)
                .filter(pk=1)
                .values_list("current_revision_id", flat=True)
                .first()
            )
            live_blocks = WorkflowBlock.objects.using(using)
            live = set(
                live_blocks.exclude(image_key="").values_list("image_key", flat=True)
            )
            for key in live:
                IMAGE_KEY_FIELD.clean(key, None)
            if (count and current != count - 1) or (
                not count and (current is not None or live_blocks.exists())
            ):
                raise WorkflowHistoryError(
                    "Workflow state and revision history are incomplete."
                )
            referenced.update(live)
        except (DatabaseError, ValidationError, WorkflowHistoryError) as error:
            raise CommandError(
                "Cannot determine Workflow upload references safely."
            ) from error

        storage = None
        try:
            storage = workflow_image_storage()
            _, filenames = storage.listdir(WORKFLOW_IMAGE_PREFIX.rstrip("/"))
        except FileNotFoundError as error:
            if isinstance(storage, FileSystemStorage):
                return
            raise CommandError("Could not list Workflow uploads.") from error
        except Exception as error:
            raise CommandError("Could not list Workflow uploads.") from error

        candidates = set()
        try:
            if not isinstance(filenames, (list, tuple)):
                raise TypeError("Storage returned an invalid filename list.")
            for filename in filenames:
                key = WORKFLOW_IMAGE_PREFIX + filename
                try:
                    IMAGE_KEY_FIELD.clean(key, None)
                except ValidationError:
                    continue
                if key not in referenced:
                    candidates.add(key)
        except Exception as error:
            raise CommandError("Could not read the Workflow upload listing.") from error
        self.stderr.write(
            "Candidates only. Pause and drain editorial writes and independently "
            "verify references before any separately approved cleanup."
        )
        for key in sorted(candidates):
            self.stdout.write(key)
