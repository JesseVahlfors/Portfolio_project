"""Canonical Workflow page snapshots and retained reference validation."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.validators import ProhibitNullCharactersValidator

from .markdown import MAX_MARKDOWN_BYTES
from .models import WORKFLOW_OVERVIEW_FIELDS, WorkflowBlock, WorkflowPageRevision

LEGACY_SCHEMA_VERSION = 1
OVERVIEW_SCHEMA_VERSION = 2
MAX_BLOCKS = 100
MAX_IMAGES = 20
MAX_PAGE_MARKDOWN_BYTES = 256 * 1024
MAX_REVISIONS = 200
MAX_RETAINED_IMAGES = 100
MAX_CHECKPOINTS = 100
HISTORY_PAGE_SIZE = 25

TEXT_FIELDS = (
    "heading_text",
    "body_markdown",
    "image_key",
    "image_alt",
    "image_caption",
    "image_layout",
)
LEGACY_EDITABLE_FIELDS = (
    "position",
    "is_visible",
    "heading_level",
    *(field for field in TEXT_FIELDS if field != "image_key"),
)
LEGACY_CONTENT_FIELDS = ("block_type", "image_key", *LEGACY_EDITABLE_FIELDS)
EDITABLE_FIELDS = (*LEGACY_EDITABLE_FIELDS, *WORKFLOW_OVERVIEW_FIELDS)
CONTENT_FIELDS = (*LEGACY_CONTENT_FIELDS, *WORKFLOW_OVERVIEW_FIELDS)
SNAPSHOT_FIELDS = {"id", "created_at", *LEGACY_CONTENT_FIELDS}
IMAGE_KEY_FIELD = WorkflowBlock._meta.get_field("image_key")


class WorkflowHistoryError(RuntimeError):
    """Stored Workflow history could not be validated."""


def block_order(block):
    return block.position, block.created_at, block.pk


@dataclass(frozen=True)
class PageSnapshot:
    payload: dict
    digest: str
    payload_bytes: int
    markdown_bytes: int
    image_count: int
    largest_value: int
    image_keys: frozenset[str]

    @property
    def block_count(self):
        return len(self.payload["blocks"])

    @property
    def revision_fields(self):
        return {
            "payload": self.payload,
            "digest": self.digest,
            "payload_bytes": self.payload_bytes,
            "markdown_bytes": self.markdown_bytes,
            "image_count": self.image_count,
            "block_count": self.block_count,
        }


def snapshot(blocks):
    """Serialize every row in the same order used by the Workflow model."""
    rows = []
    # Keep snapshots of pages without an overview byte-for-byte compatible.
    version = LEGACY_SCHEMA_VERSION
    for block in sorted(blocks, key=block_order):
        fields = LEGACY_CONTENT_FIELDS
        if block.block_type == WorkflowBlock.Type.OVERVIEW:
            fields = CONTENT_FIELDS
            version = OVERVIEW_SCHEMA_VERSION
        rows.append(
            {
                "id": str(block.pk),
                "created_at": block.created_at.astimezone(timezone.utc).isoformat(),
                **{name: getattr(block, name) for name in fields},
            }
        )
    return _describe({"version": version, "blocks": rows})


def _describe(payload):
    rows = payload["blocks"]
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    sizes = [len(row["body_markdown"].encode("utf-8")) for row in rows]
    keys = [row["image_key"] for row in rows if row["image_key"]]
    return PageSnapshot(
        payload,
        hashlib.sha256(encoded).hexdigest(),
        len(encoded),
        sum(sizes),
        len(keys),
        max(sizes, default=0),
        frozenset(keys),
    )


def validate_block(block):
    # A model field marked blank can skip None; snapshots require explicit strings.
    for name in (*TEXT_FIELDS, *WORKFLOW_OVERVIEW_FIELDS):
        value = getattr(block, name)
        if not isinstance(value, str):
            raise ValidationError({name: "Enter a string."})
        ProhibitNullCharactersValidator()(value)
        try:
            value.encode("utf-8")
        except UnicodeError as error:
            raise ValidationError({name: "Enter valid UTF-8 text."}) from error
    if type(block.is_visible) is not bool:
        raise ValidationError({"is_visible": "Enter a boolean."})
    block.clean_fields()
    block.clean(check_persisted_type=False)


def _decode_row(row, *, version, validate_content):
    if type(row) is not dict:
        raise ValueError("Malformed Workflow row fields.")
    overview = row.get("block_type") == WorkflowBlock.Type.OVERVIEW
    extra_fields = WORKFLOW_OVERVIEW_FIELDS if overview else ()
    if (overview and version != OVERVIEW_SCHEMA_VERSION) or (
        row.keys() != SNAPSHOT_FIELDS.union(extra_fields)
    ):
        raise ValueError("Malformed Workflow row fields.")
    if any(
        type(row[name]) is not str
        for name in (*TEXT_FIELDS, *extra_fields, "block_type", "id", "created_at")
    ):
        raise ValueError("Malformed Workflow text fields.")
    if (
        type(row["position"]) is not int
        or type(row["is_visible"]) is not bool
        or not (row["heading_level"] is None or type(row["heading_level"]) is int)
    ):
        raise ValueError("Malformed Workflow scalar fields.")

    identifier = UUID(row["id"])
    created_at = datetime.fromisoformat(row["created_at"])
    if (
        str(identifier) != row["id"]
        or created_at.tzinfo is None
        or created_at.astimezone(timezone.utc).isoformat() != row["created_at"]
    ):
        raise ValueError("Noncanonical Workflow identity or timestamp.")
    if row["image_key"]:
        IMAGE_KEY_FIELD.clean(row["image_key"], None)
    if bool(row["image_key"]) != (row["block_type"] == WorkflowBlock.Type.IMAGE):
        raise ValueError("Malformed Workflow image reference.")

    block = WorkflowBlock(
        id=identifier,
        created_at=created_at,
        **{name: row[name] for name in (*LEGACY_CONTENT_FIELDS, *extra_fields)},
    )
    if validate_content:
        validate_block(block)
    return block


def decode_revision(revision, *, validate_content=True):
    """Check integrity and return the ordered page and rows without writing anything."""
    try:
        payload = revision.payload
        if (
            type(payload) is not dict
            or payload.keys() != {"version", "blocks"}
            or type(payload["version"]) is not int
            or payload["version"] not in (LEGACY_SCHEMA_VERSION, OVERVIEW_SCHEMA_VERSION)
            or type(payload["blocks"]) is not list
        ):
            raise ValueError("Unknown or malformed Workflow snapshot schema.")
        blocks = [
            _decode_row(row, version=payload["version"], validate_content=validate_content)
            for row in payload["blocks"]
        ]
        if (
            len({block.pk for block in blocks}) != len(blocks)
            or sum(block.block_type == WorkflowBlock.Type.OVERVIEW for block in blocks)
            != (payload["version"] == OVERVIEW_SCHEMA_VERSION)
            or blocks != sorted(blocks, key=block_order)
            or (revision.number == 0 and blocks)
        ):
            raise ValueError("Duplicate, unordered or invalid baseline rows.")
        page = _describe(payload)
        if any(
            getattr(revision, name) != value
            for name, value in page.revision_fields.items()
        ):
            raise ValueError("Workflow snapshot checksum or metadata mismatch.")
    except (ValueError, TypeError, ValidationError, OverflowError) as error:
        raise WorkflowHistoryError(
            f"Invalid Workflow revision {revision.number}."
        ) from error
    return page, blocks


def retained_history(using, *, validate_content=False):
    """Count all revisions and collect safe keys, failing on a broken history chain."""
    keys = set()
    count = 0
    revisions = WorkflowPageRevision.objects.using(using).order_by("number")
    for revision in revisions.iterator(chunk_size=8):
        if revision.number != count:
            raise WorkflowHistoryError(f"Missing Workflow revision {count}.")
        page, _ = decode_revision(revision, validate_content=validate_content)
        keys.update(page.image_keys)
        count += 1
    return count, keys
