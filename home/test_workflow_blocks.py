from copy import deepcopy
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.forms import modelform_factory

from .models import WORKFLOW_OVERVIEW_FIELDS, WorkflowBlock, WorkflowPageRevision
from .workflow_snapshots import WorkflowHistoryError, _describe, decode_revision, snapshot


IMAGE_KEY = "workflow_images/uploads/synthetic-123.png"
HEADING = {"block_type": "heading", "heading_text": "Methods", "heading_level": 2}
MARKDOWN = {"block_type": "markdown", "body_markdown": "#### Source\n\nText"}
IMAGE = {
    "block_type": "image",
    "image_layout": "standard",
    "image_alt": "Synthetic diagram",
    "image_key": IMAGE_KEY,
}
OVERVIEW = {
    "block_type": "overview",
    **dict.fromkeys(WORKFLOW_OVERVIEW_FIELDS, "Synthetic overview text"),
}


@pytest.mark.django_db
def test_overview_full_clean_rejects_null_characters_in_every_field():
    values = {field: "Synthetic\x00copy" for field in WORKFLOW_OVERVIEW_FIELDS}
    block = WorkflowBlock(**(OVERVIEW | values), position=0)
    with pytest.raises(ValidationError) as error:
        block.full_clean()
    assert set(error.value.error_dict) == set(WORKFLOW_OVERVIEW_FIELDS)
    assert all(
        errors[0].code == "null_characters_not_allowed"
        for errors in error.value.error_dict.values()
    )


@pytest.mark.parametrize("validate_content", [True, False])
@pytest.mark.parametrize(
    "corruption",
    [
        "v1_with_overview",
        "v1_overview_field",
        "v2_without_overview",
        "v2_duplicate",
        "v2_missing_field",
    ],
)
def test_snapshot_versions_reject_malformed_overview_rows(corruption, validate_content):
    heading = WorkflowBlock(**HEADING, position=10)
    overview = WorkflowBlock(**OVERVIEW, position=20)
    legacy = snapshot([heading])
    current = snapshot([heading, overview])
    for good in (legacy, current):
        revision = WorkflowPageRevision(number=1, **good.revision_fields)
        assert decode_revision(revision, validate_content=validate_content)[0] == good

    source = legacy if corruption in ("v1_overview_field", "v2_without_overview") else current
    payload = deepcopy(source.payload)
    if corruption == "v1_with_overview":
        payload["version"] = 1
    elif corruption == "v1_overview_field":
        payload["blocks"][0]["overview_intro"] = "Unexpected copy"
    elif corruption == "v2_without_overview":
        payload["version"] = 2
    elif corruption == "v2_duplicate":
        hidden = WorkflowBlock(**OVERVIEW, position=30, is_visible=False)
        payload = snapshot([heading, overview, hidden]).payload
    else:
        del payload["blocks"][1]["overview_description_3"]

    # Recompute integrity metadata so this exercises structure rather than checksum rejection.
    tampered = WorkflowPageRevision(number=1, **_describe(payload).revision_fields)
    with pytest.raises(WorkflowHistoryError, match="Invalid Workflow revision 1"):
        decode_revision(tampered, validate_content=validate_content)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "data",
    [
        HEADING,
        {**HEADING, "heading_level": 3, "heading_text": "界" * 150},
        MARKDOWN,
        IMAGE,
        {
            **IMAGE,
            "image_layout": "wide",
            "image_alt": "界" * 250,
            "image_caption": "界" * 500,
        },
        {**IMAGE, "image_layout": "paired", "body_markdown": "Companion text"},
    ],
)
def test_valid_blocks_can_be_validated_saved_and_read(data):
    block = WorkflowBlock(**data)
    block.full_clean()
    block.save()
    stored = WorkflowBlock.objects.get(pk=block.pk)
    assert stored.position == 10
    assert stored.is_visible
    for field in data:
        assert getattr(stored, field) == data[field]
    if data["block_type"] != "heading":
        assert stored.anchor is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({**HEADING, "block_type": "unknown"}, "block_type"),
        ({**HEADING, "heading_text": "\u2003\t"}, "heading_text"),
        ({**HEADING, "heading_text": "界" * 151}, "heading_text"),
        ({**HEADING, "heading_level": None}, "heading_level"),
        ({**HEADING, "heading_level": 4}, "heading_level"),
        ({**HEADING, "heading_level": 2.7}, "heading_level"),
        ({**HEADING, "body_markdown": " "}, "body_markdown"),
        ({**HEADING, "image_key": IMAGE_KEY}, "image_key"),
        ({**MARKDOWN, "body_markdown": ""}, "body_markdown"),
        ({**MARKDOWN, "body_markdown": "\t\u2003"}, "body_markdown"),
        ({**MARKDOWN, "heading_level": 2}, "heading_level"),
        ({**MARKDOWN, "image_caption": "Caption"}, "image_caption"),
        ({**IMAGE, "heading_text": "Heading"}, "heading_text"),
        ({**IMAGE, "image_layout": ""}, "image_layout"),
        ({**IMAGE, "image_layout": "unknown"}, "image_layout"),
        ({**IMAGE, "body_markdown": "Unpaired text"}, "body_markdown"),
        ({**IMAGE, "image_layout": "wide", "body_markdown": " "}, "body_markdown"),
        ({**IMAGE, "image_layout": "paired"}, "body_markdown"),
        (
            {**IMAGE, "image_layout": "paired", "body_markdown": "#### Heading"},
            "body_markdown",
        ),
        ({**IMAGE, "image_alt": " \t"}, "image_alt"),
        ({**IMAGE, "image_alt": "界" * 251}, "image_alt"),
        ({**IMAGE, "image_caption": "界" * 501}, "image_caption"),
        ({**IMAGE, "image_key": ""}, "image_key"),
        ({**HEADING, "position": -1}, "position"),
        ({**HEADING, "position": 1_000_001}, "position"),
        ({**HEADING, "position": 1.5}, "position"),
        ({**HEADING, "position": True}, "position"),
    ],
)
def test_invalid_fields_cannot_be_saved(data, field):
    block = WorkflowBlock(**data)
    with pytest.raises(ValidationError) as validation:
        block.full_clean()
    assert field in validation.value.error_dict
    with pytest.raises(ValidationError) as save:
        block.save()
    assert field in save.value.error_dict
    assert not WorkflowBlock.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "key",
    [
        "profile_images/uploads/synthetic.png",
        "workflow_images/other/synthetic.png",
        "workflow_images/uploads/../synthetic.png",
        "workflow_images/uploads/%2e%2e.png",
        "workflow_images/uploads/synthetic.png?x=1",
        "workflow_images/uploads/synthetic.png\n",
        "workflow_images/uploads/synthetic..png",
        "workflow_images/uploads/",
        "/workflow_images/uploads/synthetic.png",
        "https://example.invalid/workflow_images/uploads/synthetic.png",
        "workflow_images/uploads/inner\\synthetic.png",
        SimpleUploadedFile("synthetic.png", b"synthetic"),
    ],
)
def test_image_references_must_be_canonical_strings(key):
    with pytest.raises(ValidationError) as raised:
        WorkflowBlock(**{**IMAGE, "image_key": key}).save()
    assert raised.value.error_dict["image_key"][0].code == "invalid_workflow_image_key"


