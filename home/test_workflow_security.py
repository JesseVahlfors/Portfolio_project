"""HTTP security contract for the dedicated Workflow account."""

import json
from datetime import date
from uuid import uuid4

import pytest
from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.files.storage import FileSystemStorage
from django.db import OperationalError, connection
from django.urls import reverse

from . import workflow_mutations as workflow
from .models import (
    Profile,
    Project,
    SiteContent,
    WorkflowBlock,
    WorkflowCheckpoint,
    WorkflowPageRevision,
    WorkflowPageState,
)
from .test_workflow_admin import heading_form, sign_in, url
from .test_workflow_mutations import (
    IMAGE,
    add_heading,
    database_state,
    seed_editor_capacity,
    upload,
)
from .workflow_admin import PREVIEW_MODES

pytestmark = pytest.mark.django_db(transaction=True)
EDITOR_PERMISSIONS = {
    "home.view_workflowblock",
    "home.add_workflowblock",
    "home.change_workflowblock",
}


@pytest.fixture(params=["direct", "group"])
def editor_account(request, django_user_model):
    owner = django_user_model.objects.create_superuser("security-owner")
    editor = django_user_model.objects.create_user("security-editor", is_staff=True)
    grants = Permission.objects.filter(
        content_type__app_label="home",
        codename__in=[permission.split(".")[1] for permission in EDITOR_PERMISSIONS],
    )
    group = Group.objects.create(name="Restricted Workflow")
    if request.param == "direct":
        editor.user_permissions.set(grants)
    else:
        group.permissions.set(grants)
        editor.groups.add(group)
    assert editor.get_all_permissions() == EDITOR_PERMISSIONS
    return owner, editor, group


def admin_url(model, action, *args):
    return reverse(
        f"admin:{model._meta.app_label}_{model._meta.model_name}_{action}", args=args
    )


def cross_model_state(models):
    return [list(model.objects.order_by("pk").values()) for model in models]


