"""Controlled one-time HTML-to-Markdown audit, apply, and rollback command."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, transaction

from home.html_to_markdown import (
    convert_html_to_markdown,
    hash_field_value,
    render_review_report_markdown,
)
from home.markdown import validate_markdown_size
from home.models import Profile, Project

PLAN_VERSION = 1

TARGET_SPECS = {
    ("home.Profile", "bio"): (Profile, "bio", "name", False),
    ("home.Project", "detail_description"): (Project, "detail_description", "slug", True),
}


def _atomic_write_private_text(path: Path, text: str) -> None:
    """Write a private text artifact atomically with 0o600 permissions when supported."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_private_json(path: Path, payload: dict) -> None:
    """Write a private JSON artifact atomically with 0o600 permissions when supported."""
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    _atomic_write_private_text(path, serialized)


def _load_json_file(path: Path, *, label: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CommandError(f"Could not read {label} file '{path}': {error}") from error
    if not isinstance(data, dict):
        raise CommandError(f"{label} file '{path}' must contain a JSON object.")
    return data


def _extract_export_records(raw_data: dict | list) -> list[dict]:
    records = raw_data.get("records") if isinstance(raw_data, dict) else raw_data
    if not isinstance(records, list):
        raise CommandError("Export file must be a JSON list or an object with a 'records' list.")
    seen: set[tuple[str, int, str]] = set()
    normalized: list[dict] = []
    for idx, entry in enumerate(records):
        if not isinstance(entry, dict):
            raise CommandError(f"Export record #{idx} must be a JSON object.")
        model = entry.get("model")
        field_name = entry.get("field")
        pk = entry.get("pk")
        if (model, field_name) not in TARGET_SPECS:
            raise CommandError(
                f"Export record #{idx} targets unsupported ({model!r}, {field_name!r})."
            )
        if not isinstance(pk, int) or isinstance(pk, bool):
            raise CommandError(f"Export record #{idx} must have an integer 'pk'.")
        key = (model, pk, field_name)
        if key in seen:
            raise CommandError(f"Duplicate export record for {key}.")
        seen.add(key)
        original = entry.get("original")
        if original is not None and not isinstance(original, str):
            raise CommandError(f"Export record #{idx} 'original' must be a string or null.")
        normalized.append(
            {
                "model": model,
                "pk": pk,
                "field": field_name,
                "identifier": str(entry.get("identifier") or pk),
                "original": original,
            }
        )
    return normalized


def _validate_plan_records(plan: dict, *, require_reviewed: bool) -> list[dict]:
    if plan.get("version") != PLAN_VERSION:
        raise CommandError(f"Unsupported plan/backup version: {plan.get('version')!r}.")
    records = plan.get("records")
    if not isinstance(records, list):
        raise CommandError("Plan/backup must contain a 'records' list.")

    seen: set[tuple[str, int, str]] = set()
    validated: list[dict] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise CommandError(f"Record #{idx} must be a JSON object.")
        model = rec.get("model")
        field_name = rec.get("field")
        pk = rec.get("pk")
        if (model, field_name) not in TARGET_SPECS:
            raise CommandError(
                f"Record #{idx} targets unsupported ({model!r}, {field_name!r})."
            )
        _, _, _, nullable = TARGET_SPECS[(model, field_name)]
        if not isinstance(pk, int) or isinstance(pk, bool):
            raise CommandError(f"Record #{idx} must have an integer 'pk'.")
        key = (model, pk, field_name)
        if key in seen:
            raise CommandError(f"Duplicate record entry for {key}.")
        seen.add(key)

        original = rec.get("original")
        if original is not None and not isinstance(original, str):
            raise CommandError(f"Record {key} 'original' must be a string or null.")
        original_sha256 = rec.get("original_sha256")
        if not isinstance(original_sha256, str) or original_sha256 != hash_field_value(original):
            raise CommandError(
                f"Record {key} has missing or mismatched 'original_sha256'."
            )

        converted = rec.get("converted")
        if converted is None and not nullable:
            raise CommandError(f"Record {key} cannot store null in non-nullable field '{field_name}'.")
        if converted is not None and not isinstance(converted, str):
            raise CommandError(f"Record {key} 'converted' must be a string or null.")
        try:
            validate_markdown_size(converted)
        except ValidationError as error:
            raise CommandError(f"Record {key}: {error.messages[0]}") from error

        expected_converted_hash = hash_field_value(converted)
        provided_converted_hash = rec.get("converted_sha256")
        if provided_converted_hash is not None and provided_converted_hash != expected_converted_hash:
            raise CommandError(
                f"Record {key} 'converted_sha256' does not match 'converted' text."
            )

        flags = rec.get("flags", [])
        if not isinstance(flags, list):
            raise CommandError(f"Record {key} 'flags' must be a list.")
        if require_reviewed and rec.get("reviewed") is not True:
            detail = f" ({len(flags)} flag(s))" if flags else " (unflagged)"
            raise CommandError(
                f"Record {key} is not explicitly approved with 'reviewed': true{detail}; "
                "review every record before applying."
            )

        validated.append(
            {
                "model": model,
                "pk": pk,
                "field": field_name,
                "identifier": str(rec.get("identifier") or pk),
                "original": original,
                "original_sha256": original_sha256,
                "converted": converted,
                "converted_sha256": expected_converted_hash,
                "flags": flags,
                "reviewed": rec.get("reviewed") is True,
            }
        )
    return validated


def _fetch_locked_live_records(database: str) -> dict[tuple[str, int, str], tuple[str, str | None]]:
    """Lock all Profile and Project rows and return current field values keyed by (model, pk, field)."""
    live: dict[tuple[str, int, str], tuple[str, str | None]] = {}
    for profile in (
        Profile._base_manager.using(database)
        .select_for_update()
        .order_by("pk")
        .only("pk", "name", "bio")
    ):
        live[("home.Profile", profile.pk, "bio")] = (profile.name or str(profile.pk), profile.bio)

    for project in (
        Project._base_manager.using(database)
        .select_for_update()
        .order_by("pk")
        .only("pk", "slug", "title", "detail_description")
    ):
        ident = project.slug or project.title or str(project.pk)
        live[("home.Project", project.pk, "detail_description")] = (
            ident,
            project.detail_description,
        )
    return live


def _fetch_live_key_set(database: str) -> set[tuple[str, int, str]]:
    keys: set[tuple[str, int, str]] = set()
    for pk in Profile._base_manager.using(database).values_list("pk", flat=True):
        keys.add(("home.Profile", pk, "bio"))
    for pk in Project._base_manager.using(database).values_list("pk", flat=True):
        keys.add(("home.Project", pk, "detail_description"))
    return keys


class Command(BaseCommand):
    help = (
        "Audit, apply, or roll back one-time HTML-to-Markdown conversion for "
        "Profile.bio and Project.detail_description with strict hash and record-set guards."
    )

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument(
            "--audit",
            action="store_true",
            help="Read-only conversion audit producing a private plan JSON (and optional Markdown report).",
        )
        mode.add_argument(
            "--apply",
            action="store_true",
            help="Atomically apply a reviewed conversion plan after writing a private originals backup.",
        )
        mode.add_argument(
            "--rollback",
            action="store_true",
            help="Atomically restore exact original values from a private backup if current hashes match.",
        )
        parser.add_argument(
            "--database",
            default=DEFAULT_DB_ALIAS,
            help="Database alias to inspect or update (default: 'default').",
        )
        parser.add_argument(
            "--input-export",
            type=Path,
            help="Offline private export JSON to audit instead of reading from a database.",
        )
        parser.add_argument(
            "--output",
            type=Path,
            help="Destination path for the private JSON conversion plan (--audit).",
        )
        parser.add_argument(
            "--report",
            type=Path,
            help="Optional destination path for the private Markdown review report (--audit).",
        )
        parser.add_argument(
            "--plan",
            type=Path,
            help="Path to the reviewed conversion plan JSON (--apply).",
        )
        parser.add_argument(
            "--backup",
            type=Path,
            help="Path for the private pre-conversion backup JSON (--apply writes; --rollback reads).",
        )

    def handle(self, *args, **options):
        if options["audit"]:
            self._handle_audit(options)
        elif options["apply"]:
            self._handle_apply(options)
        elif options["rollback"]:
            self._handle_rollback(options)

    def _handle_audit(self, options) -> None:
        output_path: Path | None = options["output"]
        if output_path is None:
            raise CommandError("--audit requires --output <plan.json>.")

        input_export: Path | None = options["input_export"]
        source_records: list[dict] = []
        if input_export is not None:
            try:
                raw = json.loads(input_export.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise CommandError(
                    f"Could not read export file '{input_export}': {error}"
                ) from error
            source_records = _extract_export_records(raw)
        else:
            database = options["database"]
            for profile in (
                Profile._base_manager.using(database)
                .order_by("pk")
                .only("pk", "name", "bio")
            ):
                source_records.append(
                    {
                        "model": "home.Profile",
                        "pk": profile.pk,
                        "field": "bio",
                        "identifier": profile.name or str(profile.pk),
                        "original": profile.bio,
                    }
                )
            for project in (
                Project._base_manager.using(database)
                .order_by("pk")
                .only("pk", "slug", "title", "detail_description")
            ):
                source_records.append(
                    {
                        "model": "home.Project",
                        "pk": project.pk,
                        "field": "detail_description",
                        "identifier": project.slug or project.title or str(project.pk),
                        "original": project.detail_description,
                    }
                )

        plan_records = []
        flagged_count = 0
        for rec in source_records:
            result = convert_html_to_markdown(rec["original"])
            if result.flags:
                flagged_count += 1
            plan_records.append(
                result.to_plan_record(
                    model=rec["model"],
                    pk=rec["pk"],
                    field_name=rec["field"],
                    identifier=rec["identifier"],
                )
            )

        plan = {
            "version": PLAN_VERSION,
            "source": "offline-export" if input_export is not None else "database",
            "records": plan_records,
        }
        _atomic_write_private_json(output_path, plan)

        report_path: Path | None = options["report"]
        if report_path is not None:
            report_text = render_review_report_markdown(plan)
            _atomic_write_private_text(report_path, report_text)

        self.stdout.write(
            f"Audited {len(plan_records)} record(s) ({flagged_count} flagged); "
            f"all records require explicit 'reviewed': true approval before apply. "
            f"Plan written to {output_path}."
        )

    def _handle_apply(self, options) -> None:
        plan_path: Path | None = options["plan"]
        backup_path: Path | None = options["backup"]
        if plan_path is None or backup_path is None:
            raise CommandError("--apply requires both --plan <plan.json> and --backup <backup.json>.")
        if backup_path.exists():
            raise CommandError(
                f"Backup file '{backup_path}' already exists; choose a new path to avoid overwriting originals."
            )

        plan_data = _load_json_file(plan_path, label="plan")
        records = _validate_plan_records(plan_data, require_reviewed=True)
        database = options["database"]

        with transaction.atomic(using=database):
            live = _fetch_locked_live_records(database)
            plan_keys = {(r["model"], r["pk"], r["field"]) for r in records}
            live_keys = set(live.keys())

            missing = sorted(plan_keys - live_keys)
            extra = sorted(live_keys - plan_keys)
            if missing or extra:
                raise CommandError(
                    f"Target record set mismatch (missing={missing}, extra={extra}). "
                    "Pause editorial writes and re-audit from a fresh export."
                )

            backup_records = []
            for rec in records:
                key = (rec["model"], rec["pk"], rec["field"])
                live_ident, live_value = live[key]
                live_hash = hash_field_value(live_value)
                if live_hash != rec["original_sha256"] or live_value != rec["original"]:
                    raise CommandError(
                        f"Intervening edit detected on {key}: live hash {live_hash} != plan original_sha256 {rec['original_sha256']}."
                    )
                backup_records.append(
                    {
                        "model": rec["model"],
                        "pk": rec["pk"],
                        "field": rec["field"],
                        "identifier": live_ident,
                        "original": live_value,
                        "original_sha256": live_hash,
                        "converted": rec["converted"],
                        "converted_sha256": rec["converted_sha256"],
                        "flags": rec["flags"],
                        "reviewed": True,
                    }
                )

            # Persist recoverable originals privately before applying any DB writes.
            _atomic_write_private_json(
                backup_path,
                {
                    "version": PLAN_VERSION,
                    "kind": "pre-conversion-backup",
                    "records": backup_records,
                },
            )

            for rec in records:
                model_cls, field_name, _, _ = TARGET_SPECS[(rec["model"], rec["field"])]
                updated = (
                    model_cls._base_manager.using(database)
                    .filter(pk=rec["pk"])
                    .update(**{field_name: rec["converted"]})
                )
                if updated != 1:
                    raise CommandError(
                        f"Expected 1 row updated for ({rec['model']}, {rec['pk']}), got {updated}."
                    )

            # Recheck exact record set before committing to catch concurrent inserts/deletes.
            post_keys = _fetch_live_key_set(database)
            if post_keys != plan_keys:
                raise CommandError(
                    "Target record set changed during apply; rolling back transaction."
                )

        self.stdout.write(
            f"Applied conversion to {len(records)} record(s). Pre-conversion backup saved to {backup_path}."
        )

    def _handle_rollback(self, options) -> None:
        backup_path: Path | None = options["backup"]
        if backup_path is None:
            raise CommandError("--rollback requires --backup <backup.json>.")

        backup_data = _load_json_file(backup_path, label="backup")
        if backup_data.get("kind") != "pre-conversion-backup":
            raise CommandError(
                f"File '{backup_path}' is not a valid pre-conversion backup."
            )
        records = _validate_plan_records(backup_data, require_reviewed=False)
        database = options["database"]

        with transaction.atomic(using=database):
            live = _fetch_locked_live_records(database)
            backup_keys = {(r["model"], r["pk"], r["field"]) for r in records}
            live_keys = set(live.keys())

            missing = sorted(backup_keys - live_keys)
            extra = sorted(live_keys - backup_keys)
            if missing or extra:
                raise CommandError(
                    f"Target record set mismatch during rollback (missing={missing}, extra={extra}). Refusing to overwrite."
                )

            for rec in records:
                key = (rec["model"], rec["pk"], rec["field"])
                _, live_value = live[key]
                live_hash = hash_field_value(live_value)
                if live_hash != rec["converted_sha256"] or live_value != rec["converted"]:
                    raise CommandError(
                        f"Rollback refused for {key}: current value hash {live_hash} does not match expected converted_sha256 {rec['converted_sha256']}."
                    )

            for rec in records:
                model_cls, field_name, _, _ = TARGET_SPECS[(rec["model"], rec["field"])]
                updated = (
                    model_cls._base_manager.using(database)
                    .filter(pk=rec["pk"])
                    .update(**{field_name: rec["original"]})
                )
                if updated != 1:
                    raise CommandError(
                        f"Expected 1 row restored for ({rec['model']}, {rec['pk']}), got {updated}."
                    )

            post_keys = _fetch_live_key_set(database)
            if post_keys != backup_keys:
                raise CommandError(
                    "Target record set changed during rollback; aborting transaction."
                )

        self.stdout.write(
            f"Rolled back {len(records)} record(s) to exact pre-conversion values."
        )
