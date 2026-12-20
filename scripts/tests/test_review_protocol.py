"""Synthetic records and packet views for offline protocol regression tests."""

import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import validate_review_protocol as validator

BASE = "a" * 40
HEAD = "b" * 40
FULL = {"kind": "full", "description": "Review the toy change", "excluded_checks": []}
FOCUSED = {"kind": "focused", "description": "Check the toy correction", "excluded_checks": ["Other work"]}
TIMING = {"start": "2026-01-01T10:00:00+00:00", "end": "2026-01-01T10:00:01+00:00",
          "elapsed_seconds": 1}


def round_example():
    record = {
        "protocol_version": "0.3.0", "base_sha": BASE, "head_sha": HEAD,
        "packet_identity": "toy-packet", "round_id": "toy-round", "selected_mode": "Dual",
        "routing_rationale": "Synthetic example requiring both axes",
        "required_axes": ["contract", "adversarial"], "required_scope": FULL,
        "isolation_requirement": "independent", "authorized_attempt_budget": 2,
        "authorization_reference": "synthetic-control-reference",
        "attempts": [], "reused_records": [], "external_coverage": [], "role_records": [],
        "execution_status": "complete", "evidence_mode": "static-only", "timing": TIMING,
        "missing_required_coverage": [], "severity_counts": {}, "scenarios_examined": [],
        **{key: [] for key in validator.BUCKETS},
    }
    for axis in record["required_axes"]:
        role = axis + "-reviewer"
        common = {
            "attempt_id": axis + "-attempt", "timing": TIMING, "execution_context": "independent",
            "execution_status": "complete", "packet_identity": axis + "-view",
        }
        record["attempts"].append({
            **common, "assigned_roles": [role], "assigned_scope": FULL, "outcome": "Synthetic completion",
        })
        record["role_records"].append({
            **common, "protocol_version": "0.3.0", "base_sha": BASE, "head_sha": HEAD,
            "round_id": record["round_id"], "role": role, "review_scope": FULL,
            "files_inspected": ["files_at_head/toy.txt"], "evidence_mode": "static-only",
            "verification_commands": [], "scenarios_examined": [],
            **{key: [] for key in validator.BUCKETS},
        })
    return copy.deepcopy(record)


