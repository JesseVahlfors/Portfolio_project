"""Exercise the advisory policy with local inventories and scan results."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.ci.dependency_audit import main

PINS = "Docutils==0.21.2\nPillow==13.0.0\npytest_django==4.11.1\n"


def result(name, version, *advisories):
    return {"name": name, "version": version, "vulns": [{"id": advisory} for advisory in advisories]}


def tracked_findings():
    return [
        result("docutils", "0.21.2", "CVE-2026-144963", "CVE-2026-144966"),
        result("pillow", "13.0.0", "CVE-2026-137940"),
        result("pytest-django", "4.11.1"),
    ]


class DependencyAuditTests(unittest.TestCase):
    def run_audit(self, dependencies, *, status=1, pins=PINS, raw_report=None):
        with TemporaryDirectory() as directory:
            installed = Path(directory) / "installed.txt"
            report = Path(directory) / "audit.json"
            installed.write_text(pins, encoding="utf-8")
            if raw_report is not None:
                report.write_text(raw_report, encoding="utf-8")
            elif dependencies is not None:
                report.write_text(json.dumps({"dependencies": dependencies}), encoding="utf-8")
            with patch("sys.argv", ["dependency_audit", str(installed), str(report), str(status)]):
                main()

    def test_exact_tracked_findings_are_reported_and_allowed(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.run_audit(tracked_findings())
        log = output.getvalue()
        self.assertIn("Audited 3 installed project packages. Found 3 advisories.", log)
        self.assertEqual(log.count("Tracked by #186 for docutils==0.21.2"), 2)
        self.assertIn("Tracked by #187 for pillow==13.0.0", log)
        for advisory in ("CVE-2026-144963", "CVE-2026-144966", "CVE-2026-137940"):
            self.assertIn(advisory, log)

    def test_report_with_no_findings_passes(self):
        rows = [result("docutils", "0.21.2"), result("pillow", "13.0.0"), result("pytest-django", "4.11.1")]
        with redirect_stdout(io.StringIO()):
            self.run_audit(rows, status=0)

    def test_new_advisory_on_tracked_package_fails_and_is_visible(self):
        rows = tracked_findings()
        rows[0]["vulns"].append({"id": "SYNTHETIC-NEW"})
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaisesRegex(SystemExit, "Unexpected advisories: SYNTHETIC-NEW"):
            self.run_audit(rows)
        self.assertIn('Unexpected advisory for docutils==0.21.2: {"id": "SYNTHETIC-NEW"}', output.getvalue())

    def test_tracked_advisory_on_a_different_version_fails(self):
        rows = tracked_findings()
        rows[0]["version"] = "0.21.1"
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(SystemExit, "Unexpected advisories: CVE-2026-144963"):
            self.run_audit(rows, pins=PINS.replace("0.21.2", "0.21.1"))

    def test_incomplete_report_fails(self):
        cases = (
            (tracked_findings()[:2], "Missing scan results for pytest-django"),
            ([*tracked_findings()[:2], {"name": "pytest-django", "skip_reason": "request failed"}], "request failed"),
            ([*tracked_findings()[:2], result("pytest-django", "4.11.0")], "Expected pytest-django==4.11.1"),
            ([*tracked_findings()[:2], result("unrelated", "4.11.1")], "Unexpected or duplicate result for unrelated"),
            ([*tracked_findings()[:2], result("pillow", "13.0.0")], "Unexpected or duplicate result for pillow"),
        )
        for rows, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(SystemExit, reason):
                self.run_audit(rows)

    def test_scanner_errors_fail(self):
        with self.assertRaisesRegex(SystemExit, "Audit failed or is incomplete"):
            self.run_audit(None)
        with self.assertRaisesRegex(SystemExit, "Audit failed or is incomplete"):
            self.run_audit(None, raw_report="broken json")
        with self.assertRaisesRegex(SystemExit, "Unexpected scanner exit status 2"):
            self.run_audit(tracked_findings(), status=2)
        with self.assertRaisesRegex(SystemExit, "exit status 0 disagrees"):
            self.run_audit(tracked_findings(), status=0)


if __name__ == "__main__":
    unittest.main()
