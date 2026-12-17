"""Tests for Django admin Markdown preview parity, permissions, CSRF, and size bounds."""

import json
from datetime import date
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.urls import reverse

from home.admin import ProfileAdmin, ProjectAdmin
from home.admin_markdown import MAX_PREVIEW_REQUEST_BYTES
from home.markdown import MAX_MARKDOWN_BYTES, render_markdown
from home.models import Profile, Project

User = get_user_model()


def _make_staff_user(username: str, model, codenames: list[str]):
    user = User.objects.create_user(
        username=username, password="test-password-123", is_staff=True
    )
    ct = ContentType.objects.get_for_model(model)
    perms = Permission.objects.filter(content_type=ct, codename__in=codenames)
    user.user_permissions.set(perms)
    return user


@pytest.mark.django_db
def test_admin_preview_parity_and_zero_writes_or_storage_access(admin_client):
    profile = Profile.objects.create(
        name="Admin Test",
        email="admin@example.invalid",
        bio="Saved **bio**",
    )
    project = Project.objects.create(
        title="Admin Project",
        date_completed=date(2025, 7, 1),
        detail_description="Saved *description*",
    )

    sample_markdown = (
        "# Heading\n\n"
        "Preview **bold** and <script>alert(1)</script> with "
        "[link](/JSON_parser/) and ![img](https://example.com/a.png)."
    )
    expected_html = str(render_markdown(sample_markdown))

    for url in (
        reverse("admin:home_profile_markdown_preview"),
        reverse("admin:home_profile_markdown_preview_object", args=[profile.pk]),
        reverse("admin:home_project_markdown_preview"),
        reverse("admin:home_project_markdown_preview_object", args=[project.pk]),
    ):
        with (
            patch.object(Profile, "save", side_effect=AssertionError("unexpected Profile.save")),
            patch.object(Project, "save", side_effect=AssertionError("unexpected Project.save")),
            patch.object(
                profile.profile_image.storage,
                "save",
                side_effect=AssertionError("unexpected storage write"),
            ),
            patch(
                "home.validators.Image.open",
                side_effect=AssertionError("unexpected Pillow decode"),
            ),
        ):
            response = admin_client.post(
                url,
                data=json.dumps({"markdown": sample_markdown}),
                content_type="application/json",
            )
        assert response.status_code == 200
        assert response.json()["html"] == expected_html

    profile.refresh_from_db()
    project.refresh_from_db()
    assert profile.bio == "Saved **bio**"
    assert project.detail_description == "Saved *description*"


