"""Offline tests of the verifier CLI and its outer Workflow cleanup."""

from unittest.mock import Mock

import pytest
from django.core.files.storage import storages
from django.test import utils as django_test_utils

from home.models import WORKFLOW_IMAGE_PREFIX
from scripts import verify_b2_storage as verifier

CONFIRM = "--confirm-isolated-b2-test"
WORKFLOW = "--verify-workflow"
TRACKED = tuple(
    f"{WORKFLOW_IMAGE_PREFIX}{label}.png" for label in ("first", "second", "third")
)
UNTRACKED = f"{WORKFLOW_IMAGE_PREFIX}untracked.png"


@pytest.fixture
def isolated_run(monkeypatch):
    config = verifier.IsolatedB2Config(
        bucket_name="isolated-test",
        key_id="fake-id",
        key="fake-secret",
        region_name="us-west-002",
        prefix="media/isolated-test/",
        forbidden_buckets=frozenset({"isolated-control"}),
    )
    loader = Mock(return_value=config)
    isolation = Mock(
        return_value={
            "bucket_name": config.bucket_name,
            "capabilities": ["deleteFiles", "readFiles", "writeFiles"],
        }
    )
    profile = Mock(
        return_value={
            "run_prefix": f"{config.prefix}profile-run/",
            "initial_full_key": f"{config.prefix}profile-run/first.png",
            "replacement_full_key": f"{config.prefix}profile-run/second.png",
        }
    )
    monkeypatch.setattr(verifier, "load_isolated_config", loader)
    monkeypatch.setattr(verifier, "_setup_django", Mock())
    monkeypatch.setattr(verifier, "verify_credential_isolation", isolation)
    monkeypatch.setattr(verifier, "verify_django_storage_lifecycle", profile)
    monkeypatch.setattr(
        verifier.boto3,
        "client",
        Mock(side_effect=AssertionError("unexpected network client")),
    )
    return config, loader, isolation, profile


def assert_profile_reported(output):
    assert "Verified B2 credential isolation for bucket 'isolated-test'" in output
    assert (
        "Verified upload, copy-only preservation, replacement, readback, and cleanup"
        in output
    )
    assert (
        "Initial key (deleted on replace): media/isolated-test/profile-run/first.png"
        in output
    )
    assert (
        "Replacement key (deleted on clear): media/isolated-test/profile-run/second.png"
        in output
    )


def test_existing_confirmation_still_selects_only_profile(
    isolated_run, monkeypatch, capsys
):
    config, loader, isolation, profile = isolated_run
    workflow = Mock()
    monkeypatch.setattr(verifier, "verify_django_workflow_lifecycle", workflow)
    assert verifier.main([CONFIRM]) == 0
    loader.assert_called_once_with()
    isolation.assert_called_once_with(config)
    profile.assert_called_once_with(config)
    workflow.assert_not_called()
    out, err = capsys.readouterr()
    assert_profile_reported(out)
    assert "Verified Workflow" not in out
    assert err == ""


def test_workflow_opt_in_still_requires_isolated_b2_confirmation(isolated_run, capsys):
    _, loader, isolation, profile = isolated_run
    assert verifier.main([WORKFLOW]) == 2
    loader.assert_not_called()
    isolation.assert_not_called()
    profile.assert_not_called()
    assert CONFIRM in capsys.readouterr().err


def test_failed_isolation_prevents_both_lifecycles(isolated_run, monkeypatch, capsys):
    _, _, isolation, profile = isolated_run
    isolation.side_effect = verifier.B2IsolationError(
        "isolated control bucket check failed"
    )
    workflow = Mock()
    monkeypatch.setattr(verifier, "verify_django_workflow_lifecycle", workflow)
    assert verifier.main([CONFIRM, WORKFLOW]) == 1
    profile.assert_not_called()
    workflow.assert_not_called()
    out, err = capsys.readouterr()
    assert out == ""
    assert "isolated control bucket check failed" in err


@pytest.mark.parametrize("failure", [None, "delete", "absence", "exercise", "teardown"])
def test_explicit_workflow_run_cleans_every_tracked_key_and_reports_verdict(
    isolated_run, monkeypatch, capsys, failure
):
    config, _, isolation, profile = isolated_run
    events = []
    objects = {UNTRACKED, *TRACKED}
    old_database_config = object()

    class OfflineStorage:
        def delete(self, key):
            events.append(("delete", key))
            if failure == "delete" and key == TRACKED[0]:
                raise OSError("offline deletion failure")
            objects.remove(key)

        def exists(self, key):
            events.append(("probe", key))
            if failure == "absence" and key == TRACKED[0]:
                raise PermissionError("offline authorization failure")
            return key in objects

    offline_storage = OfflineStorage()

    def create_storage(params):
        assert params["OPTIONS"]["bucket_name"] == config.bucket_name
        prefix = params["OPTIONS"]["location"]
        assert prefix.startswith(config.prefix) and prefix != config.prefix
        assert prefix != profile.return_value["run_prefix"]
        events.append(("prefix", prefix))
        return offline_storage

    def setup(**kwargs):
        isolation.assert_called_once_with(config)
        profile.assert_called_once_with(config)
        events.append(("setup", old_database_config))
        return old_database_config

    def exercise(storage, tracked):
        assert storage is offline_storage
        tracked.extend((*TRACKED, TRACKED[0]))
        if failure == "exercise":
            raise RuntimeError("offline exercise failure")

    def teardown(database_config, **kwargs):
        events.append(("teardown", database_config))
        if failure == "teardown":
            raise OSError("offline database teardown failure")

    monkeypatch.setattr(storages, "create_storage", create_storage)
    monkeypatch.setattr(django_test_utils, "setup_databases", setup)
    monkeypatch.setattr(django_test_utils, "teardown_databases", teardown)
    monkeypatch.setattr(verifier, "_verify_workflow_storage", exercise)

    assert verifier.main([CONFIRM, WORKFLOW]) == (0 if failure is None else 1)
    assert events[0] == ("setup", old_database_config)
    event, run_prefix = events[1]
    assert event == "prefix"
    expected_cleanup = []
    for key in TRACKED:
        expected_cleanup.append(("delete", key))
        if failure != "delete" or key != TRACKED[0]:
            expected_cleanup.append(("probe", key))
    assert events[2:] == [*expected_cleanup, ("teardown", old_database_config)]
    assert objects == ({UNTRACKED, TRACKED[0]} if failure == "delete" else {UNTRACKED})

    out, err = capsys.readouterr()
    assert_profile_reported(out)
    if failure is None:
        assert "Verified Workflow" in out and run_prefix in out
        assert err == ""
    else:
        assert "Verified Workflow" not in out
        assert "Workflow B2 verification failed" in err
    if failure in {"delete", "absence"}:
        assert "cleanup could not be verified" in err
        assert f"{run_prefix}{TRACKED[0]}" in err
