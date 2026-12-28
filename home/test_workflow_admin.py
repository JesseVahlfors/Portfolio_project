import re
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, OperationalError, connection, connections
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape
from PIL import Image

from . import workflow_admin
from . import workflow_mutations as workflow
from .models import (
    WorkflowBlock,
    WorkflowCheckpoint,
    WorkflowPageRevision,
    WorkflowPageState,
)
from .test_workflow_mutations import IMAGE, add_heading, add_image, database_state, upload
from .workflow_images import WorkflowImageStorageError
from .workflow_snapshots import snapshot

pytestmark = pytest.mark.django_db(transaction=True)


def url(name, *args):
    return reverse(f"admin:home_workflowblock_{name}", args=args)


def grant(user, *operations):
    permissions = Permission.objects.filter(
        content_type__app_label="home",
        codename__in=[f"{action}_workflowblock" for action in operations],
    )
    user.user_permissions.add(*permissions)


def sign_in(actor, *, csrf=False):
    client = Client(enforce_csrf_checks=csrf)
    client.force_login(actor)
    return client


@pytest.fixture
def actors(django_user_model):
    owner = django_user_model.objects.create_user(
        "workflow-owner", is_superuser=True, is_staff=True
    )
    editor = django_user_model.objects.create_user("workflow-editor", is_staff=True)
    grant(editor, "add", "view", "change")
    return owner, editor


def heading_form(revision, text="Heading", **extra):
    return {
        "expected_revision": revision,
        "position": 10,
        "heading_text": text,
        "heading_level": 2,
        "is_visible": "on",
        "display_type": "heading",
        **extra,
    }


OVERVIEW = {
    "overview_intro": "Synthetic <em>introduction</em>",
    "overview_heading_1": "Read changes",
    "overview_description_1": "Compare changes with requirements.",
    "overview_heading_2": "Test behavior",
    "overview_description_2": "Run focused **tests**.",
    "overview_heading_3": "Check results",
    "overview_description_3": "Inspect the CI results.",
}


def test_hidden_overview_singleton_serializes_competing_saves(actors):
    _, editor = actors
    start = Barrier(2, timeout=5)

    def add(_):
        try:
            start.wait()
            return workflow.add_block(
                editor, expected_revision=0, block_type="overview",
                fields=OVERVIEW | {"is_visible": False},
            )
        except workflow.WorkflowConflict:
            return None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(add, range(2)))
    assert sum(result is None for result in results) == 1
    before = database_state()
    client = sign_in(editor)
    duplicate = client.post(url("add") + "?type=overview", OVERVIEW | {
        "expected_revision": 1, "is_visible": "on",
    })
    assert duplicate.status_code == 400
    assert b"An overview already exists" in duplicate.content
    with pytest.raises(IntegrityError, match="home_workflowblock_one_overview"):
        WorkflowBlock.objects.bulk_create([
            WorkflowBlock(block_type="overview", position=0, **OVERVIEW),
        ])
    assert database_state() == before
    assert not WorkflowBlock.objects.get(block_type="overview").is_visible


@pytest.mark.parametrize("visible", [True, False])
def test_admin_saved_overview_is_homepage_only(actors, client, visible):
    _, editor = actors
    fields = {name: f"Teaser specimen 173: {value}" for name, value in OVERVIEW.items()}
    form = fields | {"expected_revision": 0}
    if visible:
        form["is_visible"] = "on"
    response = sign_in(editor).post(url("add") + "?type=overview", form)
    assert response.status_code == 302
    assert WorkflowBlock.objects.get().is_visible is visible

    homepage = client.get("/").content.decode().split('id="ai-workflows"', 1)[1]
    section = homepage.split("</section>", 1)[0]
    detail = client.get(reverse("home/ai_workflows")).content.decode()
    assert "AI Workflows</h2>" in section
    assert "Explore AI Workflows</a>" in section
    assert "No workflow content has been published yet." in detail
    for value in fields.values():
        assert (escape(value) in section) is visible
        assert escape(value) not in detail
    if not visible:
        assert "<p" not in section
        assert "<li" not in section