@pytest.mark.django_db
def test_image_reference_is_not_a_form_field_and_save_does_not_access_storage(
    monkeypatch,
):
    def unexpected_storage_call(*args, **kwargs):
        pytest.fail("Saving an image key must not access media storage")

    monkeypatch.setattr(
        "django.core.files.storage.FileSystemStorage.save", unexpected_storage_call
    )
    monkeypatch.setattr(
        "django.core.files.storage.FileSystemStorage.open", unexpected_storage_call
    )
    form = modelform_factory(WorkflowBlock, fields="__all__")
    assert "image_key" not in form.base_fields
    assert WorkflowBlock.objects.create(**IMAGE).image_key == IMAGE_KEY


@pytest.mark.django_db
def test_type_is_immutable_against_database_state():
    original = WorkflowBlock.objects.create(**HEADING)
    reconstructed = WorkflowBlock(id=original.pk, **MARKDOWN)
    for validate in (reconstructed.full_clean, reconstructed.save):
        with pytest.raises(ValidationError) as raised:
            validate()
        assert (
            raised.value.error_dict["block_type"][0].code
            == "immutable_workflow_block_type"
        )
    original.block_type = WorkflowBlock.Type.MARKDOWN
    original.heading_text = ""
    original.heading_level = None
    original.body_markdown = "Text"
    with pytest.raises(ValidationError):
        original.save(
            update_fields={
                "block_type",
                "heading_text",
                "heading_level",
                "body_markdown",
            }
        )
    assert (
        WorkflowBlock.objects.get(pk=original.pk).block_type
        == WorkflowBlock.Type.HEADING
    )


@pytest.mark.django_db
def test_ordering_includes_visibility_and_breaks_ties_by_creation_then_uuid():
    old = datetime(2025, 1, 1, tzinfo=timezone.utc)
    newer = datetime(2025, 1, 2, tzinfo=timezone.utc)
    later_uuid = WorkflowBlock.objects.create(
        **HEADING, position=50, created_at=old, id=UUID(int=2)
    )
    earlier_uuid = WorkflowBlock.objects.create(
        **HEADING,
        position=50,
        created_at=old,
        id=UUID(int=1),
        is_visible=False,
    )
    later_creation = WorkflowBlock.objects.create(
        **MARKDOWN,
        position=50,
        created_at=newer,
        id=UUID(int=3),
    )
    first_position = WorkflowBlock.objects.create(
        **MARKDOWN, position=0, created_at=newer
    )
    assert list(WorkflowBlock.objects.all()) == [
        first_position,
        earlier_uuid,
        later_uuid,
        later_creation,
    ]


