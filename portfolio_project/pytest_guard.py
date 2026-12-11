"""Reject settings overrides before pytest-django initializes Django."""

import pytest


@pytest.hookimpl(wrapper=True)
def pytest_load_initial_conftests(early_config):
    if early_config.known_args_namespace.ds != "portfolio_project.settings.test":
        raise pytest.UsageError("Portfolio pytest requires portfolio_project.settings.test.")
    return (yield)