def test_overview_editor_and_owner_recover_mixed_history(actors, client, settings, tmp_path):
    owner, editor = actors
    settings.MEDIA_ROOT = tmp_path
    heading = add_heading(owner)
    image = add_image(owner, None, heading.revision)
    old = WorkflowPageRevision.objects.values().get(pk=image.revision)
    assert old["payload"]["version"] == 1
    image_key = WorkflowBlock.objects.get(pk=image.block_id).image_key
    restricted = sign_in(editor)
    add = url("add") + "?type=overview"
    assert restricted.get(add).status_code == 200
    for field, value in (("overview_heading_3", " "), ("overview_intro", "x" * 501)):
        response = restricted.post(add, OVERVIEW | {field: value, "expected_revision": 2})
        assert response.status_code == 400
        assert field in response.context["form"].errors
    assert restricted.post(add, OVERVIEW | {"expected_revision": 2, "is_visible": "on"}).status_code == 302
    block = WorkflowBlock.objects.get(block_type="overview")
    change = url("change", block.pk)
    for path in ("/", reverse("home/ai_workflows")):
        with CaptureQueriesContext(connection) as captured:
            response = client.get(path)
        assert len(captured) == 4
        reads = [query["sql"] for query in captured if 'FROM "home_workflowblock"' in query["sql"]]
        assert len(reads) == 1
        if path == "/":
            assert "LIMIT 1" in reads[0]
        for value in OVERVIEW.values():
            assert (escape(value).encode() in response.content) is (path == "/")
    live = client.get(reverse("home/ai_workflows")).content
    anchor = WorkflowBlock.objects.get(pk=heading.block_id).anchor.encode()
    assert b'id="' + anchor in live
    assert b'href="#' + anchor in live

    assert restricted.post(change, OVERVIEW | {"expected_revision": 2}).status_code == 409
    assert restricted.post(change, OVERVIEW | {"expected_revision": 3}).status_code == 302
    assert WorkflowPageRevision.objects.get(pk=4).payload["version"] == 2
    for path in ("/", reverse("home/ai_workflows")):
        assert b"Read changes" not in client.get(path).content
    assert restricted.post(url("restore", 2), {"expected_revision": 4}).status_code == 403
    owner_admin = sign_in(owner)
    checkpoint = workflow.create_checkpoint(owner, expected_revision=4, name="Hidden overview")
    assert b"overview" in owner_admin.get(url("revision", 4)).content.lower()
    assert owner_admin.post(url("restore", 2), {"expected_revision": 4}).status_code == 302
    assert not WorkflowBlock.objects.filter(pk=block.pk).exists()
    assert owner_admin.post(url("undo", 5), {"expected_revision": 5}).status_code == 302
    recovered = WorkflowBlock.objects.get(pk=block.pk)
    assert not recovered.is_visible
    assert {field: getattr(recovered, field) for field in OVERVIEW} == OVERVIEW
    assert WorkflowCheckpoint.objects.get(pk=checkpoint.checkpoint_id).revision_id == 4
    assert WorkflowPageRevision.objects.values().get(pk=2) == old
    assert WorkflowBlock.objects.get(pk=image.block_id).image_key == image_key

    replacement = {
        "overview_intro": "Synthetic zircon intake.",
        "overview_heading_1": "Collect zircon signals",
        "overview_description_1": "Receive signals at the intake.",
        "overview_heading_2": "Validate cobalt records",
        "overview_description_2": "Check the cobalt inventory.",
        "overview_heading_3": "Publish nickel results",
        "overview_description_3": "Send the nickel report.",
    }
    assert restricted.post(
        change, replacement | {"expected_revision": 6, "is_visible": "on"}
    ).status_code == 302
    for path in ("/", reverse("home/ai_workflows")):
        response = client.get(path)
        assert response.status_code == 200
        for value in replacement.values():
            assert (value.encode() in response.content) is (path == "/")
        assert b"Synthetic &lt;em&gt;introduction&lt;/em&gt;" not in response.content
        assert b"Read changes" not in response.content


def test_type_forms_render_raw_html_with_intact_save_controls(
    actors, settings, tmp_path
):
    owner, editor = actors
    settings.MEDIA_ROOT = tmp_path
    heading_id = add_heading(owner, heading_text="<title>Literal heading").block_id
    markdown_id = workflow.add_block(
        owner,
        expected_revision=1,
        block_type="markdown",
        fields={"body_markdown": "<title>Literal Markdown"},
    ).block_id
    image_id = workflow.add_block(
        owner,
        expected_revision=2,
        block_type="image",
        fields=IMAGE | {"image_caption": "<title>Literal caption"},
        upload=upload(),
    ).block_id
    overview = {name: f"<title>{value}" for name, value in OVERVIEW.items()}
    overview_id = workflow.add_block(
        owner, expected_revision=3, block_type="overview", fields=overview,
    ).block_id
    client = sign_in(editor)
    choices = client.get(url("add"))
    assert choices.status_code == 200 and choices.content.count(b"?type=") == 4
    type_cases = (
        ("heading", heading_id, {"heading_text", "heading_level"}),
        ("markdown", markdown_id, {"body_markdown"}),
        (
            "image",
            image_id,
            {"image_layout", "image_caption", "image_alt", "body_markdown", "upload"},
        ),
        ("overview", overview_id, set(OVERVIEW)),
    )
    for path, fields in (
        (path, fields)
        for kind, identifier, fields in type_cases
        for path in (url("add") + f"?type={kind}", url("change", identifier))
    ):
        body = client.get(path).content.decode().split("<body", 1)[1]
        assert not re.search(r"<title\b", body, re.I)
        assert re.search(r'<input[^>]+type="submit"[^>]+name="_save"', body)
        names = set(re.findall(r' name="([^"]+)"', body))
        assert (
            names
            & {
                "heading_text",
                "heading_level",
                "image_layout",
                "image_caption",
                "image_alt",
                "body_markdown",
                "upload",
                "image_key",
                "image-clear",
                "block_type",
                *OVERVIEW,
            }
            == fields
        )
        assert "expected_revision" in names
        assert "_saveasnew" not in names and "deletelink" not in body
        if fields == set(OVERVIEW):
            messages = (
                "Saving updates the homepage AI Workflows section immediately.",
                "Show this overview in the homepage AI Workflows section.",
            )
            assert [message for message in messages if message not in body] == []
        if path == url("change", overview_id):
            assert body.count("&lt;title&gt;") == len(OVERVIEW)
    assert f"wf-section-{heading_id}".encode() in client.get(url("changelist")).content
    assert (
        f"wf-section-{heading_id}".encode()
        in client.get(url("change", heading_id)).content
    )


