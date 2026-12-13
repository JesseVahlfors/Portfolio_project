"""Synthetic PostgreSQL tests for controlled HTML-to-Markdown conversion and rollback."""

import json
import os
import stat
from datetime import date
from io import BytesIO, StringIO
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from PIL import Image

from home.html_to_markdown import convert_html_to_markdown, hash_field_value
from home.markdown import MAX_MARKDOWN_BYTES, render_markdown
from home.models import Profile, Project


def _png_upload(name: str = "sample.png") -> SimpleUploadedFile:
    buf = BytesIO()
    with Image.new("RGB", (32, 32), "navy") as img:
        img.save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


def test_converter_preserves_supported_html_and_flags_unsupported_constructs():
    clean_html = (
        "<h2>Overview</h2>"
        '<p>Built with <strong>Django</strong>, <em>Python</em>, <s>old</s>, and '
        '<code>render()</code>. Visit <a href="/JSON_parser/" title="Demo">the demo</a> '
        'or <a href="https://example.com">docs</a>.</p>'
        "<ul><li>First item<ul><li>Nested bullet</li></ul></li><li>Second item</li></ul>"
        '<ol start="3"><li>Step three</li></ol>'
        "<blockquote><p>Quoted &amp; preserved.</p></blockquote>"
        '<pre><code class="language-python">if a &lt; b:\n    print("ok")\n</code></pre>'
        '<p><img src="https://cdn.example.com/arch.png" alt="Architecture" title="Diagram"></p>'
        "<hr>"
        "<table><thead><tr><th>Name</th><th>Value</th></tr></thead>"
        "<tbody><tr><td>A</td><td>1</td></tr></tbody></table>"
    )
    result = convert_html_to_markdown(clean_html)
    assert result.flags == []
    assert result.converted is not None
    assert "## Overview" in result.converted
    assert "**Django**" in result.converted
    assert "*Python*" in result.converted
    assert "~~old~~" in result.converted
    assert "`render()`" in result.converted
    assert '[the demo](/JSON_parser/ "Demo")' in result.converted
    assert "[docs](https://example.com)" in result.converted
    assert "```python\nif a < b:\n    print(\"ok\")\n```" in result.converted
    assert '![Architecture](https://cdn.example.com/arch.png "Diagram")' in result.converted
    assert "---" in result.converted
    assert "| Name | Value |" in result.converted

    # Rendered output stays safe and retains links, images, and code block.
    rendered = str(render_markdown(result.converted))
    assert "<h2>Overview</h2>" in rendered
    assert 'href="/JSON_parser/"' in rendered
    assert 'src="https://cdn.example.com/arch.png"' in rendered
    assert '<code class="language-python">' in rendered
    assert result.links == ["/JSON_parser/", "https://example.com"]
    assert result.images == ["https://cdn.example.com/arch.png"]
    assert result.code_blocks == 1