def test_cross_model_denials_before_object_lookup(
    editor_account, monkeypatch, settings, tmp_path
):
    owner, editor, group = editor_account
    settings.MEDIA_ROOT = tmp_path
    profile = Profile.objects.create(
        name="Private Profile", email="profile@example.invalid"
    )
    project = Project.objects.create(
        title="Private Project", date_completed=date(2025, 1, 1)
    )
    site = SiteContent.objects.get_or_create(pk=1)[0]
    user_model = type(owner)
    models = [
        Profile,
        Project,
        SiteContent,
        user_model,
        Group,
        Permission,
        user_model.groups.through,
        user_model.user_permissions.through,
        Group.permissions.through,
    ]
    client = sign_in(editor)
    before = cross_model_state(models)
    history = database_state()
    home = client.get(reverse("admin:index"))
    assert url("changelist").encode() in home.content

    def forbidden_lookup(*args, **kwargs):
        pytest.fail("Unpermitted admin model object lookup")

    for obj in (profile, project, site, owner, editor, group):
        model = type(obj)
        model_admin = admin.site.get_model_admin(model)
        with monkeypatch.context() as patch:
            patch.setattr(model_admin, "get_object", forbidden_lookup)
            assert admin_url(model, "changelist").encode() not in home.content
            for action in ("changelist", "add"):
                path = admin_url(model, action)
                assert client.get(path).status_code == 403
                assert client.post(path, {"is_superuser": "on"}).status_code == 403
            for identifier in (obj.pk, 999999):
                for action in ("change", "delete", "history"):
                    path = admin_url(model, action, identifier)
                    assert client.get(path).status_code == 403
                    assert client.post(path, {"is_superuser": "on"}).status_code == 403
                    assert (
                        client.post(
                            path, {"is_superuser": "on", "_saveasnew": "1"}
                        ).status_code
                        == 403
                    )
                if model in (Profile, Project):
                    path = admin_url(model, "markdown_preview_object", identifier)
                    assert client.post(path, {"markdown": "forged"}).status_code == 403
                if model is type(owner):
                    path = reverse("admin:auth_user_password_change", args=[identifier])
                    assert client.get(path).status_code == 403
                    assert (
                        client.post(
                            path, {"password1": "forged", "password2": "forged"}
                        ).status_code
                        == 403
                    )
                shortcut = reverse(
                    "admin:view_on_site",
                    args=[ContentType.objects.get_for_model(model).pk, identifier],
                )
                assert client.get(shortcut).status_code == 403
            if model in (Profile, Project):
                assert (
                    client.post(
                        admin_url(model, "add"),
                        {"image": upload(), "profile_image": upload()},
                    ).status_code
                    == 403
                )
                assert (
                    client.post(
                        admin_url(model, "markdown_preview"), {"markdown": "forged"}
                    ).status_code
                    == 403
                )
    assert (
        client.get(reverse("admin:view_on_site", args=[999999, 1])).status_code == 403
    )
    for model in (
        Permission,
        WorkflowPageRevision,
        WorkflowPageState,
        WorkflowCheckpoint,
    ):
        assert not admin.site.is_registered(model)
        for identifier in (1, 999999):
            path = reverse(
                "admin:view_on_site",
                args=[ContentType.objects.get_for_model(model).pk, identifier],
            )
            assert client.get(path).status_code == 403
        path = f"/admin/{model._meta.app_label}/{model._meta.model_name}/"
        assert client.get(path).status_code == 404
    assert (
        client.get(
            "/admin/autocomplete/",
            {"app_label": "auth", "model_name": "user", "field_name": "groups"},
        ).status_code
        == 403
    )
    assert cross_model_state(models) == before
    assert database_state() == history
    assert not list(tmp_path.rglob("*.png"))
    assert not LogEntry.objects.filter(user=editor).exists()
    editor = type(editor).objects.get(pk=editor.pk)
    assert (
        not editor.is_superuser and editor.get_all_permissions() == EDITOR_PERMISSIONS
    )