def test_overview_restore_confirmation_renders_add_change_and_remove(actors):
    owner, _ = actors
    client = sign_in(owner)
    heading = add_heading(owner)
    first_copy = OVERVIEW | {"overview_intro": "Original <mark>overview</mark>"}
    item = workflow.add_block(
        owner, expected_revision=heading.revision, block_type="overview", fields=first_copy,
    )
    edited = workflow.change_block(
        owner, expected_revision=item.revision, block_id=item.block_id,
        fields={"overview_intro": "Edited <em>overview</em>", "is_visible": False},
    )
    before = database_state()
    change = client.get(url("restore", item.revision))
    remove = client.get(url("restore", heading.revision))
    assert database_state() == before
    workflow.delete_block(owner, expected_revision=edited.revision, block_id=item.block_id)
    before = database_state()
    add = client.get(url("restore", edited.revision))
    assert database_state() == before

    for response, action in ((add, "Add"), (change, "Change"), (remove, "Remove")):
        assert response.status_code == 200
        assert f'<th scope="row">{action}</th>'.encode() in response.content
        assert b"Edited &lt;em&gt;overview&lt;/em&gt;" in response.content
        assert b"<em>overview</em>" not in response.content
        assert b"Hidden" in response.content
        for field in set(OVERVIEW) - {"overview_intro"}:
            assert OVERVIEW[field].encode() in response.content
    assert b"Original &lt;mark&gt;overview&lt;/mark&gt;" in change.content
    assert b"Visible" in change.content
    assert b"is visible, Introduction" in change.content


def test_editor_add_change_reorder_and_visibility_use_actor_and_revision(actors):
    owner, editor = actors
    first = add_heading(owner)
    client = sign_in(editor)
    response = client.post(
        url("add") + "?type=heading",
        heading_form(
            1,
            "Editor heading",
            position="",
            is_visible="",
            image_key="forged",
        ),
    )
    assert response.status_code == 302
    saved = WorkflowBlock.objects.get(heading_text="Editor heading")
    assert saved.position == 20 and not saved.is_visible and saved.image_key == ""
    response = client.post(
        url("change", saved.pk),
        heading_form(
            2,
            "Changed",
            position=0,
            block_type="image",
            image_key="forged",
        ),
    )
    assert response.status_code == 302
    saved.refresh_from_db()
    assert (saved.block_type, saved.position, saved.is_visible, saved.heading_text) == (
        "heading",
        0,
        True,
        "Changed",
    )
    assert WorkflowPageRevision.objects.get(number=2).actor == editor
    assert WorkflowPageRevision.objects.get(number=3).actor_username == editor.username
    assert LogEntry.objects.filter(user=editor, object_id=str(saved.pk)).count() == 2
    result = workflow.reorder_blocks(
        editor, expected_revision=3, positions={first.block_id: 50}
    )
    assert WorkflowPageRevision.objects.get(number=result.revision).actor == editor
    before = database_state()
    assert (
        client.post(
            url("change", saved.pk), heading_form(4, _saveasnew="1")
        ).status_code
        == 403
    )
    assert (
        client.post(
            url("changelist"),
            {
                "action": "delete_selected",
                "_selected_action": saved.pk,
                "post": "yes",
            },
        ).status_code
        == 200
    )
    assert database_state() == before


def test_restricted_owner_routes_deny_before_object_or_snapshot_lookup(
    actors, monkeypatch
):
    owner, editor = actors
    block_id = add_heading(owner).block_id
    client = sign_in(editor)
    before = database_state()
    model_admin = admin.site._registry[WorkflowBlock]

    def unexpected_lookup(*args, **kwargs):
        pytest.fail("A forbidden route read a Workflow block or revision.")

    with monkeypatch.context() as patch:
        patch.setattr(model_admin, "get_object", unexpected_lookup)
        patch.setattr("home.workflow_admin.get_object_or_404", unexpected_lookup)
        patch.setattr(workflow, "current_workflow_revision", unexpected_lookup)
        patch.setattr(workflow, "workflow_history", unexpected_lookup)
        for path in [
            url("delete", block_id),
            url("delete", uuid4()),
            url("history", block_id),
            url("history", uuid4()),
            url("page_history"),
            url("checkpoint"),
            url("revision", 1),
            url("revision", 400),
            url("restore", 1),
            url("restore", 400),
            url("undo", 1),
            url("undo", 400),
        ]:
            assert client.get(path).status_code == 403
            assert (
                client.post(
                    path, {"expected_revision": 1, "name": "Forged"}
                ).status_code
                == 403
            )
    for path in [
        reverse("admin:home_profile_changelist"),
        reverse("admin:home_project_add"),
        reverse("admin:home_sitecontent_changelist"),
        reverse("admin:auth_user_changelist"),
    ]:
        assert client.get(path).status_code == 403
    for model in ("profile", "project"):
        for path in [
            reverse(f"admin:home_{model}_markdown_preview"),
            reverse(f"admin:home_{model}_markdown_preview_object", args=[999]),
        ]:
            assert client.post(path, {"markdown": "forged"}).status_code == 403
    assert database_state() == before


def test_anonymous_nonstaff_view_only_and_single_permission_roles(
    actors, django_user_model
):
    owner, _ = actors
    block_id = add_heading(owner).block_id
    nonstaff = django_user_model.objects.create_user("nonstaff", is_superuser=True)
    viewer = django_user_model.objects.create_user("viewer", is_staff=True)
    adder = django_user_model.objects.create_user("adder", is_staff=True)
    changer = django_user_model.objects.create_user("changer", is_staff=True)
    grant(viewer, "view")
    grant(adder, "add")
    grant(changer, "change")
    before = database_state()
    for client in (Client(), sign_in(nonstaff)):
        for name, args in (
            ("changelist", ()),
            ("add", ()),
            ("change", (block_id,)),
            ("page_history", ()),
            ("restore", (0,)),
            ("markdown_preview", ()),
            ("delete", (block_id,)),
        ):
            assert client.post(url(name, *args), heading_form(1)).status_code == 302
    client = sign_in(viewer)
    assert client.get(url("changelist")).status_code == 200
    view = client.get(url("change", block_id))
    assert (
        view.status_code == 200
        and b"disabled" in view.content
        and b'name="_save"' not in view.content
    )
    for path in [
        url("add") + "?type=heading",
        url("change", block_id),
        url("change", uuid4()),
        url("markdown_preview"),
        url("markdown_preview_object", block_id),
        url("markdown_preview_object", uuid4()),
        url("page_history"),
    ]:
        assert client.post(path, heading_form(1)).status_code == 403
    assert sign_in(adder).get(url("add") + "?type=image").status_code == 200
    assert sign_in(adder).get(url("change", block_id)).status_code == 403
    assert sign_in(changer).get(url("add")).status_code == 403
    assert sign_in(changer).get(url("change", block_id)).status_code == 200
    assert database_state() == before