@pytest.mark.django_db
def test_admin_preview_enforces_post_csrf_staff_and_model_and_object_permissions():
    project = Project.objects.create(
        title="Perm Project",
        date_completed=date(2025, 7, 1),
        detail_description="Initial",
    )
    add_url = reverse("admin:home_project_markdown_preview")
    obj_url = reverse("admin:home_project_markdown_preview_object", args=[project.pk])
    missing_url = reverse("admin:home_project_markdown_preview_object", args=[999999])

    # Anonymous user redirected to admin login.
    anon = Client()
    assert anon.post(add_url, data="{}", content_type="application/json").status_code == 302
    assert anon.post(obj_url, data="{}", content_type="application/json").status_code == 302

    # Non-staff user redirected to admin login.
    regular = User.objects.create_user(username="regular", password="test-password-123")
    regular_client = Client()
    regular_client.force_login(regular)
    assert (
        regular_client.post(add_url, data="{}", content_type="application/json").status_code
        == 302
    )

    # Staff without model permissions gets 403 (including on non-existent IDs; no 404 oracle).
    no_perm_staff = _make_staff_user("staff_none", Project, [])
    no_perm_client = Client()
    no_perm_client.force_login(no_perm_staff)
    assert (
        no_perm_client.post(
            add_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
        ).status_code
        == 403
    )
    with patch.object(
        ProjectAdmin, "get_object", side_effect=AssertionError("must not look up object")
    ):
        assert (
            no_perm_client.post(
                obj_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
            ).status_code
            == 403
        )
        assert (
            no_perm_client.post(
                missing_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
            ).status_code
            == 403
        )

    # Add-only staff can use add preview, not existing- or missing-object preview.
    add_only = _make_staff_user("staff_add", Project, ["add_project"])
    add_client = Client()
    add_client.force_login(add_only)
    assert (
        add_client.post(
            add_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
        ).status_code
        == 200
    )
    with patch.object(
        ProjectAdmin, "get_object", side_effect=AssertionError("must not look up object")
    ):
        assert (
            add_client.post(
                obj_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
            ).status_code
            == 403
        )
        assert (
            add_client.post(
                missing_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
            ).status_code
            == 403
        )

    # Change-only staff can use existing-object preview, not add preview.
    change_only = _make_staff_user("staff_change", Project, ["change_project"])
    change_client = Client()
    change_client.force_login(change_only)
    assert (
        change_client.post(
            add_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
        ).status_code
        == 403
    )
    assert (
        change_client.post(
            obj_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
        ).status_code
        == 200
    )
    # Non-existent object returns 404 only for staff with model change permission.
    assert (
        change_client.post(
            missing_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
        ).status_code
        == 404
    )
    # GET returns 405 Method Not Allowed.
    get_resp = change_client.get(obj_url)
    assert get_resp.status_code == 405
    assert get_resp.headers["Allow"] == "POST"

    # Object-specific permission denial is enforced after model-level check passes.
    with patch.object(
        ProjectAdmin,
        "has_change_permission",
        side_effect=lambda req, obj=None: obj is None,
    ) as perm_check:
        denied = change_client.post(
            obj_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
        )
        assert denied.status_code == 403
        assert perm_check.call_count == 2
        assert len(perm_check.call_args_list[0].args) == 1
        assert perm_check.call_args_list[1].args[1] == project

    # CSRF check is enforced on POST.
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(change_only)
    no_csrf = csrf_client.post(
        obj_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
    )
    assert no_csrf.status_code == 403

    change_page = csrf_client.get(reverse("admin:home_project_change", args=[project.pk]))
    csrf_token = change_page.cookies["csrftoken"].value
    with_csrf = csrf_client.post(
        obj_url,
        data=json.dumps({"markdown": "**ok**"}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf_token,
    )
    assert with_csrf.status_code == 200
    assert with_csrf.json()["html"] == "<p><strong>ok</strong></p>\n"


@pytest.mark.django_db
def test_admin_preview_bounds_request_body_before_parsing_and_unicode_markdown_limit(
    admin_client,
):
    url = reverse("admin:home_profile_markdown_preview")

    # Exact 100 KiB UTF-8 Unicode succeeds.
    exact_unicode = "🚀" * (MAX_MARKDOWN_BYTES // 4)
    ok_resp = admin_client.post(
        url,
        data=json.dumps({"markdown": exact_unicode}),
        content_type="application/json",
    )
    assert ok_resp.status_code == 200
    assert "🚀" in ok_resp.json()["html"]

    # 102,401 UTF-8 bytes Unicode rejected cleanly with 400.
    over_unicode = exact_unicode + "x"
    over_resp = admin_client.post(
        url,
        data=json.dumps({"markdown": over_unicode}),
        content_type="application/json",
    )
    assert over_resp.status_code == 400
    assert "100 KiB" in over_resp.json()["error"]

    # Request body larger than 1 MiB rejected before payload parsing (HTTP 413).
    huge_body = b"x" * (MAX_PREVIEW_REQUEST_BYTES + 1)
    with patch(
        "home.admin_markdown._extract_markdown_payload",
        side_effect=AssertionError("must not parse oversized body"),
    ):
        huge_resp = admin_client.post(
            url,
            data=huge_body,
            content_type="application/json",
        )
    assert huge_resp.status_code == 413
    assert "1 MiB" in huge_resp.json()["error"]

    # Invalid JSON / bad types rejected cleanly with 400.
    assert (
        admin_client.post(url, data=b"{not-json", content_type="application/json").status_code
        == 400
    )
    assert (
        admin_client.post(
            url, data=json.dumps({"markdown": 123}), content_type="application/json"
        ).status_code
        == 400
    )
    assert (
        admin_client.post(url, data=b"plain", content_type="text/plain").status_code == 400
    )


@pytest.mark.django_db
@pytest.mark.parametrize("model", ["profile", "project", "workflowblock"])
def test_excessively_nested_preview_json_returns_controlled_error(admin_client, model):
    preview_url = reverse(f"admin:home_{model}_markdown_preview")
    if model == "workflowblock":
        preview_url += "?mode=markdown"
    depth = 100_000
    body = (
        '{"markdown":"Private draft","nested":' + "[" * depth + "0" + "]" * depth + "}"
    )
    assert len(body) < MAX_PREVIEW_REQUEST_BYTES
    response = admin_client.post(
        preview_url, data=body, content_type="application/json"
    )
    assert response.status_code == 400
    assert response.json() == {"error": "Preview JSON is nested too deeply."}

    normal = admin_client.post(
        preview_url,
        data={"markdown": "#### Normal preview"},
        content_type="application/json",
    )
    assert (
        normal.status_code == 200 and "<h4>Normal preview</h4>" in normal.json()["html"]
    )


@pytest.mark.django_db
def test_admin_change_page_includes_saved_preview_fallback_and_form_rejects_oversized(
    admin_client,
):
    profile = Profile.objects.create(
        name="Fallback Owner",
        email="fallback@example.invalid",
        bio="## Saved Bio\n\nIncludes **strong** text.",
    )
    change_url = reverse("admin:home_profile_change", args=[profile.pk])
    page = admin_client.get(change_url)
    assert page.status_code == 200
    html = page.content.decode("utf-8")
    assert "<h2>Saved Bio</h2>" in html
    assert "<strong>strong</strong>" in html
    expected_preview_url = reverse(
        "admin:home_profile_markdown_preview_object", args=[profile.pk]
    )
    assert f'data-markdown-preview-url="{expected_preview_url}"' in html

    # Admin form rejects oversized UTF-8 Markdown with field validation error.
    over_unicode = ("ä" * (MAX_MARKDOWN_BYTES // 2)) + "!"
    post_resp = admin_client.post(
        change_url,
        {
            "name": profile.name,
            "email": profile.email,
            "bio": over_unicode,
            "_save": "Save",
        },
    )
    assert post_resp.status_code == 200
    assert "100 KiB" in post_resp.content.decode("utf-8")
    profile.refresh_from_db()
    assert profile.bio == "## Saved Bio\n\nIncludes **strong** text."


@pytest.mark.django_db
def test_profile_admin_object_permission_is_checked_on_existing_profile():
    profile = Profile.objects.create(
        name="Obj Perm", email="obj@example.invalid", bio="Hi"
    )
    url = reverse("admin:home_profile_markdown_preview_object", args=[profile.pk])
    missing_url = reverse("admin:home_profile_markdown_preview_object", args=[999999])

    # Unauthorized staff gets 403 (not 404) on missing Profile ID without object lookup.
    no_perm = _make_staff_user("profile_no_perm", Profile, [])
    no_perm_client = Client()
    no_perm_client.force_login(no_perm)
    with patch.object(
        ProfileAdmin, "get_object", side_effect=AssertionError("must not look up object")
    ):
        assert (
            no_perm_client.post(
                missing_url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
            ).status_code
            == 403
        )

    # Staff with model change permission is still gated by object-specific permission.
    staff = _make_staff_user("profile_editor", Profile, ["change_profile"])
    client = Client()
    client.force_login(staff)
    with patch.object(
        ProfileAdmin,
        "has_change_permission",
        side_effect=lambda req, obj=None: obj is None,
    ) as check:
        resp = client.post(
            url, data=json.dumps({"markdown": "hi"}), content_type="application/json"
        )
        assert resp.status_code == 403
        assert check.call_count == 2
        assert len(check.call_args_list[0].args) == 1
        assert check.call_args_list[1].args[1] == profile