def json_file(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def combined_example(mode="Combined", review_scope=FULL):
    record = round_example()
    attempt = record["attempts"][0]
    attempt.update(assigned_roles=["contract-reviewer", "adversarial-reviewer"],
                   execution_context="combined", assigned_scope=review_scope)
    for report in record["role_records"]:
        report.update(attempt_id=attempt["attempt_id"], packet_identity=attempt["packet_identity"],
                      execution_context="combined", review_scope=review_scope)
    record.update(selected_mode=mode, required_scope=review_scope, isolation_requirement="none",
                  attempts=[attempt], authorized_attempt_budget=1)
    return record


def finding_example():
    return {
        "id": "ADV-01", "criterion_or_lens": "Input handling", "title": "Synthetic issue",
        "location": "toy.txt:1", "evidence_and_reachability": "Toy input reaches the parser",
        "impact": "Toy input is rejected", "fix_direction": "Check the expected input",
        "advisory_impact": "medium",
    }


def hypothesis_example():
    return {"id": "HYP-01", "location": "toy.txt:1", "suspected_risk": "Toy input may be rejected",
            "missing_evidence": "Parser behavior unavailable"}


def pinned_repo(root):
    repo = root / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()

    git("init", "--quiet")
    git("config", "core.autocrlf", "false")
    git("config", "user.name", "Synthetic")
    git("config", "user.email", "synthetic@example.invalid")
    git("config", "commit.gpgsign", "false")
    (repo / "AGENTS.md").write_bytes(b"Keep changes in scope.\n")
    (repo / "toy.txt").write_bytes(b"Toy base\n")
    git("add", ".")
    git("commit", "-qm", "Synthetic base")
    base = git("rev-parse", "HEAD")
    (repo / "toy.txt").write_bytes(b"Toy prior head\n")
    git("commit", "-qam", "Synthetic prior head")
    (repo / "toy.txt").write_bytes(b"Toy change\n")
    git("commit", "-qam", "Synthetic head")
    return repo, base, git("rev-parse", "HEAD")


def view_example(root, report):
    root.mkdir()
    files = {
        "task-goal.md": b"Check a synthetic text change.\n",
        "constraints/AGENTS.md": b"Keep changes in scope.\n",
        "diff.patch": b"",
        "files_at_head/toy.txt": b"Toy change\n",
        "ci-summary.json": json.dumps({"head_sha": report["head_sha"], "checks": []}).encode(),
    }
    if report["role"] == "contract-reviewer":
        files["pr-metadata.md"] = b"Synthetic PR metadata\n"
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    manifest = {
        **{key: report[key] for key in ("base_sha", "head_sha", "packet_identity", "protocol_version")},
        "change_id": "toy-change", "included_files": list(files), "missing_artifacts": [],
        "truncated_artifacts": [], "deliberate_omissions": [], "scope_limitations": [],
        "source_identifiers": [
            {"source": "synthetic-local-repo", "commit_sha": report[key], "provenance": "supplied"}
            for key in ("base_sha", "head_sha")
        ],
        "changed_files": [{"path": "toy.txt", "status": "modified", "additions": 1, "deletions": 1}],
    }
    json_file(root / "manifest.json", manifest)
    return manifest


class RoundTests(unittest.TestCase):
    def setUp(self):
        self.record = round_example()

    def validate(self):
        return validator.validate_round(self.record, BASE, HEAD)

    def test_complete_dual(self):
        self.assertEqual(len(self.validate()), 2)

    def test_severity_counts_allow_zeros_but_require_exact_positive_totals(self):
        self.record["confirmed_defects"] = [
            {**finding_example(), "source": "synthetic role", "severity": "Repository-specific"},
        ]
        for counts in ({"Repository-specific": 1}, {"Repository-specific": 1, "Another severity": 0}):
            with self.subTest(counts=counts):
                self.record["severity_counts"] = counts
                self.validate()
        for counts in ({}, {"Repository-specific": 0}, {"Repository-specific": 2},
                       {"Repository-specific": 1, "Another severity": 1},
                       {"Repository-specific": 1, "Another severity": -1},
                       {"Repository-specific": 1, "Another severity": False},
                       {"Repository-specific": 1, "Another severity": 0.0}):
            with self.subTest(counts=counts):
                self.record["severity_counts"] = counts
                with self.assertRaisesRegex(ValueError, "severity counts disagree"):
                    self.validate()

    def test_roles_use_advisory_impact_and_only_consolidation_assigns_severity(self):
        report = self.record["role_records"][1]
        report["confirmed_defects"] = [finding_example()]
        report["unverified_hypotheses"] = [hypothesis_example()]
        self.record["confirmed_defects"] = [
            {**finding_example(), "source": "synthetic role", "severity": "Blocking"},
        ]
        self.record["severity_counts"] = {"Blocking": 1}
        self.validate()
        for bucket in ("confirmed_defects", "unverified_hypotheses"):
            with self.subTest(bucket=bucket):
                report[bucket][0]["severity"] = None
                with self.assertRaisesRegex(ValueError, "final severity"):
                    self.validate()
                del report[bucket][0]["severity"]

    def test_reuse_requires_a_valid_prior_round_and_allows_earlier_sources(self):
        report = self.record["role_records"][0]
        report["round_id"] = "earlier-round"
        self.record["attempts"].pop(0)
        entry = {key: report[key] for key in ("round_id", "attempt_id", "role", "packet_identity", "review_scope")}
        self.record["reused_records"] = [{**entry, "eligibility_justification": "Synthetic same view"}]
        self.record["prior_round_id"] = "immediately-prior-round"
        self.validate()
        for bad in (None, " ", self.record["round_id"]):
            with self.subTest(prior=bad):
                self.record["prior_round_id"] = bad
                with self.assertRaises(ValueError):
                    self.validate()
        del self.record["prior_round_id"]
        with self.assertRaisesRegex(ValueError, "prior_round_id"):
            self.validate()

    def test_attempt_and_role_elapsed_times_allow_one_second_of_precision(self):
        for row_type in ("attempts", "role_records"):
            row = self.record[row_type][0]
            row["timing"] = {"start": "2026-01-01T10:00:00Z", "end": "2026-01-01T12:00:01+02:00",
                             "elapsed_seconds": 2}
            self.validate()
            with self.subTest(row_type=row_type):
                row["timing"]["elapsed_seconds"] = 99999
                with self.assertRaisesRegex(ValueError, "elapsed_seconds disagrees"):
                    self.validate()
            row["timing"] = TIMING.copy()

    def test_partitioned_role_inspection_honors_view_boundaries_without_files(self):
        contract, adversarial = self.record["role_records"]
        contract["files_inspected"] = ["pr-metadata.md:2"]
        self.validate()
        for path in ("pr-metadata.md:2", "files_at_head/nested/PR-METADATA.md",
                     "Read `nested/other-role-conclusions.md`", "delta.patch"):
            with self.subTest(path=path):
                adversarial["files_inspected"] = [path]
                with self.assertRaisesRegex(ValueError, "prohibited evidence.*files_inspected"):
                    self.validate()
        contract["files_inspected"] = ["constraints/external-review-output.md"]
        with self.assertRaisesRegex(ValueError, "prohibited evidence.*files_inspected"):
            self.validate()

    def test_unified_role_inspection_allows_mode_specific_inputs(self):
        for mode, review_scope, inspected in (
            ("Combined", FULL, ["pr-metadata.md:2"]),
            ("Focused Re-Review", FOCUSED, ["pr-metadata.md", "delta.patch", "prior-required-corrections.md"]),
        ):
            with self.subTest(mode=mode):
                self.record = combined_example(mode, review_scope)
                self.record["role_records"][1]["files_inspected"] = inspected
                self.validate()

    def test_partitioned_roles_cannot_share_packet_identity_without_views(self):
        for packet in ("contract-view", "CONTRACT-VIEW"):
            with self.subTest(packet=packet):
                self.record["role_records"][1]["packet_identity"] = packet
                self.record["attempts"][1]["packet_identity"] = packet
                with self.assertRaisesRegex(ValueError, "distinct views"):
                    self.validate()

    def test_dual_and_full_single_axis_require_independence_in_ledger(self):
        self.record["isolation_requirement"] = "none"
        with self.subTest(mode="Dual"), self.assertRaisesRegex(ValueError, "requires independent isolation"):
            self.validate()
        self.record.update(selected_mode="Single-Axis", attempts=self.record["attempts"][:1],
                           role_records=self.record["role_records"][:1], execution_status="incomplete",
                           missing_required_coverage=["adversarial"])
        with self.subTest(mode="Single-Axis"), self.assertRaisesRegex(ValueError, "requires independent isolation"):
            self.validate()

    def test_focused_scope_cannot_be_used_by_combined_or_single_axis(self):
        self.record = combined_example(review_scope=FOCUSED)
        with self.subTest(mode="Combined"), self.assertRaisesRegex(ValueError, "focused scope requires"):
            self.validate()
        self.record = round_example()
        self.record.update(selected_mode="Single-Axis", required_scope=FOCUSED, required_axes=["contract"],
                           attempts=self.record["attempts"][:1], role_records=self.record["role_records"][:1])
        self.record["attempts"][0]["assigned_scope"] = FOCUSED
        self.record["role_records"][0]["review_scope"] = FOCUSED
        with self.subTest(mode="Single-Axis"), self.assertRaisesRegex(ValueError, "focused scope requires"):
            self.validate()

    def test_audit_preserves_role_outcome_when_consolidation_downgrades_or_discards(self):
        report = self.record["role_records"][1]
        report["confirmed_defects"] = [finding_example()]
        scenario = {"surface": "input", "scenario": "toy value", "locations": ["toy.txt:1"],
                    "outcome": "defect_found", "finding_ids": ["ADV-01"]}
        report["scenarios_examined"] = [scenario]
        audit = {**scenario, **{key: report[key] for key in ("role", "attempt_id", "round_id")}}
        self.record["scenarios_examined"] = [audit]
        for disposition, links in (("downgraded", ["HYP-01"]), ("discarded", [])):
            with self.subTest(disposition=disposition):
                entry = {"disposition": disposition, "reason": "Consolidation checked the toy claim"}
                if links:
                    entry["finding_id"] = links[0]
                audit.update(finding_ids=links, finding_dispositions={"ADV-01": entry})
                self.record["unverified_hypotheses"] = (
                    [{**hypothesis_example(), "source": "adversarial-reviewer"}] if links else []
                )
                self.validate()
                self.assertEqual(report["scenarios_examined"][0]["finding_ids"], ["ADV-01"])
                audit["finding_dispositions"] = {"ADV-99": entry}
                with self.assertRaisesRegex(ValueError, "disposition keys"):
                    self.validate()
                audit["finding_dispositions"] = {"ADV-01": {**entry, "finding_id": "ADV-99"}}
                with self.assertRaisesRegex(ValueError, "disposition"):
                    self.validate()
                del audit["finding_dispositions"]
                with self.assertRaisesRegex(ValueError, "invalid scenario finding link"):
                    self.validate()

    def test_scenario_dispositions_can_map_mixed_finding_buckets(self):
        report = self.record["role_records"][1]
        report["confirmed_defects"] = [finding_example(), {**finding_example(), "id": "ADV-02"}]
        scenario = {"surface": "input", "scenario": "toy values", "locations": ["toy.txt:1"],
                    "outcome": "defect_found", "finding_ids": ["ADV-01", "ADV-02"]}
        report["scenarios_examined"] = [scenario]
        self.record["confirmed_defects"] = [{**finding_example(), "id": "CONSOLIDATED-01", "source": "ADV-01"}]
        self.record["unverified_hypotheses"] = [{**hypothesis_example(), "source": "ADV-02"}]
        audit = {
            **scenario, **{key: report[key] for key in ("role", "attempt_id", "round_id")},
            "finding_ids": ["CONSOLIDATED-01", "HYP-01"],
            "finding_dispositions": {
                "ADV-01": {"disposition": "confirmed", "finding_id": "CONSOLIDATED-01"},
                "ADV-02": {"disposition": "downgraded", "finding_id": "HYP-01", "reason": "Missing trace"},
            },
        }
        self.record["scenarios_examined"] = [audit]
        self.validate()
        audit["finding_ids"].remove("HYP-01")
        with self.assertRaisesRegex(ValueError, "disposition targets disagree"):
            self.validate()

    def test_focused_round_reports_missing_required_scope(self):
        self.record = combined_example("Focused Re-Review", FOCUSED)
        self.assertEqual(len(self.validate()), 2)
        self.record["required_scope"] = FULL
        with self.assertRaisesRegex(ValueError, "unmet required axes"):
            self.validate()
        self.record.update(execution_status="incomplete",
                           missing_required_coverage=["contract", "adversarial"])
        self.assertEqual(len(self.validate()), 2)

    def test_nonempty_findings_validate_ids_attribution_and_severity_counts(self):
        report = self.record["role_records"][1]
        report["confirmed_defects"] = [finding_example()]
        report["unverified_hypotheses"] = [hypothesis_example()]
        source = "adversarial-reviewer/adversarial-attempt"
        self.record["confirmed_defects"] = [{**finding_example(), "source": source, "severity": "Blocking"}]
        self.record["unverified_hypotheses"] = [{**hypothesis_example(), "source": source}]
        self.record["severity_counts"] = {"Blocking": 1}
        self.validate()
        report["unverified_hypotheses"][0]["id"] = "ADV-01"
        with self.assertRaisesRegex(ValueError, "duplicate finding ID"):
            self.validate()
        report["unverified_hypotheses"][0]["id"] = "HYP-01"
        for bucket in ("confirmed_defects", "unverified_hypotheses"):
            with self.subTest(bucket=bucket):
                del self.record[bucket][0]["source"]
                with self.assertRaisesRegex(ValueError, "missing field: source"):
                    self.validate()
                self.record[bucket][0]["source"] = source
        self.record["severity_counts"]["Blocking"] = 2
        with self.assertRaisesRegex(ValueError, "severity counts disagree"):
            self.validate()

    def test_local_test_evidence_agrees_with_commands_and_round(self):
        report = self.record["role_records"][0]
        report["evidence_mode"] = self.record["evidence_mode"] = "static+local-tests"
        command = {"command": "run-toy-tests", "exit_code": 0}
        report["verification_commands"] = [command]
        self.validate()
        for value in ("0", True):
            with self.subTest(exit_code=value):
                command["exit_code"] = value
                with self.assertRaisesRegex(ValueError, "invalid command exit code"):
                    self.validate()
        command["exit_code"] = 0
        self.record["evidence_mode"] = "static-only"
        with self.assertRaisesRegex(ValueError, "round evidence mode disagrees"):
            self.validate()
        self.record["evidence_mode"] = "static+local-tests"
        report["verification_commands"] = []
        with self.assertRaisesRegex(ValueError, "verification commands contradict evidence mode"):
            self.validate()

    def test_external_advisory_items_match_their_coverage_entry(self):
        entry = {"source": "synthetic-external", "head_sha": HEAD, "covered_axis": "adversarial",
                 "status": "complete", "review_scope": FULL, "independent": True,
                 "coverage_evidence": "Toy attestation"}
        item = {**{key: entry[key] for key in ("source", "head_sha", "covered_axis", "status")},
                "location": "toy.txt:1", "claim": "Toy parser behavior", "advisory_impact": "unknown"}
        self.record.update(selected_mode="Single-Axis", attempts=self.record["attempts"][:1],
                           role_records=self.record["role_records"][:1],
                           external_coverage=[{**entry, "items": [item]}])
        self.validate()
        for field, value in (("source", "different"), ("head_sha", BASE),
                             ("covered_axis", "contract"), ("status", "stale")):
            with self.subTest(field=field):
                item[field] = value
                with self.assertRaisesRegex(ValueError, f"external advisory {field} mismatch"):
                    self.validate()
                item[field] = entry[field]
        item["advisory_impact"] = "critical"
        with self.assertRaisesRegex(ValueError, "invalid advisory_impact"):
            self.validate()

    def test_combined_counts_one_dispatch_for_two_reports(self):
        first, second = self.record["role_records"]
        second.update(attempt_id=first["attempt_id"], packet_identity=first["packet_identity"])
        for role in (first, second):
            role["execution_context"] = "combined"
        attempt = self.record["attempts"][0]
        attempt.update(assigned_roles=[first["role"], second["role"]], execution_context="combined")
        self.record.update(selected_mode="Combined", isolation_requirement="none", attempts=[attempt],
                           authorized_attempt_budget=1)
        self.assertEqual(len(self.validate()), 2)
        self.record["isolation_requirement"] = "independent"
        with self.assertRaisesRegex(ValueError, "unmet required axes"):
            self.validate()

    def test_exhausted_budget_counts_failed_attempts(self):
        self.record["authorized_attempt_budget"] = 1
        self.record["attempts"][0].update(execution_status="failed", execution_context="unknown")
        self.record["role_records"].pop(0)
        with self.assertRaisesRegex(ValueError, "attempt budget exceeded"):
            self.validate()
        self.record["attempts"].pop()
        self.record.update(role_records=[], execution_status="failed",
                           missing_required_coverage=["contract", "adversarial"])
        self.assertEqual(self.validate(), [])

    def test_failed_or_missing_role_cannot_pass(self):
        self.record["role_records"].pop()
        with self.assertRaisesRegex(ValueError, "attempt status disagrees"):
            self.validate()
        self.record["attempts"][1]["execution_status"] = "failed"
        with self.assertRaisesRegex(ValueError, "unmet required axes"):
            self.validate()
        self.record.update(missing_required_coverage=["adversarial"], execution_status="incomplete")
        self.assertEqual(len(self.validate()), 1)

    def test_simulated_dual_cannot_pass(self):
        for row in self.record["role_records"] + self.record["attempts"]:
            row["execution_context"] = "simulated-isolation"
        with self.assertRaisesRegex(ValueError, "unmet required axes"):
            self.validate()

    def test_narrowed_role_does_not_cover_full_axis(self):
        narrow = {"kind": "narrowed", "description": "Check wording", "excluded_checks": ["CI"]}
        self.record["role_records"][0]["review_scope"] = narrow
        self.record["attempts"][0]["assigned_scope"] = narrow
        with self.assertRaisesRegex(ValueError, "unmet required axes"):
            self.validate()
        self.record.update(selected_mode="Single-Axis", required_scope=narrow, required_axes=["contract"],
                           role_records=self.record["role_records"][:1], attempts=self.record["attempts"][:1])
        self.assertEqual(len(self.validate()), 1)

    def test_external_axis_must_be_current_and_complete(self):
        external = {"source": "synthetic-external", "head_sha": HEAD, "covered_axis": "adversarial",
                    "status": "complete", "review_scope": FULL, "independent": True,
                    "coverage_evidence": "Synthetic attestation", "items": []}
        self.record.update(selected_mode="Single-Axis", role_records=self.record["role_records"][:1],
                           attempts=self.record["attempts"][:1], external_coverage=[external])
        self.assertEqual(len(self.validate()), 1)
        for key, value in (("head_sha", BASE), ("status", "stale"), ("independent", False),
                           ("covered_axis", "contract")):
            with self.subTest(key=key):
                self.record["external_coverage"] = [{**external, key: value}]
                with self.assertRaisesRegex(ValueError, "unmet required axes"):
                    self.validate()

    def test_reuse_needs_original_eligible_record(self):
        report = self.record["role_records"][0]
        report["round_id"] = "previous-round"
        self.record["prior_round_id"] = "previous-round"
        self.record["attempts"].pop(0)
        entry = {key: report[key] for key in ("round_id", "attempt_id", "role", "packet_identity",
                                             "review_scope")}
        self.record["reused_records"] = [{**entry, "eligibility_justification": "Synthetic same view"}]
        self.assertEqual(len(self.validate()), 2)
        report["packet_identity"] = "different-view"
        with self.assertRaisesRegex(ValueError, "ineligible reused"):
            self.validate()

    def test_wrong_head_or_missing_canonical_field(self):
        report = self.record["role_records"][0]
        report["head_sha"] = BASE
        with self.assertRaisesRegex(ValueError, "SHA mismatch"):
            self.validate()
        report["head_sha"] = HEAD
        del report["verification_commands"]
        with self.assertRaisesRegex(ValueError, "missing field: verification_commands"):
            self.validate()

    def test_scenario_audit_preserves_attribution_and_links(self):
        adversarial = self.record["role_records"][1]
        item = {"surface": "input", "scenario": "empty value", "locations": ["toy.txt:1"],
                "outcome": "no_defect_found", "finding_ids": []}
        adversarial["scenarios_examined"] = [item]
        with self.assertRaisesRegex(ValueError, "audit dropped"):
            self.validate()
        self.record["scenarios_examined"] = [{
            **item, **{key: adversarial[key] for key in ("role", "attempt_id", "round_id")},
        }]
        self.validate()
        item["finding_ids"] = ["ADV-404"]
        with self.assertRaisesRegex(ValueError, "invalid scenario finding link"):
            self.validate()


class PackageAndViewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_partitioned_manifest_rejects_prohibited_paths_in_all_limitation_fields(self):
        report = round_example()["role_records"][1]
        report.update(execution_status="incomplete", evidence_limitations=["CI was unavailable"])
        view = self.root / "view"
        original = view_example(view, report)
        for field in ("missing_artifacts", "truncated_artifacts", "deliberate_omissions", "scope_limitations"):
            valid = {**original, field: ["External-review material was excluded from this assignment."]}
            json_file(view / "manifest.json", valid)
            validator.validate_view(view, report, "Dual")
            for entry in ("Excluded archived/prior-required-corrections.md, per scope.",
                          "Names excluded: [external-review-output.md]", "See `folder\\PR-Metadata.md`.",
                          "Omitted (other-role-conclusions.md).", "Removed pr-metadata.md."):
                with self.subTest(field=field, entry=entry):
                    json_file(view / "manifest.json", {**valid, field: [entry]})
                    with self.assertRaisesRegex(ValueError, "view manifest identifies prohibited evidence"):
                        validator.validate_view(view, report, "Dual")

    def test_adversarial_nested_pr_metadata_requires_verified_source(self):
        repo, base, _ = pinned_repo(self.root)
        filename = "notes/pr-metadata.md"
        path = repo / filename
        path.parent.mkdir()
        path.write_bytes(b"Repository file about its own API\n")
        for args in (("add", filename), ("commit", "-qm", "Synthetic repository document")):
            subprocess.check_call(["git", "-C", str(repo), *args])
        head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"]).decode().strip()
        name = f"files_at_head/{filename}"
        record = round_example()
        for row in [record, *record["role_records"]]:
            row.update(base_sha=base, head_sha=head)
        views = self.root / "views"
        views.mkdir()
        for report in record["role_records"]:
            view = views / report["packet_identity"]
            manifest = view_example(view, report)
            (view / name).parent.mkdir()
            (view / name).write_bytes(path.read_bytes())
            (view / "diff.patch").write_bytes(validator.pinned_diff(repo, base, head))
            manifest["included_files"].append(name)
            manifest["changed_files"].append({"path": filename, "status": "added", "additions": 1, "deletions": 0})
            json_file(view / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "prohibited evidence path"):
            validator.validate_view(view, report, "Dual")
        report["files_inspected"].append(f"{name}:1")
        record_path = self.root / "record.json"
        json_file(record_path, record)
        args = ["--record", str(record_path), "--base", base, "--head", head, "--views", str(views),
                "--source-repo", str(repo)]
        result = self.run_validator(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        (view / name).write_bytes(b"Different bytes\n")
        result = self.run_validator(*args)
        self.assertEqual(result.returncode, 1)
        self.assertIn("pinned blob mismatch", result.stderr)

    def test_deny_markers_are_scanned_in_combined_and_focused_views(self):
        for mode, review_scope in (("Combined", FULL), ("Focused Re-Review", FOCUSED)):
            with self.subTest(mode=mode):
                report = combined_example(mode, review_scope)["role_records"][0]
                view = self.root / mode
                manifest = view_example(view, report)
                if mode == "Focused Re-Review":
                    manifest.update(prior_head_sha="c" * 40, prior_review_identity="toy-review")
                    for name in ("delta.patch", "prior-required-corrections.md"):
                        (view / name).write_bytes(b"toy correction\n")
                        manifest["included_files"].append(name)
                    json_file(view / "manifest.json", manifest)
                validator.validate_view(view, report, mode, markers=("toy_answer",))
                (view / "pr-metadata.md").write_bytes(b"TOY_ANSWER\n")
                with self.assertRaisesRegex(ValueError, "prohibited evidence marker"):
                    validator.validate_view(view, report, mode, markers=("toy_answer",))

    def test_cli_marker_requests_need_a_literal_and_a_reported_view(self):
        record = round_example()
        record.update(execution_status="failed", attempts=[], role_records=[],
                      missing_required_coverage=["contract", "adversarial"])
        record_file = self.root / "record.json"
        json_file(record_file, record)
        markers = self.root / "markers.txt"
        args = ["--record", str(record_file), "--base", BASE, "--head", HEAD,
                "--views", str(self.root), "--deny-markers", str(markers)]
        for content, message in (("\n", "nonblank literal"), ("TOY_ANSWER\n", "reported evidence view")):
            with self.subTest(content=content):
                markers.write_text(content, encoding="utf-8")
                result = self.run_validator(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)

    def test_ci_timestamps_types_and_order_with_pending_and_completed_checks(self):
        report = round_example()["role_records"][0]
        view = self.root / "view"
        view_example(view, report)
        ci = view / "ci-summary.json"
        check = {"name": "checks", "status": "pending", "started_at": "2026-01-01T10:00:00Z",
                 "conclusion": None, "completed_at": None}
        json_file(ci, {"head_sha": HEAD, "checks": [check]})
        validator.validate_view(view, report, "Dual")
        check.update(status="completed", conclusion="success", completed_at="2026-01-01T12:00:01+02:00")
        json_file(ci, {"head_sha": HEAD, "checks": [check]})
        validator.validate_view(view, report, "Dual")
        for key, value in (("conclusion", 123), ("completed_at", False), ("started_at", "yesterday"),
                           ("completed_at", "2026-01-01T10:00:01"), ("started_at", "2026-01-01T10:00:00"),
                           ("completed_at", "2026-01-01T09:59:59Z")):
            with self.subTest(key=key, value=value):
                json_file(ci, {"head_sha": HEAD, "checks": [{**check, key: value}]})
                with self.assertRaisesRegex(ValueError, key):
                    validator.validate_view(view, report, "Dual")

    def test_package_integrity_frontmatter_and_references(self):
        validator.validate_package(validator.PACKAGE)
        package = self.root / "package"
        shutil.copytree(validator.PACKAGE, package)
        path = "roles/contract-reviewer/SKILL.md"
        original = (package / path).read_bytes()
        (package / path).write_bytes(original + b"\n")
        with self.assertRaisesRegex(ValueError, "digest or size mismatch"):
            validator.validate_package(package)
        manifest_path = package / "MANIFEST.json"
        manifest = validator.read_json(manifest_path)
        entry = next(row for row in manifest["files"] if row["path"] == path)
        for data, error in (
            (original.replace(b"name: contract-reviewer", b"name: other"), "frontmatter"),
            (original.replace(b"/output-contract.md", b"/missing-contract.md"), "instruction reference"),
            (original + b"\n`adapters/missing.md`\n", "broken package reference"),
        ):
            with self.subTest(error=error):
                (package / path).write_bytes(data)
                entry.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
                json_file(manifest_path, manifest)
                with self.assertRaisesRegex(ValueError, error):
                    validator.validate_package(package)

    def test_independent_view_rejects_prohibited_evidence_and_known_markers(self):
        report = round_example()["role_records"][1]
        view = self.root / "view"
        manifest = view_example(view, report)
        validator.validate_view(view, report, "Dual")
        for path in ("pr-metadata.md", "prior-required-corrections.md", "external-review.json",
                     "files_at_head/other-role-conclusions.md"):
            with self.subTest(path=path):
                (view / path).write_bytes(b"synthetic unwanted material\n")
                manifest["included_files"].append(path)
                json_file(view / "manifest.json", manifest)
                with self.assertRaisesRegex(ValueError, "prohibited"):
                    validator.validate_view(view, report, "Dual")
                (view / path).unlink()
                manifest["included_files"].pop()
        json_file(view / "manifest.json", manifest)
        (view / "task-goal.md").write_bytes(b"Example with SYNTHETIC_ANSWER marker\n")
        with self.assertRaisesRegex(ValueError, "prohibited evidence marker"):
            validator.validate_view(view, report, "Dual", markers=("synthetic_answer",))

    def test_complete_view_requires_aligned_ci_and_changed_files(self):
        report = round_example()["role_records"][0]
        view = self.root / "view"
        manifest = view_example(view, report)
        json_file(view / "ci-summary.json", {"head_sha": BASE, "checks": []})
        with self.assertRaisesRegex(ValueError, "CI reviewed-head mismatch"):
            validator.validate_view(view, report, "Dual")
        (view / "files_at_head/toy.txt").unlink()
        manifest["included_files"].remove("files_at_head/toy.txt")
        json_file(view / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "missing changed head file"):
            validator.validate_view(view, report, "Dual")

    def test_pinned_inventory_rejects_modified_file_disguised_as_deleted(self):
        repo, base, head = pinned_repo(self.root)
        report = {**round_example()["role_records"][1], "base_sha": base, "head_sha": head}
        view = self.root / "view"
        manifest = view_example(view, report)
        (view / "diff.patch").write_bytes(validator.pinned_diff(repo, base, head))
        validator.validate_view(view, report, "Dual", repo)
        manifest["changed_files"][0]["status"] = "deleted"
        manifest["included_files"].remove("files_at_head/toy.txt")
        (view / "files_at_head/toy.txt").unlink()
        json_file(view / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "pinned changed-file status mismatch"):
            validator.validate_view(view, report, "Dual", repo)

    def test_focused_view_requires_prior_identity_corrections_and_pinned_delta(self):
        repo, base, head = pinned_repo(self.root)
        prior = subprocess.check_output(["git", "-C", str(repo), "rev-parse", f"{head}^"]).decode().strip()
        report = {**combined_example("Focused Re-Review", FOCUSED)["role_records"][0],
                  "base_sha": base, "head_sha": head}
        view = self.root / "view"
        manifest = view_example(view, report)
        manifest.update(prior_head_sha=prior, prior_review_identity="toy-review")
        for path, data in (("delta.patch", validator.pinned_diff(repo, prior, head)),
                           ("prior-required-corrections.md", b"Toy correction\n")):
            (view / path).write_bytes(data)
            manifest["included_files"].append(path)
        (view / "diff.patch").write_bytes(validator.pinned_diff(repo, base, head))
        json_file(view / "manifest.json", manifest)
        validator.validate_view(view, report, "Focused Re-Review", repo)
        for key in ("prior_head_sha", "prior_review_identity"):
            with self.subTest(key=key):
                value = manifest.pop(key)
                json_file(view / "manifest.json", manifest)
                with self.assertRaisesRegex(ValueError, f"missing field: {key}"):
                    validator.validate_view(view, report, "Focused Re-Review", repo)
                manifest[key] = value
        delta = view / "delta.patch"
        delta.write_bytes(validator.pinned_diff(repo, base, head))
        json_file(view / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "pinned diff mismatch: delta.patch"):
            validator.validate_view(view, report, "Focused Re-Review", repo)
        delta.write_bytes(validator.pinned_diff(repo, prior, head))
        (view / "prior-required-corrections.md").unlink()
        manifest["included_files"].remove("prior-required-corrections.md")
        json_file(view / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "complete view missing artifacts:.*prior-required-corrections"):
            validator.validate_view(view, report, "Focused Re-Review", repo)

    def run_validator(self, *args):
        return subprocess.run([sys.executable, "-B", validator.__file__, *args],
                              capture_output=True, text=True)

    def test_cli_with_source_repo_and_deny_markers(self):
        repo, base, head = pinned_repo(self.root)
        record = round_example()
        views = self.root / "views"
        views.mkdir()
        for row in [record, *record["role_records"]]:
            row.update(base_sha=base, head_sha=head)
        for report in record["role_records"]:
            view = views / report["packet_identity"]
            view_example(view, report)
            (view / "diff.patch").write_bytes(validator.pinned_diff(repo, base, head))
        record_file = self.root / "record.json"
        json_file(record_file, record)
        markers = self.root / "markers.txt"
        markers.write_text("TOY_ANSWER\n", encoding="utf-8")
        args = ["--record", str(record_file), "--base", base, "--head", head, "--views", str(views),
                "--source-repo", str(repo), "--deny-markers", str(markers)]
        result = self.run_validator(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        file_at_head = view / "files_at_head/toy.txt"
        file_at_head.write_bytes(b"Wrong blob\n")
        result = self.run_validator(*args)
        self.assertEqual(result.returncode, 1)
        self.assertIn("pinned blob mismatch", result.stderr)
        file_at_head.write_bytes(b"Toy change\n")
        (view / "task-goal.md").write_bytes(b"Toy answer marked as toy_answer\n")
        result = self.run_validator(*args)
        self.assertEqual(result.returncode, 1)
        self.assertIn("prohibited evidence marker", result.stderr)

    def test_cli_distinct_views_and_invalid_flag_combinations(self):
        record = round_example()
        record["attempts"][1]["packet_identity"] = record["role_records"][1]["packet_identity"] = "contract-view"
        record_file = self.root / "record.json"
        json_file(record_file, record)
        args = ["--record", str(record_file), "--base", BASE, "--head", HEAD]
        view_example(self.root / "contract-view", record["role_records"][0])
        for extra in ([], ["--views", str(self.root)]):
            with self.subTest(extra=extra):
                result = self.run_validator(*args, *extra)
                self.assertEqual(result.returncode, 1)
                self.assertIn("distinct views", result.stderr)
        for flags, message in ((["--head", HEAD], "record options require --record"),
                               (args[:2], "--record requires --base and --head"),
                               (args + ["--source-repo", str(self.root)], "source and scan options require --views"),
                               (args + ["--deny-markers", "markers.txt"], "source and scan options require --views")):
            with self.subTest(flags=flags):
                # The flag checks are independent of round validity.
                json_file(record_file, round_example())
                result = self.run_validator(*flags)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)

    def test_cli_validates_record_and_views_with_expected_pins(self):
        record = round_example()
        json_file(self.root / "round.json", record)
        views = self.root / "views"
        views.mkdir()
        for report in record["role_records"]:
            view_example(views / report["packet_identity"], report)
        args = [sys.executable, "-B", validator.__file__, "--record", str(self.root / "round.json"),
                "--views", str(views), "--base", BASE, "--head"]
        result = subprocess.run([*args, HEAD], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Runtime isolation, authorization and semantic coverage are unverified", result.stdout)
        result = subprocess.run([*args, BASE], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("reviewed SHA mismatch", result.stderr)

    def test_pinned_source_is_checked_without_using_worktree_contents(self):
        repo, base, head = pinned_repo(self.root)
        (repo / "toy.txt").write_bytes(b"Uncommitted worktree change\n")
        report = {**round_example()["role_records"][1], "base_sha": base, "head_sha": head}
        view = self.root / "view"
        view_example(view, report)
        diff = view / "diff.patch"
        diff.write_bytes(validator.pinned_diff(repo, base, head))
        validator.validate_view(view, report, "Dual", repo)
        diff.write_bytes(b"Different diff\n")
        with self.assertRaisesRegex(ValueError, "pinned diff mismatch"):
            validator.validate_view(view, report, "Dual", repo)
        diff.write_bytes(validator.pinned_diff(repo, base, head))
        (view / "constraints/AGENTS.md").write_bytes(b"Changed governance\n")
        with self.assertRaisesRegex(ValueError, "pinned blob mismatch"):
            validator.validate_view(view, report, "Dual", repo)


if __name__ == "__main__":
    unittest.main()