def test_every_workflow_mutation_and_preview_requires_csrf(actors):
    owner, _ = actors
    block_id = add_heading(owner).block_id
    client = sign_in(owner, csrf=True)
    before = database_state()
    for path in [
        url("add") + "?type=heading",
        url("change", block_id),
        url("delete", block_id),
        url("checkpoint"),
        url("restore", 0),
        url("undo", 1),
        url("markdown_preview") + "?mode=markdown",
        url("markdown_preview_object", block_id) + "?mode=markdown",
    ]:
        assert client.post(path, heading_form(1)).status_code == 403
    assert database_state() == before
    assert client.get(url("checkpoint")).status_code == 405
    assert client.get(url("markdown_preview")).status_code == 405


def test_scoped_preview_matches_authoring_and_does_not_mutate(actors):
    _, editor = actors
    client = sign_in(editor)
    assert (
        client.post(
            url("add") + "?type=markdown",
            {
                "expected_revision": 0,
                "body_markdown": "#### Saved",
            },
        ).status_code
        == 302
    )
    block = WorkflowBlock.objects.get()
    before = database_state()
    for text, mode, expected in [
        ("#### Preview\n\n<script>literal</script>", "markdown", 200),
        ("### Too high", "markdown", 400),
        ("![image](/image.png)", "markdown", 400),
        ("#### Heading", "image_companion", 400),
        ("**Paired prose**", "image_companion", 200),
        ("", "markdown", 400),
        ("valid", "unknown", 400),
        ("界" * 35000, "markdown", 400),
        ("\ud800", "markdown", 400),
    ]:
        preview = client.post(
            url("markdown_preview") + f"?mode={mode}",
            {"markdown": text},
            content_type="application/json",
        )
        assert preview.status_code == expected
        if expected == 200 and mode == "markdown":
            assert "<h4>Preview</h4>" in preview.json()["html"]
            assert "<script>" not in preview.json()["html"]
    path = url("markdown_preview_object", block.pk)
    assert (
        client.post(
            path + "?mode=image_companion",
            {"markdown": "Text"},
            content_type="application/json",
        ).status_code
        == 400
    )
    assert (
        client.post(
            path + "?mode=markdown",
            {"markdown": "#### Correct"},
            content_type="application/json",
        ).status_code
        == 200
    )
    assert (
        client.post(
            url("markdown_preview_object", uuid4()) + "?mode=markdown",
            {"markdown": "Text"},
        ).status_code
        == 404
    )
    rejected = client.post(
        url("change", block.pk),
        {
            "expected_revision": 1,
            "position": 10,
            "body_markdown": "### Too high",
        },
    )
    assert rejected.status_code == 400 and b"Use only H4, H5, or H6" in rejected.content
    assert database_state() == before


def test_stale_edit_and_delete_require_reconciliation(actors):
    owner, editor = actors
    first = add_heading(owner)
    editor_client, owner_client = sign_in(editor), sign_in(owner)
    edit = url("change", first.block_id)
    delete = url("delete", first.block_id)
    assert owner_client.get(delete).context["form"]["expected_revision"].value() == 1
    assert editor_client.post(edit, heading_form(1, "Winner")).status_code == 302
    for path in (edit, delete):
        rejected = owner_client.post(path, heading_form(1, "Draft to reconcile"))
        assert rejected.status_code == 409
        assert rejected.context["form"]["expected_revision"].value() == "1"
        assert b"Open the latest version in a new tab" in rejected.content
    assert b"Winner" in editor_client.get(edit).content
    assert owner_client.post(delete, {"expected_revision": 2}).status_code == 302
    rejected = editor_client.post(edit, heading_form(2, "Draft to reconcile"))
    assert rejected.status_code == 409 and b"Draft to reconcile" in rejected.content
    assert rejected.context["form"]["expected_revision"].value() == "2"
    assert not WorkflowBlock.objects.exists()
    assert WorkflowPageState.objects.get().current_revision_id == 3


def test_upload_runs_outside_admin_transaction_and_survives_log_failure(
    actors,
    settings,
    tmp_path,
    monkeypatch,
):
    _, editor = actors
    settings.MEDIA_ROOT = tmp_path
    model_admin = admin.site._registry[WorkflowBlock]
    original_save = FileSystemStorage.save

    def checked_save(storage, *args, **kwargs):
        assert connection.get_autocommit() and not connection.in_atomic_block
        return original_save(storage, *args, **kwargs)

    def broken_log(*args, **kwargs):
        assert connection.get_autocommit()
        raise OperationalError("private database detail")

    monkeypatch.setattr(FileSystemStorage, "save", checked_save)
    monkeypatch.setattr(model_admin, "log_addition", broken_log)
    client = sign_in(editor)
    response = client.post(
        url("add") + "?type=image",
        {
            **IMAGE,
            "expected_revision": 0,
            "position": "",
            "is_visible": "on",
            "upload": upload(),
        },
        follow=True,
    )
    assert b"admin activity log could not be updated" in response.content
    assert b"private database detail" not in response.content
    block = WorkflowBlock.objects.get()
    assert WorkflowPageRevision.objects.get(number=1).actor == editor
    with Image.open(tmp_path / block.image_key) as image:
        assert (image.size, image.getpixel((0, 0))) == ((20, 10), (0, 128, 0))
    assert b'id="workflow-current-image"' in client.get(url("change", block.pk)).content


