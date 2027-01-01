"""Verify that pull request edits only rerun metadata validation."""

import unittest
from pathlib import Path

import yaml


WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def load_workflow(filename):
    # BaseLoader keeps GitHub Actions' "on" key as a string.
    return yaml.load((WORKFLOWS / filename).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


class WorkflowTriggersTests(unittest.TestCase):
    def test_checks_run_for_code_updates_and_master_pushes(self):
        workflow = load_workflow("checks.yml")
        self.assertEqual(set(workflow["on"]), {"pull_request", "push"})
        self.assertEqual(workflow["on"]["push"], {"branches": ["master"]})
        pull_request = workflow["on"]["pull_request"]
        self.assertEqual(pull_request["branches"], ["master"])
        self.assertCountEqual(pull_request["types"], ["opened", "synchronize", "reopened"])
        self.assertEqual(set(workflow["jobs"]), {"django-postgres", "static-build", "lint-and-docs"})

    def test_pr_format_runs_for_code_and_metadata_updates(self):
        filename = "pr-format.yml"
        self.assertTrue((WORKFLOWS / filename).is_file(), f"Missing dedicated {filename} workflow")
        workflow = load_workflow(filename)
        self.assertEqual(set(workflow["on"]), {"pull_request"})
        pull_request = workflow["on"]["pull_request"]
        self.assertEqual(pull_request["branches"], ["master"])
        self.assertCountEqual(pull_request["types"], ["opened", "edited", "synchronize", "reopened"])
        self.assertEqual(set(workflow["jobs"]), {"pr-format"})
        job = workflow["jobs"]["pr-format"]
        self.assertEqual(job.get("name", "pr-format"), "pr-format")
        self.assertEqual(job["permissions"], {"contents": "read", "issues": "read"})
        self.assertIn("python -m scripts.ci.pr_format", [step.get("run") for step in job["steps"]])
