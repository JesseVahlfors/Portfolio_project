"""Guard dedicated PostgreSQL logins in the parallel CI job."""

import shlex
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from scripts.ci import pytest_worker_roles


class PytestWorkerRolesTests(unittest.TestCase):
    def test_workflow_loads_role_plugin_for_two_workers(self):
        path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "checks.yml"
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        commands = [
            shlex.split(step["run"])
            for step in workflow["jobs"]["django-postgres"]["steps"]
            if step.get("run", "").startswith("python -m pytest ")
        ]
        self.assertEqual(len(commands), 1)
        command = commands[0]
        options = list(zip(command, command[1:]))
        self.assertIn(("-n", "2"), options)
        self.assertIn(("-p", pytest_worker_roles.__name__), options)

    def test_configure_uses_the_login_for_each_worker_and_preserves_serial(self):
        cases = [
            (SimpleNamespace(), "portfolio_test"),
            (SimpleNamespace(workerinput={"workerid": "gw0"}), "portfolio_test_gw0"),
            (SimpleNamespace(workerinput={"workerid": "gw1"}), "portfolio_test_gw1"),
        ]
        for config, login in cases:
            with self.subTest(login=login):
                settings = SimpleNamespace(DATABASES={"default": {"USER": "portfolio_test"}})
                with patch.object(pytest_worker_roles, "settings", settings):
                    pytest_worker_roles.pytest_configure(config)
                self.assertEqual(settings.DATABASES["default"]["USER"], login)