@pytest.mark.parametrize("stage", ["preflight", "locked"])
def test_editor_group_permission_revocation_prevents_upload_commit(
    actors,
    settings,
    tmp_path,
    monkeypatch,
    stage,
):
    _, editor = actors
    settings.MEDIA_ROOT = tmp_path
    add_permission = Permission.objects.get(
        content_type__app_label="home", codename="add_workflowblock"
    )
    editor.user_permissions.remove(add_permission)
    editors = Group.objects.create(name="Workflow editors")
    editors.permissions.add(add_permission)
    editor.groups.add(editors)
    assert editor.has_perm("home.add_workflowblock")
    before = database_state()
    originals = (workflow.retained_history, FileSystemStorage.save)

    if stage == "preflight":

        def revoke_before_stage(*args, **kwargs):
            editors.permissions.remove(add_permission)
            return originals[0](*args, **kwargs)

        def unexpected_save(*args, **kwargs):
            pytest.fail("Upload must be authorized before staging.")

        monkeypatch.setattr(workflow, "retained_history", revoke_before_stage)
        monkeypatch.setattr(FileSystemStorage, "save", unexpected_save)
    else:

        def revoke_after_stage(storage, *args, **kwargs):
            key = originals[1](storage, *args, **kwargs)
            editors.permissions.remove(add_permission)
            return key

        monkeypatch.setattr(FileSystemStorage, "save", revoke_after_stage)
    with pytest.raises(PermissionDenied):
        workflow.add_block(
            editor,
            expected_revision=0,
            block_type="image",
            fields=IMAGE,
            upload=upload(),
        )
    assert database_state() == before
    assert list(tmp_path.rglob("*.png")) == []


@pytest.mark.parametrize(
    ("error", "status", "message"),
    [
        (workflow.WorkflowLockTimeout("private"), 503, "Workflow page is busy"),
        (workflow.WorkflowDriftError("private"), 409, "integrity check"),
        (WorkflowImageStorageError("private"), 503, "Media storage could not complete"),
    ],
)
def test_upload_rejections_keep_text_token_and_require_file_reselection(
    actors,
    monkeypatch,
    settings,
    tmp_path,
    error,
    status,
    message,
):
    _, editor = actors
    client = sign_in(editor)
    settings.MEDIA_ROOT = tmp_path
    before = database_state()

    def reject(*args, **kwargs):
        raise error

    if isinstance(error, WorkflowImageStorageError):
        monkeypatch.setattr(workflow, "stage_workflow_image", reject)
    else:
        monkeypatch.setattr(workflow, "_locked_page", reject)
    response = client.post(
        url("add") + "?type=image",
        {
            **IMAGE,
            "expected_revision": 0,
            "image_caption": "Retain this caption",
            "upload": upload(),
        },
    )
    assert response.status_code == status and message.encode() in response.content
    assert b"private" not in response.content
    assert (
        b"Choose the file again" in response.content
        and b"Retain this caption" in response.content
    )
    assert response.context["form"]["expected_revision"].value() == "0"
    assert database_state() == before
    assert list(tmp_path.rglob("*.png")) == []


def test_history_capacity_warning_and_aggregate_rejection_are_visible(
    actors, monkeypatch
):
    owner, editor = actors
    client = sign_in(editor)
    monkeypatch.setattr(workflow, "MAX_PAGE_MARKDOWN_BYTES", 10)
    monkeypatch.setattr(workflow, "MAX_REVISIONS", 3)
    path = url("add") + "?type=markdown"
    first = client.post(
        path, {"expected_revision": 0, "body_markdown": "12345678"}, follow=True
    )
    assert b"Workflow capacity: page Markdown bytes: 8/10" in first.content
    before = database_state()
    rejected = client.post(
        path, {"expected_revision": 1, "body_markdown": "Text over capacity"}
    )
    assert rejected.status_code == 400
    assert b"page Markdown bytes exceeds the limit of 10" in rejected.content
    assert b"Text over capacity" in rejected.content
    assert rejected.context["form"]["expected_revision"].value() == "1"
    assert database_state() == before
    owner_client = sign_in(owner)
    history = owner_client.get(url("page_history"))
    assert b"At least 80% used" in history.content
    assert b"Page Markdown bytes 8 of 10" in history.content
    assert b"Shared restricted-editor ceilings" in history.content
    assert b"Retained revisions 2 of 160" in history.content
    assert b"Retained image keys 0 of 80" in history.content
    assert (
        client.post(path, {"expected_revision": 1, "body_markdown": "ok"}).status_code
        == 302
    )
    at_cap = owner_client.get(url("restore", 1))
    assert b"Retained revisions 3 of 3" in at_cap.content
    assert (
        b"ordinary changes that would create a revision are blocked" in at_cap.content
    )
    assert (
        owner_client.post(url("restore", 1), {"expected_revision": 2}).status_code
        == 302
    )
    assert WorkflowPageState.objects.get().current_revision_id == 3


def assert_stale_confirmation(response, revision):
    assert response.status_code == 409
    assert str(response.context["form"]["expected_revision"].value()) == str(revision)
    for text in (
        b"Current revision at confirmation",
        b"The selected snapshot matches",
        b"Changes to the Workflow page",
        b"Confirm restore",
        b"Confirm undo",
    ):
        assert text not in response.content


