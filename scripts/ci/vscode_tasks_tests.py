"""Protect the portable VS Code task configuration."""

import json
import re
import unittest
from pathlib import Path


class VSCodeTasksTests(unittest.TestCase):
    def test_tasks_have_no_windows_virtualenv_paths(self):
        path = Path(__file__).resolve().parents[2] / ".vscode" / "tasks.json"
        tasks = json.loads(path.read_text(encoding="utf-8"))["tasks"]
        for task in tasks:
            with self.subTest(task=task["label"]):
                config = json.dumps(task).replace("\\\\", "/")
                self.assertNotRegex(
                    config,
                    re.compile(r"(?:^|[^a-z0-9_])(?:\.venv|venv)/scripts\b", re.IGNORECASE),
                )