def test_converter_flags_legacy_h1_u_attributes_disallowed_urls_and_oversized():
    tricky_html = (
        "<h1>Legacy Title</h1>"
        '<p class="lead">Keep <u>underlined</u> text and '
        '<a href="javascript:alert(1)" target="_blank">bad link</a> and '
        '<img src="http://insecure.example/a.png" alt="Insecure" style="width:10px">'
        "</p>"
        "<!-- hidden note -->"
        "<script>alert(1)</script>"
        "<div><span>wrapped</span></div>"
    )
    result = convert_html_to_markdown(tricky_html)
    codes = {flag.code for flag in result.flags}
    assert "legacy_h1" in codes
    assert "unsupported_tag" in codes
    assert "dropped_attribute" in codes
    assert "disallowed_link_url" in codes
    assert "disallowed_image_url" in codes
    assert "html_comment" in codes
    assert "unsupported_active_tag" in codes

    assert result.converted is not None
    assert "## Legacy Title" in result.converted
    assert "underlined" in result.converted
    assert "wrapped" in result.converted
    assert "javascript:" not in result.converted
    assert "<script" not in result.converted

    # Oversized conversion output is explicitly flagged.
    huge_html = "<p>" + ("ä" * (MAX_MARKDOWN_BYTES // 2 + 10)) + "</p>"
    huge_result = convert_html_to_markdown(huge_html)
    assert any(flag.code == "markdown_too_large" for flag in huge_result.flags)


def test_offline_export_audit_produces_plan_and_report_without_db(tmp_path):
    export_path = tmp_path / "private_export.json"
    plan_path = tmp_path / "plan.json"
    report_path = tmp_path / "report.md"

    export_payload = {
        "records": [
            {
                "model": "home.Profile",
                "pk": 1,
                "field": "bio",
                "identifier": "Synthetic Owner",
                "original": "<p>Hello <strong>world</strong>!</p>",
            },
            {
                "model": "home.Project",
                "pk": 7,
                "field": "detail_description",
                "identifier": "sample-project",
                "original": "<h1>Title</h1><p><u>Note</u></p>",
            },
        ]
    }
    export_path.write_text(json.dumps(export_payload), encoding="utf-8")

    stdout = StringIO()
    call_command(
        "convert_html_to_markdown",
        "--audit",
        "--input-export",
        str(export_path),
        "--output",
        str(plan_path),
        "--report",
        str(report_path),
        stdout=stdout,
    )

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["version"] == 1
    assert plan["source"] == "offline-export"
    assert len(plan["records"]) == 2
    # Every audited record—including unflagged records—starts unreviewed (#66).
    assert plan["records"][0]["flags"] == []
    assert plan["records"][0]["reviewed"] is False
    assert plan["records"][0]["converted"] == "Hello **world**!"
    assert plan["records"][1]["reviewed"] is False
    assert {f["code"] for f in plan["records"][1]["flags"]} == {
        "legacy_h1",
        "unsupported_tag",
    }
    report = report_path.read_text(encoding="utf-8")
    assert "sample-project" in report
    assert "Unreviewed records: 2" in report
    assert "NEEDS REVIEW" in report
    if os.name == "posix":
        assert stat.S_IMODE(plan_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(report_path.stat().st_mode) == 0o600


def test_audit_report_uses_atomic_replace_and_cleans_temp_file_on_error(tmp_path):
    export_path = tmp_path / "export.json"
    plan_path = tmp_path / "plan.json"
    report_path = tmp_path / "report.md"
    export_path.write_text(
        json.dumps(
            {
                "records": [
                    {
                        "model": "home.Profile",
                        "pk": 1,
                        "field": "bio",
                        "identifier": "Owner",
                        "original": "<p>Clean</p>",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    real_replace = os.replace
    replaced_targets: list[str] = []

    def track_replace(src, dst):
        replaced_targets.append(str(dst))
        return real_replace(src, dst)

    with patch(
        "home.management.commands.convert_html_to_markdown.os.replace",
        side_effect=track_replace,
    ):
        call_command(
            "convert_html_to_markdown",
            "--audit",
            "--input-export",
            str(export_path),
            "--output",
            str(plan_path),
            "--report",
            str(report_path),
        )
    assert str(plan_path) in replaced_targets
    assert str(report_path) in replaced_targets

    # Verify temp file is cleaned up when os.replace fails on --report.
    failing_report = tmp_path / "failed_report.md"
    with patch(
        "home.management.commands.convert_html_to_markdown.os.replace",
        side_effect=lambda src, dst: (
            (_ for _ in ()).throw(OSError("disk full"))
            if str(dst) == str(failing_report)
            else real_replace(src, dst)
        ),
    ):
        with pytest.raises(OSError, match="disk full"):
            call_command(
                "convert_html_to_markdown",
                "--audit",
                "--input-export",
                str(export_path),
                "--output",
                str(plan_path),
                "--report",
                str(failing_report),
            )
    assert not failing_report.exists()
    assert not list(tmp_path.glob(".failed_report.md.*"))


@pytest.mark.django_db(transaction=True)
def test_transactional_apply_rollback_guards_and_zero_storage_or_save_calls(
    tmp_path, settings
):
    settings.MEDIA_ROOT = tmp_path / "media"
    profile = Profile.objects.create(
        name="Synthetic Owner",
        email="owner@example.invalid",
        bio="<p>Developer building <strong>Django</strong> apps.</p>",
        profile_image=_png_upload("portrait.png"),
    )
    project_html = Project.objects.create(
        title="Flagged Project",
        slug="flagged-project",
        date_completed=date(2025, 5, 1),
        detail_description="<h1>Legacy</h1><p>Keep <u>important</u> detail.</p>",
        image=_png_upload("thumb.png"),
    )
    project_null = Project.objects.create(
        title="Empty Project",
        slug="empty-project",
        date_completed=date(2025, 5, 2),
        detail_description=None,
    )

    orig_profile_bio = profile.bio
    orig_profile_image = profile.profile_image.name
    orig_project_desc = project_html.detail_description
    orig_project_image = project_html.image.name

    plan_path = tmp_path / "plan.json"
    backup_path = tmp_path / "backup.json"

    # Audit directly against isolated PostgreSQL without touching storage or model saves.
    storage = profile.profile_image.storage
    with (
        patch.object(storage, "open", side_effect=AssertionError("unexpected storage open")),
        patch.object(storage, "save", side_effect=AssertionError("unexpected storage save")),
        patch.object(storage, "delete", side_effect=AssertionError("unexpected storage delete")),
        patch.object(Profile, "save", side_effect=AssertionError("unexpected Profile.save")),
        patch.object(Project, "save", side_effect=AssertionError("unexpected Project.save")),
    ):
        call_command("convert_html_to_markdown", "--audit", "--output", str(plan_path))

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert len(plan["records"]) == 3
    assert all(rec["reviewed"] is False for rec in plan["records"])

    # 1a. Refuses to apply while records are unreviewed (including flagged and unflagged).
    with pytest.raises(CommandError, match="not explicitly approved"):
        call_command(
            "convert_html_to_markdown",
            "--apply",
            "--plan",
            str(plan_path),
            "--backup",
            str(backup_path),
        )
    assert not backup_path.exists()

    # 1b. Even when flagged records are approved, an unflagged record with reviewed=False,
    # missing reviewed, or non-boolean reviewed is still rejected (#66).
    for bad_review_state in (False, None, "true"):
        partial_plan = tmp_path / "partial_plan.json"
        partial_data = json.loads(json.dumps(plan))
        for rec in partial_data["records"]:
            rec["reviewed"] = True
        # Target an unflagged record (Profile.bio has zero flags).
        assert partial_data["records"][0]["flags"] == []
        if bad_review_state is None:
            partial_data["records"][0].pop("reviewed")
        else:
            partial_data["records"][0]["reviewed"] = bad_review_state
        partial_plan.write_text(json.dumps(partial_data), encoding="utf-8")
        with pytest.raises(CommandError, match=r"unflagged"):
            call_command(
                "convert_html_to_markdown",
                "--apply",
                "--plan",
                str(partial_plan),
                "--backup",
                str(backup_path),
            )
        assert not backup_path.exists()
        profile.refresh_from_db()
        assert profile.bio == orig_profile_bio

    # Mark every record as explicitly reviewed after editorial inspection.
    for rec in plan["records"]:
        rec["reviewed"] = True
    plan_path.write_text(json.dumps(plan), encoding="utf-8")

    # 2. Refuses duplicate records in plan.
    dup_plan = tmp_path / "dup_plan.json"
    dup_data = {**plan, "records": [*plan["records"], plan["records"][0]]}
    dup_plan.write_text(json.dumps(dup_data), encoding="utf-8")
    with pytest.raises(CommandError, match="Duplicate record"):
        call_command(
            "convert_html_to_markdown",
            "--apply",
            "--plan",
            str(dup_plan),
            "--backup",
            str(backup_path),
        )

    # 3. Refuses oversized converted output (> 100 KiB UTF-8).
    over_plan = tmp_path / "over_plan.json"
    over_data = json.loads(json.dumps(plan))
    over_val = "ä" * (MAX_MARKDOWN_BYTES // 2 + 1)
    over_data["records"][0]["converted"] = over_val
    over_data["records"][0]["converted_sha256"] = hash_field_value(over_val)
    over_plan.write_text(json.dumps(over_data), encoding="utf-8")
    with pytest.raises(CommandError, match="100 KiB"):
        call_command(
            "convert_html_to_markdown",
            "--apply",
            "--plan",
            str(over_plan),
            "--backup",
            str(backup_path),
        )

    # 4. Refuses extra record in DB (e.g., concurrent insert) and rolls back atomically.
    extra_project = Project.objects.create(
        title="Extra Project", date_completed=date(2025, 5, 3), detail_description="Extra"
    )
    with pytest.raises(CommandError, match="record set mismatch"):
        call_command(
            "convert_html_to_markdown",
            "--apply",
            "--plan",
            str(plan_path),
            "--backup",
            str(backup_path),
        )
    extra_project.delete()
    assert not backup_path.exists()

    # 5. Refuses missing DB record (record in plan no longer in DB).
    missing_plan = tmp_path / "missing_plan.json"
    missing_data = json.loads(json.dumps(plan))
    missing_data["records"].append(
        {
            "model": "home.Project",
            "pk": 999999,
            "field": "detail_description",
            "identifier": "ghost",
            "original": "<p>Ghost</p>",
            "original_sha256": hash_field_value("<p>Ghost</p>"),
            "converted": "Ghost",
            "converted_sha256": hash_field_value("Ghost"),
            "flags": [],
            "reviewed": True,
        }
    )
    missing_plan.write_text(json.dumps(missing_data), encoding="utf-8")
    with pytest.raises(CommandError, match="record set mismatch"):
        call_command(
            "convert_html_to_markdown",
            "--apply",
            "--plan",
            str(missing_plan),
            "--backup",
            str(backup_path),
        )

    # 6. Refuses intervening edit (original hash mismatch) atomically.
    Profile.objects.filter(pk=profile.pk).update(bio="<p>Edited in admin</p>")
    with pytest.raises(CommandError, match="Intervening edit"):
        call_command(
            "convert_html_to_markdown",
            "--apply",
            "--plan",
            str(plan_path),
            "--backup",
            str(backup_path),
        )
    assert not backup_path.exists()
    # Restore original so we can apply cleanly.
    Profile.objects.filter(pk=profile.pk).update(bio=orig_profile_bio)

    # 7. Apply atomically with zero model saves, zero storage calls, zero Pillow calls.
    with (
        patch.object(storage, "open", side_effect=AssertionError("unexpected storage open")),
        patch.object(storage, "save", side_effect=AssertionError("unexpected storage save")),
        patch.object(storage, "delete", side_effect=AssertionError("unexpected storage delete")),
        patch("home.validators.Image.open", side_effect=AssertionError("unexpected decode")),
        patch.object(Profile, "save", side_effect=AssertionError("unexpected Profile.save")),
        patch.object(Project, "save", side_effect=AssertionError("unexpected Project.save")),
    ):
        call_command(
            "convert_html_to_markdown",
            "--apply",
            "--plan",
            str(plan_path),
            "--backup",
            str(backup_path),
        )

    assert backup_path.exists()
    profile.refresh_from_db()
    project_html.refresh_from_db()
    project_null.refresh_from_db()
    assert profile.bio == "Developer building **Django** apps."
    assert project_html.detail_description == "## Legacy\n\nKeep important detail."
    assert project_null.detail_description is None
    assert profile.profile_image.name == orig_profile_image
    assert project_html.image.name == orig_project_image
    assert project_html.slug == "flagged-project"

    # 8. Refuses to overwrite existing backup file.
    with pytest.raises(CommandError, match="already exists"):
        call_command(
            "convert_html_to_markdown",
            "--apply",
            "--plan",
            str(plan_path),
            "--backup",
            str(backup_path),
        )

    # 9. Rollback refuses mismatch if a post-cutover edit occurred (no force overwrite).
    Project.objects.filter(pk=project_html.pk).update(
        detail_description="Post-cutover manual edit"
    )
    with pytest.raises(CommandError, match="Rollback refused"):
        call_command(
            "convert_html_to_markdown",
            "--rollback",
            "--backup",
            str(backup_path),
        )
    # Verify nothing was partially rolled back.
    profile.refresh_from_db()
    assert profile.bio == "Developer building **Django** apps."

    # Restore expected converted value, then run exact atomic rollback.
    Project.objects.filter(pk=project_html.pk).update(
        detail_description="## Legacy\n\nKeep important detail."
    )
    with (
        patch.object(storage, "open", side_effect=AssertionError("unexpected storage open")),
        patch.object(storage, "save", side_effect=AssertionError("unexpected storage save")),
        patch.object(storage, "delete", side_effect=AssertionError("unexpected storage delete")),
        patch.object(Profile, "save", side_effect=AssertionError("unexpected Profile.save")),
        patch.object(Project, "save", side_effect=AssertionError("unexpected Project.save")),
    ):
        call_command(
            "convert_html_to_markdown",
            "--rollback",
            "--backup",
            str(backup_path),
        )

    profile.refresh_from_db()
    project_html.refresh_from_db()
    project_null.refresh_from_db()
    assert profile.bio == orig_profile_bio
    assert project_html.detail_description == orig_project_desc
    assert project_null.detail_description is None
    assert profile.profile_image.name == orig_profile_image
    assert project_html.image.name == orig_project_image