def test_stale_undo_and_restore_require_fresh_confirmation(actors, monkeypatch):
    owner, _ = actors
    client = sign_in(owner)
    add_heading(owner)
    assert (
        workflow.restore_revision(
            owner, expected_revision=1, target_revision=0
        ).revision
        == 2
    )
    undo_url = url("undo", 2)
    restore_url = url("restore", 1)
    for path in (undo_url, restore_url):
        assert client.get(path).context["form"]["expected_revision"].value() == 2
    add_heading(owner, 2, heading_text="Intervening edit")
    before = database_state()

    def unexpected_decode(*args, **kwargs):
        pytest.fail("A stale confirmation must not decode snapshot comparisons.")

    with monkeypatch.context() as patch:
        patch.setattr("home.workflow_admin.decode_revision", unexpected_decode)
        stale_undo = client.get(undo_url)
        assert_stale_confirmation(stale_undo, 2)
        assert b"Open Workflow history" in stale_undo.content
        assert_stale_confirmation(client.post(undo_url, {"expected_revision": 2}), 2)
        assert_stale_confirmation(client.post(undo_url, {"expected_revision": 3}), 3)
        stale_restore = client.post(restore_url, {"expected_revision": 2})
        assert_stale_confirmation(stale_restore, 2)
        assert b"Review a fresh restore confirmation" in stale_restore.content
    assert database_state() == before

    fresh = client.get(restore_url)
    assert (
        fresh.status_code == 200
        and b"Current revision at confirmation 3" in fresh.content
    )
    assert b"Intervening edit" in fresh.content and b"Confirm restore" in fresh.content
    assert fresh.context["form"]["expected_revision"].value() == 3
    assert client.post(restore_url, {"expected_revision": 3}).status_code == 302
    assert WorkflowBlock.objects.get().heading_text == "Methods"


@pytest.mark.parametrize("undo", [False, True])
def test_recovery_conflict_during_media_probe_hides_comparison(
    actors, monkeypatch, undo
):
    owner, _ = actors
    client = sign_in(owner)
    heading = add_heading(owner)
    if undo:
        current = workflow.restore_revision(
            owner, expected_revision=1, target_revision=0
        ).revision
        path = url("undo", current)
    else:
        current = 1
        path = url("restore", 0)
    assert client.get(path).context["form"]["expected_revision"].value() == current

    def commit_another_edit(keys, *, storage):
        add_heading(owner, current, heading_text="During media preflight")

    monkeypatch.setattr(workflow, "verify_workflow_images", commit_another_edit)
    response = client.post(path, {"expected_revision": current})
    assert_stale_confirmation(response, current)
    assert WorkflowPageState.objects.get().current_revision_id == current + 1
    assert WorkflowPageRevision.objects.get(number=current + 1).action == "add"
    assert set(WorkflowBlock.objects.values_list("heading_text", flat=True)) == (
        {"During media preflight"} if undo else {"Methods", "During media preflight"}
    )
    assert WorkflowBlock.objects.filter(pk=heading.block_id).exists() == (not undo)


def test_owner_checkpoint_restore_and_undo_after_restoring_away_from_missing_image(
    actors,
    settings,
    tmp_path,
):
    owner, _ = actors
    settings.MEDIA_ROOT = tmp_path
    client = sign_in(owner)
    first = add_heading(owner)
    timestamp = WorkflowPageState.objects.get().content_updated_at
    assert (
        client.post(
            url("checkpoint"), {"expected_revision": 1, "name": "Original"}
        ).status_code
        == 302
    )
    assert WorkflowPageState.objects.get().content_updated_at == timestamp
    assert WorkflowCheckpoint.objects.get().revision_id == 1
    assert b"Original" in client.get(url("page_history")).content
    assert (
        client.post(
            url("add") + "?type=image",
            {
                **IMAGE,
                "expected_revision": 1,
                "upload": upload(),
            },
        ).status_code
        == 302
    )
    image = WorkflowBlock.objects.get(block_type="image")
    detail = client.get(url("revision", 2))
    assert detail.status_code == 200 and image.image_key.encode() in detail.content
    history = client.get(url("page_history"))
    assert (
        history.status_code == 200
        and b"Retained image keys 1 of 100" in history.content
    )
    assert all(
        "payload" in rev.get_deferred_fields() for rev in history.context["page"]
    )
    (tmp_path / image.image_key).unlink()
    confirm = client.get(url("restore", 1))
    assert confirm.status_code == 200 and b"Remove" in confirm.content
    assert confirm.context["form"]["expected_revision"].value() == 2
    assert client.post(url("restore", 1), {"expected_revision": 1}).status_code == 409
    assert client.post(url("restore", 1), {"expected_revision": 2}).status_code == 302
    assert WorkflowBlock.objects.get().pk == first.block_id
    assert b"Undo last restore" in client.get(url("page_history")).content
    undo = client.get(url("undo", 3))
    assert undo.status_code == 200 and b"Add" in undo.content
    assert undo.context["form"]["expected_revision"].value() == 3
    before = database_state()
    blocked = client.post(url("undo", 3), {"expected_revision": 3})
    assert (
        blocked.status_code == 409
        and b"required by this revision is missing" in blocked.content
    )
    assert b"Confirm undo" in blocked.content
    assert blocked.context["form"]["expected_revision"].value() == "3"
    assert database_state() == before