@pytest.mark.django_db
def test_anchor_and_creation_time_survive_edits_and_restoration():
    block = WorkflowBlock.objects.create(**HEADING)
    identifier, created_at = block.pk, block.created_at
    anchor = f"wf-section-{identifier}"
    assert block.anchor == anchor
    block.heading_text = "Updated heading"
    block.position = 0
    block.is_visible = False
    block.save(update_fields={"heading_text", "position", "is_visible"})
    block.refresh_from_db()
    assert block.anchor == anchor
    assert block.created_at == created_at
    block.delete()
    restored = WorkflowBlock.objects.create(
        id=identifier, created_at=created_at, **HEADING
    )
    restored.refresh_from_db()
    assert (restored.anchor, restored.created_at) == (anchor, created_at)


@pytest.mark.django_db
def test_append_includes_hidden_blocks_and_rejects_overflow_without_reordering():
    first = WorkflowBlock.objects.create(**MARKDOWN)
    hidden = WorkflowBlock.objects.create(**IMAGE, position=999_990, is_visible=False)
    final = WorkflowBlock.objects.create(**HEADING)
    assert (first.position, final.position) == (10, 1_000_000)
    with pytest.raises(ValidationError) as raised:
        WorkflowBlock.objects.create(**MARKDOWN)
    error = raised.value.error_dict["position"][0]
    assert error.code == "workflow_position_overflow"
    assert "explicit position" in error.message
    assert list(WorkflowBlock.objects.values_list("position", flat=True)) == [
        10,
        hidden.position,
        1_000_000,
    ]
    assert WorkflowBlock.objects.create(**MARKDOWN, position=0).position == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("data", "constraint"),
    [
        ({**HEADING, "position": 1_000_001}, "position_range"),
        ({**HEADING, "heading_level": None}, "fields_match_type"),
        ({**MARKDOWN, "body_markdown": ""}, "fields_match_type"),
        ({**HEADING, "image_alt": "Wrong field"}, "fields_match_type"),
        ({**IMAGE, "image_layout": "paired"}, "fields_match_type"),
        ({**IMAGE, "image_layout": "unknown"}, "fields_match_type"),
        ({**IMAGE, "image_key": ""}, "fields_match_type"),
        ({**IMAGE, "block_type": "unknown"}, "fields_match_type"),
    ],
)
def test_database_constraints_apply_when_model_validation_is_bypassed(data, constraint):
    with (
        pytest.raises(IntegrityError, match=f"home_workflowblock_{constraint}"),
        transaction.atomic(),
    ):
        WorkflowBlock.objects.bulk_create([WorkflowBlock(**({"position": 10} | data))])


@pytest.mark.django_db(transaction=True)
def test_additive_postgresql_migration_preserves_existing_rows_forward_and_reverse():
    old_target = [("home", "0021_alter_project_link")]
    new_target = [("home", "0022_workflowblock")]
    existing_models = ("Profile", "Project", "SiteContent")

    def snapshot(apps):
        return {
            name: list(apps.get_model("home", name).objects.order_by("pk").values())
            for name in existing_models
        }

    try:
        executor = MigrationExecutor(connection)
        executor.migrate(old_target)
        old_apps = executor.loader.project_state(old_target).apps
        old_apps.get_model("home", "Profile").objects.create(
            name="Synthetic profile",
            email="profile@example.invalid",
            bio="## Profile",
            profile_image="profile_images/uploads/synthetic.png",
            professional_role="Synthetic role",
        )
        old_apps.get_model("home", "Project").objects.create(
            title="Synthetic project",
            slug="synthetic",
            date_completed=date(2025, 1, 1),
            link="/JSON_parser/",
            detail_description="## Project",
            image="project_images/synthetic.png",
            seo_title="Synthetic SEO",
        )
        old_apps.get_model("home", "SiteContent").objects.update_or_create(
            pk=1, defaults={"home_about_heading": "Synthetic about"}
        )
        before = snapshot(old_apps)
        table = WorkflowBlock._meta.db_table
        assert table not in connection.introspection.table_names()

        executor = MigrationExecutor(connection)
        executor.migrate(new_target)
        new_apps = executor.loader.project_state(new_target).apps
        assert snapshot(new_apps) == before
        NewBlock = new_apps.get_model("home", "WorkflowBlock")
        assert not NewBlock.objects.exists()
        NewBlock.objects.create(id=uuid4(), position=10, **HEADING)

        executor = MigrationExecutor(connection)
        executor.migrate(old_target)
        assert table not in connection.introspection.table_names()
        assert snapshot(executor.loader.project_state(old_target).apps) == before

        MigrationExecutor(connection).migrate(new_target)
        assert not WorkflowBlock.objects.exists()
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