def test_editor_authenticated_workflow_and_retired_actor(
    editor_account, tmp_path, settings
):
    owner, editor, _ = editor_account
    settings.MEDIA_ROOT = tmp_path
    first = add_heading(owner).block_id
    client = sign_in(editor, csrf=True)
    add = url("add") + "?type=image"
    assert client.get(add).status_code == 200
    token = client.cookies["csrftoken"].value
    data = {
        **IMAGE,
        "position": 0,
        "expected_revision": 1,
        "upload": upload(),
        "csrfmiddlewaretoken": token,
        "actor": owner.pk,
        "image_key": "forged",
        "block_type": "heading",
    }
    assert client.post(add, data).status_code == 302
    block = WorkflowBlock.objects.get(block_type="image")
    key = block.image_key
    assert key != "forged" and (tmp_path / key).is_file() and not block.is_visible
    preview = (
        url("markdown_preview_object", block.pk)
        + f"?mode={PREVIEW_MODES[WorkflowBlock.Type.IMAGE]}"
    )
    assert (
        client.post(
            preview, {"markdown": "**Preview**", "csrfmiddlewaretoken": token}
        ).status_code
        == 400
    )
    response = client.post(
        preview,
        json.dumps({"markdown": "**Preview**"}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == 200
    assert "<strong>Preview</strong>" in response.json()["html"]
    change = url("change", block.pk)
    assert (
        client.post(
            change,
            {
                **IMAGE,
                "position": 25,
                "is_visible": "on",
                "expected_revision": 2,
                "csrfmiddlewaretoken": token,
                "block_type": "heading",
                "image_key": "forged",
            },
        ).status_code
        == 302
    )
    block.refresh_from_db()
    assert (block.block_type, block.image_key, block.position, block.is_visible) == (
        "image",
        key,
        25,
        True,
    )
    before = database_state()
    for path in (
        url("delete", block.pk),
        url("delete", uuid4()),
        url("history", block.pk),
        url("history", uuid4()),
        url("page_history"),
        url("checkpoint"),
        url("revision", 2),
        url("revision", 99999),
        url("restore", 1),
        url("restore", 99999),
        url("undo", 2),
        url("undo", 99999),
    ):
        assert client.get(path).status_code == 403
        assert (
            client.post(
                path,
                {
                    "expected_revision": 3,
                    "name": "forged",
                    "csrfmiddlewaretoken": token,
                },
            ).status_code
            == 403
        )
    assert (
        client.post(
            url("changelist"),
            {
                "action": "delete_selected",
                "_selected_action": [first, block.pk],
                "post": "yes",
                "csrfmiddlewaretoken": token,
            },
        ).status_code
        == 200
    )
    assert database_state() == before
    assert list(tmp_path.rglob("*.png")) == [tmp_path / key]
    assert set(
        WorkflowPageRevision.objects.filter(number__in=[2, 3]).values_list(
            "actor_id", flat=True
        )
    ) == {editor.pk}
    assert LogEntry.objects.filter(user=editor, object_id=str(block.pk)).count() == 2
    revisions = WorkflowPageRevision.objects.filter(number__in=[2, 3])
    retained = list(
        revisions.order_by("number").values_list("number", "payload", "actor_username")
    )
    username = editor.username
    editor.delete()
    assert set(
        WorkflowPageRevision.objects.filter(number__in=[2, 3]).values_list(
            "actor_id", "actor_username"
        )
    ) == {(None, username)}
    assert (
        list(
            revisions.order_by("number").values_list(
                "number", "payload", "actor_username"
            )
        )
        == retained
    )
    owner_client = sign_in(owner)
    assert (
        owner_client.post(
            url("checkpoint"), {"expected_revision": 3, "name": "Before recovery"}
        ).status_code
        == 302
    )
    assert (
        owner_client.post(url("restore", 1), {"expected_revision": 3}).status_code
        == 302
    )
    assert WorkflowPageRevision.objects.get(number=4).actor == owner
    assert WorkflowCheckpoint.objects.get(name="Before recovery").actor == owner
    assert set(WorkflowBlock.objects.values_list("pk", flat=True)) == {first}
    assert not WorkflowBlock.objects.filter(pk=block.pk).exists()
    assert (tmp_path / key).is_file()
    assert owner_client.get(url("revision", 2)).status_code == 200


@pytest.mark.parametrize("revoke", ["permissions", "inactive"])
def test_revocation_on_fresh_request_using_same_session(
    editor_account, revoke, tmp_path, settings
):
    owner, editor, group = editor_account
    settings.MEDIA_ROOT = tmp_path
    block = add_heading(owner).block_id
    client = sign_in(editor)
    session_cookie = client.cookies[settings.SESSION_COOKIE_NAME].value
    assert client.get(url("change", block)).status_code == 200
    assert client.get(url("add")).status_code == 200
    before = database_state()
    if revoke == "inactive":
        editor.is_active = False
        editor.save(update_fields=["is_active"])
        status = 302
    else:
        if editor.groups.exists():
            group.permissions.clear()
        else:
            editor.user_permissions.clear()
        status = 403
    assert client.cookies[settings.SESSION_COOKIE_NAME].value == session_cookie
    for path in (
        url("changelist"),
        url("add"),
        url("change", block),
        url("change", uuid4()),
    ):
        assert client.get(path).status_code == status
    assert (
        client.post(
            url("add") + "?type=image",
            {**IMAGE, "expected_revision": 1, "upload": upload()},
        ).status_code
        == status
    )
    assert client.post(url("change", block), heading_form(1)).status_code == status
    assert (
        client.post(
            url("markdown_preview") + "?mode=markdown", {"markdown": "denied"}
        ).status_code
        == status
    )
    assert database_state() == before
    assert not list(tmp_path.rglob("*.png"))
    assert not LogEntry.objects.filter(user=editor).exists()


def test_partial_permission_revocation_on_existing_session(editor_account):
    owner, editor, group = editor_account
    block_id = add_heading(owner).block_id
    client = sign_in(editor)
    assert client.get(url("change", block_id)).status_code == 200
    change = Permission.objects.get(
        content_type__app_label="home", codename="change_workflowblock"
    )
    grants = group.permissions if editor.groups.exists() else editor.user_permissions
    grants.remove(change)
    before = database_state()

    readonly = client.get(url("change", block_id))
    assert readonly.status_code == 200 and b'name="_save"' not in readonly.content
    assert client.get(url("add")).status_code == 200
    for identifier in (block_id, uuid4()):
        assert (
            client.post(url("change", identifier), heading_form(1)).status_code == 403
        )
        assert (
            client.post(
                url("markdown_preview_object", identifier), {"markdown": "Denied"}
            ).status_code
            == 403
        )
    assert database_state() == before

    if editor.groups.exists():
        editor.groups.remove(group)
    else:
        grants.clear()
    assert client.get(url("changelist")).status_code == 403
    assert client.get(url("add")).status_code == 403
    assert client.get(url("change", block_id)).status_code == 403
    assert database_state() == before


@pytest.fixture
def atomic_requests(monkeypatch):
    # Django's handler reads the live connection settings, not a settings override.
    assert connection.vendor == "postgresql"
    assert connection.get_autocommit() and not connection.in_atomic_block
    monkeypatch.setitem(connection.settings_dict, "ATOMIC_REQUESTS", True)
    assert connection.settings_dict["ATOMIC_REQUESTS"] is True


def test_atomic_requests_http_upload_commit_and_compensation(
    editor_account, atomic_requests, monkeypatch, tmp_path, settings
):
    _, editor, _ = editor_account
    settings.MEDIA_ROOT = tmp_path
    client = sign_in(editor)
    model_admin = admin.site.get_model_admin(WorkflowBlock)
    original_preview = model_admin.render_preview
    original_save = FileSystemStorage.save
    original_delete = FileSystemStorage.delete
    stages = []
    audit_observations = []

    def preview(*args, **kwargs):
        assert connection.in_atomic_block and not connection.get_autocommit()
        return original_preview(*args, **kwargs)

    def save(storage, *args, **kwargs):
        assert connection.get_autocommit() and not connection.in_atomic_block
        key = original_save(storage, *args, **kwargs)
        stages.append(key)
        return key

    def delete(storage, key):
        assert connection.get_autocommit() and not connection.in_atomic_block
        return original_delete(storage, key)

    def fail_log(*args, **kwargs):
        audit_observations.append(
            (
                connection.get_autocommit(),
                connection.in_atomic_block,
                WorkflowPageRevision.objects.get(number=1).actor_id,
            )
        )
        raise OperationalError("private audit failure")

    monkeypatch.setattr(model_admin, "render_preview", preview)
    monkeypatch.setattr(FileSystemStorage, "save", save)
    monkeypatch.setattr(FileSystemStorage, "delete", delete)
    monkeypatch.setattr(model_admin, "log_addition", fail_log)
    assert (
        client.post(
            url("markdown_preview") + "?mode=markdown",
            json.dumps({"markdown": "**control**"}),
            content_type="application/json",
        ).status_code
        == 200
    )
    path = url("add") + "?type=image"
    response = client.post(
        path, {**IMAGE, "expected_revision": 0, "upload": upload()}, follow=True
    )
    assert audit_observations == [(True, False, editor.pk)]
    assert (
        response.status_code == 200
        and b"admin activity log could not be updated" in response.content
    )
    assert b"private audit failure" not in response.content
    block = WorkflowBlock.objects.get()
    assert stages == [block.image_key]
    assert (tmp_path / block.image_key).is_file()
    path = url("change", block.pk)
    assert (
        client.post(
            path, {**IMAGE, "expected_revision": 1, "position": 10, "upload": upload()}
        ).status_code
        == 302
    )
    block.refresh_from_db()
    assert len(stages) == 2 and block.image_key == stages[1]
    assert all((tmp_path / key).is_file() for key in stages)
    assert WorkflowPageRevision.objects.get(number=2).actor == editor
    assert LogEntry.objects.filter(user=editor, object_id=str(block.pk)).count() == 1
    before = database_state()
    original_append = workflow._append

    def reject_after_write(*args, **kwargs):
        original_append(*args, **kwargs)
        assert connection.in_atomic_block
        raise workflow.WorkflowConflict("synthetic rejection")

    monkeypatch.setattr(workflow, "_append", reject_after_write)
    response = client.post(
        path,
        {**IMAGE, "expected_revision": 2, "position": 20, "upload": upload()},
    )
    assert response.status_code == 409
    assert len(stages) == 3 and not (tmp_path / stages[2]).exists()
    assert all((tmp_path / key).is_file() for key in stages[:2])
    assert database_state() == before


def test_ordinary_model_history_and_shortcut_for_authorized_owner(editor_account):
    owner, _, _ = editor_account
    project = Project.objects.create(
        title="Authorized project", date_completed=date(2025, 1, 1)
    )
    client = sign_in(owner)
    assert client.get(admin_url(Project, "history", project.pk)).status_code == 200
    assert client.get(admin_url(Project, "change", project.pk)).status_code == 200
    shortcut = reverse(
        "admin:view_on_site",
        args=[ContentType.objects.get_for_model(Project).pk, project.pk],
    )
    response = client.get(shortcut)
    assert response.status_code == 302 and response.url.endswith(
        project.get_absolute_url()
    )


def test_ordinary_admin_object_permissions_still_apply(django_user_model, monkeypatch):
    user = django_user_model.objects.create_user("project-viewer", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(codename="view_project", content_type__app_label="home")
    )
    project = Project.objects.create(
        title="Scoped project", date_completed=date(2025, 1, 1)
    )
    client = sign_in(user)
    history = admin_url(Project, "history", project.pk)
    shortcut = reverse(
        "admin:view_on_site",
        args=[ContentType.objects.get_for_model(Project).pk, project.pk],
    )
    assert client.get(history).status_code == 200
    assert client.get(shortcut).status_code == 302
    assert (
        client.post(
            admin_url(Project, "change", project.pk), {"title": "Forged"}
        ).status_code
        == 403
    )
    model_admin = admin.site.get_model_admin(Project)
    original_view = model_admin.has_view_permission

    def scoped_view(request, obj=None):
        return obj is None and original_view(request)

    monkeypatch.setattr(model_admin, "has_view_permission", scoped_view)
    assert client.get(history).status_code == 403
    assert client.get(shortcut).status_code == 403
    assert client.get(admin_url(Project, "change", project.pk)).status_code == 403
    project.refresh_from_db()
    assert project.title == "Scoped project"


def test_csrf_rejects_restricted_upload_and_preview(editor_account, settings, tmp_path):
    owner, editor, _ = editor_account
    settings.MEDIA_ROOT = tmp_path
    block = add_heading(owner).block_id
    client = sign_in(editor, csrf=True)
    assert client.get(url("change", block)).status_code == 200
    before = database_state()
    assert (
        client.post(
            url("add") + "?type=image",
            {**IMAGE, "expected_revision": 1, "upload": upload()},
        ).status_code
        == 403
    )
    assert client.post(url("change", block), heading_form(1)).status_code == 403
    assert (
        client.post(
            url("markdown_preview") + "?mode=markdown", {"markdown": "denied"}
        ).status_code
        == 403
    )
    assert database_state() == before
    assert not list(tmp_path.rglob("*.png"))


@pytest.mark.parametrize("revisions,keys,limit", [(160, 0, 160), (10, 80, 80)])
def test_http_editor_capacity_reserves_owner_headroom(
    editor_account, revisions, keys, limit, settings, tmp_path
):
    owner, editor, _ = editor_account
    settings.MEDIA_ROOT = tmp_path
    current, _ = seed_editor_capacity(revisions=revisions, keys=keys)
    before = database_state()
    path = url("add") + "?type=image"
    response = sign_in(editor).post(
        path,
        {**IMAGE, "expected_revision": current, "upload": upload(), "actor": owner.pk},
    )
    assert response.status_code == 400
    assert str(limit).encode() in response.content
    assert database_state() == before
    assert not list(tmp_path.rglob("*.png"))
    assert (
        sign_in(owner)
        .post(path, {**IMAGE, "expected_revision": current, "upload": upload()})
        .status_code
        == 302
    )
    assert WorkflowPageRevision.objects.get(number=current + 1).actor == owner
    assert len(list(tmp_path.rglob("*.png"))) == 1


def test_atomic_requests_owner_recovery_and_delete(
    editor_account, atomic_requests, tmp_path, settings, monkeypatch
):
    owner, _, _ = editor_account
    settings.MEDIA_ROOT = tmp_path
    client = sign_in(owner)
    add = url("add") + "?type=image"
    assert (
        client.post(
            add, {**IMAGE, "expected_revision": 0, "upload": upload()}
        ).status_code
        == 302
    )
    block = WorkflowBlock.objects.get()
    assert (
        client.post(
            url("checkpoint"), {"expected_revision": 1, "name": "Original"}
        ).status_code
        == 302
    )
    assert (
        client.post(url("delete", block.pk), {"expected_revision": 1}).status_code
        == 302
    )
    assert not WorkflowBlock.objects.exists()
    original_exists = FileSystemStorage.exists
    probes = []

    def checked_exists(storage, key):
        assert connection.get_autocommit() and not connection.in_atomic_block
        probes.append(key)
        return original_exists(storage, key)

    monkeypatch.setattr(FileSystemStorage, "exists", checked_exists)
    assert client.post(url("restore", 1), {"expected_revision": 2}).status_code == 302
    assert WorkflowBlock.objects.get().image_key == block.image_key
    assert probes == [block.image_key]
    assert WorkflowPageRevision.objects.count() == 4
    assert set(
        WorkflowPageRevision.objects.exclude(number=0).values_list(
            "actor_id", flat=True
        )
    ) == {owner.pk}
    assert (tmp_path / block.image_key).is_file()


@pytest.mark.parametrize(
    "content_type_id", ["invalid", "2147483648", "99999999999999999999"]
)
def test_invalid_shortcut_content_type(editor_account, content_type_id):
    owner, editor, _ = editor_account
    path = reverse("admin:view_on_site", args=[content_type_id, 1])
    assert sign_in(editor).get(path).status_code == 403
    assert sign_in(owner).get(path).status_code == 404


def test_save_as_new_disabled_denies_add_only_staff_before_lookup(
    django_user_model, monkeypatch
):
    user = django_user_model.objects.create_user("project-add-only", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="add_project"))
    project = Project.objects.create(
        title="Synthetic project", date_completed=date(2025, 1, 1)
    )
    model_admin = admin.site.get_model_admin(Project)
    assert not model_admin.save_as

    def forbidden_lookup(*args, **kwargs):
        pytest.fail("Add-only staff reached Project object lookup")

    monkeypatch.setattr(model_admin, "get_object", forbidden_lookup)
    client = sign_in(user)
    for identifier in (project.pk, project.pk + 1000):
        assert (
            client.post(
                admin_url(Project, "change", identifier), {"_saveasnew": "1"}
            ).status_code
            == 403
        )