def test_rendered_preview_wiring_and_permission_boundaries(
    actors, django_user_model, settings, tmp_path
):
    owner, editor = actors
    settings.MEDIA_ROOT = tmp_path
    markdown = workflow.add_block(
        owner,
        expected_revision=0,
        block_type="markdown",
        fields={"body_markdown": "**Test**"},
    )
    paired = workflow.add_block(
        owner,
        expected_revision=1,
        block_type="image",
        fields=IMAGE | {"image_layout": "paired", "body_markdown": "Companion"},
        upload=upload(),
    )
    viewer = django_user_model.objects.create_user("preview-viewer", is_staff=True)
    grant(viewer, "view")
    for kind, identifier, mode in (
        ("markdown", markdown.block_id, "markdown"),
        ("image", paired.block_id, "image_companion"),
    ):
        for path, target in (
            (url("add") + f"?type={kind}", url("markdown_preview")),
            (url("change", identifier), url("markdown_preview_object", identifier)),
        ):
            response = sign_in(editor).get(path)
            assert response.status_code == 200
            body = response.content.decode()
            assert f'data-markdown-preview-url="{target}?mode={mode}"' in body
            assert 'data-markdown-preview-field="body_markdown"' in body
            assert 'data-markdown-max-bytes="102400"' in body
            assert "Use Preview Markdown" in body
            readonly = sign_in(viewer).get(path)
            assert readonly.status_code == (403 if "?type=" in path else 200)
            assert b"data-markdown-preview-url" not in readonly.content
            assert b"Use Preview Markdown" not in readonly.content


def test_authenticated_publication_checkpoint_restore_and_undo(
    actors, settings, tmp_path
):
    owner, editor = actors
    settings.MEDIA_ROOT = tmp_path
    owner_client = sign_in(owner, csrf=True)
    editor_client = sign_in(editor, csrf=True)
    public = Client()
    public_url = reverse("home/ai_workflows")
    for client in (owner_client, editor_client):
        assert client.get(url("changelist")).status_code == 200

    def post(client, path, fields, status=302):
        token = client.cookies["csrftoken"].value
        response = client.post(path, {**fields, "csrfmiddlewaretoken": token})
        assert response.status_code == status
        return response

    def image_upload(color):
        with BytesIO() as data, Image.new("RGB", (20, 10), color) as image:
            image.save(data, format="PNG")
            return SimpleUploadedFile("diagram.png", data.getvalue(), "image/png")

    def image_form(revision, position, alt, **extra):
        return {
            **IMAGE,
            "expected_revision": revision,
            "position": position,
            "image_alt": alt,
            "is_visible": "on",
            **extra,
        }

    def current(number, actor, action):
        state = WorkflowPageState.objects.get()
        revision = state.current_revision
        assert revision.number == number
        assert revision.actor_id == actor.pk
        assert revision.actor_username == actor.username
        assert revision.action == action
        assert revision.payload == snapshot(WorkflowBlock.objects.all()).payload
        assert revision.digest == snapshot(WorkflowBlock.objects.all()).digest
        assert state.content_updated_at == revision.created_at
        return revision

    post(
        owner_client, url("add") + "?type=heading", heading_form(0, "Original heading")
    )
    first = current(1, owner, "add")
    post(
        owner_client,
        url("add") + "?type=image",
        image_form(1, 20, "Original diagram", upload=image_upload("red")),
    )
    checkpoint_revision = current(2, owner, "add")
    original_rows = list(WorkflowBlock.objects.values())
    original = WorkflowBlock.objects.get(block_type="image")
    original_key = original.image_key
    original_bytes = (tmp_path / original_key).read_bytes()
    post(
        owner_client,
        url("checkpoint"),
        {"expected_revision": 2, "name": "Before editorial session"},
    )
    checkpoint = WorkflowCheckpoint.objects.get()
    assert (checkpoint.revision_id, checkpoint.actor_id, checkpoint.actor_username) == (
        2,
        owner.pk,
        owner.username,
    )
    assert current(2, owner, "add").created_at == checkpoint_revision.created_at
    assert checkpoint.created_at >= checkpoint_revision.created_at >= first.created_at

    stale_path = url("change", original.pk)
    assert (
        editor_client.get(stale_path).context["form"]["expected_revision"].value() == 2
    )
    post(
        editor_client,
        url("add") + "?type=markdown",
        {
            "expected_revision": 2,
            "position": 15,
            "is_visible": "on",
            "body_markdown": "**Published methods**",
        },
    )
    current(3, editor, "add")
    before_stale = database_state()
    response = post(
        editor_client,
        stale_path,
        image_form(2, 20, "Stale edit", upload=image_upload("yellow")),
        status=409,
    )
    assert b"Stale edit" in response.content
    assert database_state() == before_stale
    assert list(tmp_path.rglob("*.png")) == [tmp_path / original_key]

    post(
        editor_client,
        stale_path,
        image_form(3, 5, "Replacement diagram", upload=image_upload("blue")),
    )
    current(4, editor, "change")
    original.refresh_from_db()
    replacement_key = original.image_key
    assert replacement_key != original_key
    assert original.created_at == next(
        row["created_at"] for row in original_rows if row["id"] == original.pk
    )
    post(
        editor_client,
        url("add") + "?type=image",
        image_form(4, 30, "Second diagram", upload=image_upload("green")),
    )
    current(5, editor, "add")
    second = WorkflowBlock.objects.get(image_alt="Second diagram")
    post(
        editor_client,
        url("change", second.pk),
        image_form(5, 1, "Second diagram", is_visible=""),
    )
    edited = current(6, editor, "change")
    edited_rows = list(WorkflowBlock.objects.values())
    retained = {
        key: (tmp_path / key).read_bytes()
        for key in (original_key, replacement_key, second.image_key)
    }
    assert retained[original_key] == original_bytes
    assert len(set(retained.values())) == 3
    assert editor_client.get(url("page_history")).status_code == 403
    assert editor_client.get(url("restore", 2)).status_code == 403
    assert editor_client.get(url("undo", 6)).status_code == 403
    editor_client.logout()
    html = public.get(public_url).content
    assert b"Published methods" in html and b"Replacement diagram" in html
    assert b"Second diagram" not in html and original_key.encode() not in html
    assert [
        block.pk for block in public.get(public_url).context["workflow_blocks"]
    ] == [
        original.pk,
        WorkflowBlock.objects.get(block_type="heading").pk,
        WorkflowBlock.objects.get(block_type="markdown").pk,
    ]

    assert (
        owner_client.get(url("restore", 2)).context["form"]["expected_revision"].value()
        == 6
    )
    post(owner_client, url("restore", 2), {"expected_revision": 6})
    restored = current(7, owner, "restore")
    assert restored.payload == checkpoint_revision.payload
    assert list(WorkflowBlock.objects.values()) == original_rows
    assert b"Original diagram" in public.get(public_url).content
    assert b"Published methods" not in public.get(public_url).content
    assert (
        owner_client.get(url("undo", 7)).context["form"]["expected_revision"].value()
        == 7
    )
    response = post(owner_client, url("undo", 7), {"expected_revision": 7})
    assert response.url == url("page_history")
    undone = current(8, owner, "restore")
    assert undone.payload == edited.payload
    assert list(WorkflowBlock.objects.values()) == edited_rows
    assert [
        revision.number for revision in WorkflowPageRevision.objects.order_by("number")
    ] == list(range(9))
    assert undone.created_at >= restored.created_at >= edited.created_at
    assert all((tmp_path / key).read_bytes() == data for key, data in retained.items())
    assert {
        path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*.png")
    } == set(retained)
    assert b"Published methods" in public.get(public_url).content


