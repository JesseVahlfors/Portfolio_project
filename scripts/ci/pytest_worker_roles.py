"""Use the PostgreSQL login provisioned for each django-postgres worker."""

from django.conf import settings


def pytest_configure(config):
    worker = getattr(config, "workerinput", None)
    if worker is not None:
        # pytest-django separately adds the worker suffix to the test database.
        settings.DATABASES["default"]["USER"] = f"portfolio_test_{worker['workerid']}"