@pytest.mark.parametrize("revision,status", [(26, 400), (25, 409)])
def test_rejected_checkpoint_paginates_through_canonical_history(
    actors, revision, status
):
    owner, _ = actors
    for number in range(26):
        add_heading(owner, revision=number, heading_text=f"Heading {number}")
    workflow.create_checkpoint(owner, expected_revision=26, name="Existing")
    before = database_state()
    client = sign_in(owner)
    for page, direction, target in [(1, "Next", 2), (2, "Previous", 1)]:
        response = client.post(
            f"{url('checkpoint')}?page={page}",
            {"expected_revision": revision, "name": "Existing"},
        )
        assert response.status_code == status
        assert response.context["checkpoint_form"]["name"].value() == "Existing"
        assert response.context["checkpoint_form"]["expected_revision"].value() == str(
            revision
        )
        link = f"{url('page_history')}?page={target}"
        assert f'<a href="{link}">{direction}</a>'.encode() in response.content
        assert client.get(link).status_code == 200
        assert database_state() == before


def test_markdown_rejected_draft_and_deleted_block_preview(actors):
    owner, editor = actors
    block = workflow.add_block(
        owner,
        expected_revision=0,
        block_type="markdown",
        fields={"body_markdown": "**Saved text**"},
    )
    client = sign_in(editor)
    path = url("change", block.block_id)
    assert b"Saved Markdown preview" in client.get(path).content
    draft = {
        "expected_revision": 0,
        "display_type": "markdown",
        "position": 10,
        "is_visible": "on",
        "body_markdown": "**Draft text** <script>",
    }
    before = database_state()
    rejected = client.post(path, draft)
    assert rejected.status_code == 409
    assert rejected.context["form"]["body_markdown"].value() == draft["body_markdown"]
    assert rejected.context["form"]["expected_revision"].value() == "0"
    assert b"Saved Markdown preview" in rejected.content
    assert b"<strong>Saved text</strong>" in rejected.content
    assert b"data-markdown-preview-url" in rejected.content
    assert database_state() == before
    workflow.delete_block(owner, expected_revision=1, block_id=block.block_id)
    draft["expected_revision"] = 1
    before = database_state()
    rejected = client.post(path, draft)
    assert rejected.status_code == 409
    assert rejected.context["form"]["body_markdown"].value() == draft["body_markdown"]
    assert rejected.context["form"]["expected_revision"].value() == "1"
    assert b"data-markdown-preview-url" not in rejected.content
    assert b"Use Preview Markdown" not in rejected.content
    assert database_state() == before


def test_current_image_fallback_when_url_unavailable(
    actors, settings, tmp_path, monkeypatch, django_user_model
):
    owner, editor = actors
    settings.MEDIA_ROOT = tmp_path
    block = workflow.add_block(
        owner, expected_revision=0, block_type="image", fields=IMAGE, upload=upload()
    )
    viewer = django_user_model.objects.create_user("image-viewer", is_staff=True)
    grant(viewer, "view")
    path = url("change", block.block_id)
    for actor in (editor, viewer):
        response = sign_in(actor).get(path)
        assert response.status_code == 200
        assert b'id="workflow-current-image"' in response.content
        assert b'id="workflow-current-image-fallback"' in response.content

    class UnavailableUrlStorage:
        def url(self, key):
            raise ValueError("private storage detail")

    monkeypatch.setattr(workflow_admin, "workflow_image_storage", UnavailableUrlStorage)
    for actor in (editor, viewer):
        response = sign_in(actor).get(path)
        assert response.status_code == 200
        assert b'id="workflow-current-image"' not in response.content
        assert b"The existing image preview is unavailable." in response.content
        assert b"private storage detail" not in response.content
        assert (b'name="upload"' in response.content) == (actor == editor)
