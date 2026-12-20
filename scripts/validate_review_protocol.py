"""Offline validation for the Portable Review Protocol v0.3 JSON profile."""

import argparse
import hashlib
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path, PurePosixPath

VERSION = "0.3.0"
PACKAGE = Path(__file__).resolve().parents[1] / "portable-review-protocol-v0.3"
REFERENCE_ROOT = "protocol/review-protocol/references/"
REFERENCES = {"evidence-packet.md", "risk-routing.md", "consolidation.md", "output-contract.md"}
ROLES = {"contract-reviewer", "adversarial-reviewer"}
AXES = {"contract", "adversarial"}
SKILLS = {"protocol/review-protocol/SKILL.md": "review-protocol",
          **{f"roles/{role}/SKILL.md": role for role in ROLES}}
PAYLOAD = {
    "README.md", "VERSION", *SKILLS, *(REFERENCE_ROOT + ref for ref in REFERENCES),
    "adapters/cursor-and-generic-harnesses-adapter.md",
    "adapters/external-reviewer-adapter.md", "adapters/grok-bot-adapter.md",
}
STATUSES = ("complete", "incomplete", "failed")
CONTEXTS = ("independent", "simulated-isolation", "combined")
EVIDENCE_MODES = ("static-only", "static+local-tests")
SCOPES = ("full", "focused", "narrowed")
BUCKETS = ("confirmed_defects", "unverified_hypotheses",
           "optional_verification_improvements", "evidence_limitations")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_object(pairs):
    record = {}
    for key, value in pairs:
        require(key not in record, f"duplicate JSON key: {key}")
        record[key] = value
    return record


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def fields(record, names):
    require(isinstance(record, dict), "expected an object")
    for name in names.split():
        require(name in record, f"missing field: {name}")


def strings(record, names):
    fields(record, names)
    for name in names.split():
        require(isinstance(record[name], str) and record[name].strip(), f"empty or invalid {name}")


def choices(record, name, allowed):
    fields(record, name)
    require(record[name] in allowed, f"invalid {name}: {record[name]}")


def array(record, name):
    fields(record, name)
    require(isinstance(record[name], list), f"{name} must be a list")
    return record[name]


def names(record, name):
    values = array(record, name)
    require(all(isinstance(value, str) and value.strip() for value in values),
            f"{name} must contain nonempty strings")
    return values


def sha(record, name):
    strings(record, name)
    require(re.fullmatch(r"[a-f0-9]{40}", record[name]), f"invalid full SHA in {name}")


def relative_path(path):
    require(isinstance(path, str) and not re.search(r'[\\:\x00-\x1f]', path),
            f"unsafe relative path: {path!r}")
    parts = PurePosixPath(path).parts
    require(parts and all(part not in ("/", "..") for part in parts)
            and "/".join(parts) == path, f"unsafe relative path: {path!r}")
    return path


def inventory(root):
    require(root.is_dir() and not root.is_symlink() and not root.is_junction(),
            f"expected a real directory: {root}")
    files = set()
    for path in root.rglob("*"):
        require(not path.is_symlink() and not path.is_junction(), f"linked path: {path}")
        if not path.is_dir():
            require(path.is_file(), f"expected a regular file: {path}")
            files.add(path.relative_to(root).as_posix())
    return files


def validate_package(root):
    require(inventory(root) == PAYLOAD | {"MANIFEST.json"}, "unexpected package inventory")
    manifest = read_json(root / "MANIFEST.json")
    require(manifest["package"] == "portable-review-protocol"
            and manifest["version_id"] == PACKAGE.name and manifest["version"] == VERSION
            and manifest["status"] == "statically-reviewed"
            and (root / "VERSION").read_text(encoding="utf-8").strip() == VERSION,
            "release metadata mismatch")
    files = array(manifest, "files")
    require(manifest["file_count"] == len(files) == len(PAYLOAD)
            and {row["path"] for row in files} == PAYLOAD, "manifest inventory mismatch")
    for row in files:
        data = (root / row["path"]).read_bytes()
        require(row["bytes"] == len(data) and row["sha256"] == hashlib.sha256(data).hexdigest(),
                f"manifest digest or size mismatch: {row['path']}")
    for path in sorted(PAYLOAD):
        if not path.endswith(".md"):
            continue
        content = (root / path).read_text(encoding="utf-8")
        if path in SKILLS:
            frontmatter = re.match(r"\A---\nname: ([a-z-]+)\ndescription: (\S[^\n]*)\n---\n", content)
            require(frontmatter and frontmatter[1] == SKILLS[path],
                    f"invalid skill frontmatter: {path}")
            dependencies = {REFERENCE_ROOT + "output-contract.md"}
            if SKILLS[path] == "review-protocol":
                dependencies |= set(SKILLS) | {REFERENCE_ROOT + ref for ref in REFERENCES}
            require(all(f"`{dep}`" in content for dep in dependencies),
                    f"missing required instruction reference: {path}")
        for ref in re.findall(r"`([^\n`]+)`", content):
            if ref.startswith(("protocol/", "roles/", "adapters/")):
                exists = (any(p.startswith(ref) for p in PAYLOAD) if ref.endswith("/")
                          else ref in PAYLOAD)
                require(exists, f"broken package reference in {path}: {ref}")
        for ref in re.findall(r"(?<![\w/.-])([\w-]+\.md)\b", content):
            if ref in REFERENCES:
                require((root / (REFERENCE_ROOT + ref)).is_file(), f"missing shared reference: {ref}")


def identity(record, base, head):
    sha(record, "base_sha")
    sha(record, "head_sha")
    require((record["base_sha"], record["head_sha"]) == (base, head), "reviewed SHA mismatch")
    choices(record, "protocol_version", (VERSION,))
    strings(record, "packet_identity")


def timestamp(record, key):
    strings(record, key)
    value = record[key]
    message = f"{key} must be a timezone-aware ISO timestamp"
    require(re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value), message)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(message) from exc
    require(parsed.utcoffset() is not None, message)
    return parsed


def timing(record):
    fields(record, "timing")
    value = record["timing"]
    fields(value, "elapsed_seconds")
    start, end = (timestamp(value, key) for key in ("start", "end"))
    elapsed = value["elapsed_seconds"]
    require(type(elapsed) in (int, float) and 0 <= elapsed < float("inf") and end >= start,
            "invalid timing")
    require(abs(elapsed - (end - start).total_seconds()) <= 1,
            "elapsed_seconds disagrees with start and end")


def scope(record, key):
    fields(record, key)
    value = record[key]
    choices(value, "kind", SCOPES)
    strings(value, "description")
    exclusions = names(value, "excluded_checks")
    require((value["kind"] == "full" and not exclusions)
            or (value["kind"] != "full" and exclusions), "scope and excluded checks disagree")
    return value


def review_buckets(record, consolidated=False):
    ids = {}
    for bucket, required in (
        ("confirmed_defects", "criterion_or_lens title location evidence_and_reachability impact fix_direction"),
        ("unverified_hypotheses", "location suspected_risk missing_evidence"),
    ):
        for item in array(record, bucket):
            strings(item, "id " + required)
            require(item["id"] not in ids, "duplicate finding ID")
            ids[item["id"]] = bucket
            if bucket == "confirmed_defects":
                choices(item, "advisory_impact", ("high", "medium", "low"))
            if consolidated:
                strings(item, "source")
            else:
                require("severity" not in item, "final severity belongs to consolidation")
    for bucket in BUCKETS[2:]:
        names(record, bucket)
    return ids


def scenarios(record, ids, consolidated=False):
    for item in array(record, "scenarios_examined"):
        strings(item, "surface scenario")
        require(names(item, "locations"), "scenario needs locations")
        choices(item, "outcome", ("defect_found", "no_defect_found", "insufficient_evidence"))
        links = names(item, "finding_ids")
        if consolidated:
            strings(item, "role attempt_id round_id")
            choices(item, "role", ("adversarial-reviewer",))
            if "finding_dispositions" in item:
                require(item["outcome"] == "defect_found" and isinstance(item["finding_dispositions"], dict),
                        "finding dispositions require a defect_found audit scenario and an object")
                continue  # Validate the mapping against the original scenario during audit.
        expected = "confirmed_defects" if item["outcome"] == "defect_found" else "unverified_hypotheses"
        require(all(ids.get(link) == expected for link in links), "invalid scenario finding link")
        if item["outcome"] != "insufficient_evidence":
            require(bool(links) == (item["outcome"] == "defect_found"), "invalid scenario finding links")


def scenario_identity(source, item):
    return (*source, item["surface"], item["scenario"], tuple(item["locations"]), item["outcome"])


def validate_scenario_audit(record, reports, ids):
    scenarios(record, ids, consolidated=True)
    originals = {}
    sources = set()
    for report in reports:
        source = (report["role"], report["attempt_id"], report["round_id"])
        sources.add(source)
        for item in report.get("scenarios_examined", []):
            originals.setdefault(scenario_identity(source, item), []).append(set(item["finding_ids"]))

    # Match explicit disposition mappings before rows that only have consolidated IDs.
    for item in sorted(record["scenarios_examined"], key=lambda row: "finding_dispositions" not in row):
        source = (item["role"], item["attempt_id"], item["round_id"])
        require(source in sources, "audit scenario has no originating role report")
        matches = originals.get(scenario_identity(source, item), [])
        require(matches, "audit invented a role scenario or changed its outcome")
        if "finding_dispositions" not in item:
            matches.pop()
            continue

        dispositions = item["finding_dispositions"]
        require(set(dispositions) in matches, "finding disposition keys must match original scenario links")
        mapped = set()
        for entry in dispositions.values():
            choices(entry, "disposition", ("confirmed", "downgraded", "discarded"))
            disposition = entry["disposition"]
            if disposition != "confirmed":
                strings(entry, "reason")
            if disposition == "discarded":
                require("finding_id" not in entry, "discarded disposition cannot link a consolidated finding")
                continue
            strings(entry, "finding_id")
            target = entry["finding_id"]
            bucket = "confirmed_defects" if disposition == "confirmed" else "unverified_hypotheses"
            require(ids.get(target) == bucket, "finding disposition points to the wrong consolidated bucket")
            mapped.add(target)
        links = item["finding_ids"]
        require(len(links) == len(mapped) and set(links) == mapped,
                "finding disposition targets disagree with scenario links")
        matches.remove(set(dispositions))
    require(not any(originals.values()), "audit dropped a role scenario")


def validate_role(record, base, head):
    identity(record, base, head)
    strings(record, "round_id attempt_id")
    choices(record, "role", ROLES)
    choices(record, "execution_context", CONTEXTS)
    choices(record, "execution_status", STATUSES[:2])
    choices(record, "evidence_mode", EVIDENCE_MODES)
    scope(record, "review_scope")
    timing(record)
    inspected = names(record, "files_inspected")
    require(record["execution_status"] != "complete" or inspected, "complete role inspected no files")
    require(record["execution_status"] != "incomplete" or record.get("evidence_limitations"),
            "incomplete role requires evidence limitations")
    commands = array(record, "verification_commands")
    require(bool(commands) == (record["evidence_mode"] == "static+local-tests"),
            "verification commands contradict evidence mode")
    for command in commands:
        strings(command, "command")
        fields(command, "exit_code")
        require(type(command["exit_code"]) is int, "invalid command exit code")
    ids = review_buckets(record)
    if record["role"] == "adversarial-reviewer":
        scenarios(record, ids)


def attempt_ledger(round_record, mode):
    fields(round_record, "authorized_attempt_budget")
    budget = round_record["authorized_attempt_budget"]
    require(type(budget) is int and budget in (1, 2), "attempt budget must be 1 or 2")
    attempts = array(round_record, "attempts")
    require(len(attempts) <= budget, "authorized attempt budget exceeded")
    require(mode == "Dual" or len(attempts) <= 1, "selected mode permits only one attempt")
    ledger = {}
    assigned = set()
    for attempt in attempts:
        strings(attempt, "attempt_id outcome packet_identity")
        attempt_id = attempt["attempt_id"]
        require(attempt_id not in ledger, "duplicate attempt ID")
        roles = names(attempt, "assigned_roles")
        expected_count = 2 if mode in ("Combined", "Focused Re-Review") else 1
        require(len(roles) == len(set(roles)) == expected_count and set(roles) <= ROLES,
                "attempt assignments contradict selected mode")
        require(not assigned.intersection(roles), "repeated dispatch of a role in one round")
        assigned.update(roles)
        scope(attempt, "assigned_scope")
        choices(attempt, "execution_status", STATUSES)
        context = CONTEXTS[:2] if expected_count == 1 else ("combined",)
        if attempt["execution_status"] == "failed":
            context += ("unknown",)
        choices(attempt, "execution_context", context)
        timing(attempt)
        ledger[attempt_id] = attempt
    return ledger


def external_axes(round_record, head, required_scope, mode):
    covered = set()
    for entry in array(round_record, "external_coverage"):
        strings(entry, "source coverage_evidence")
        sha(entry, "head_sha")
        choices(entry, "covered_axis", ("contract", "adversarial", "none"))
        choices(entry, "status", (*STATUSES, "stale", "pending", "skipped"))
        fields(entry, "independent")
        require(type(entry["independent"]) is bool, "external independence must be boolean")
        compatible_scope = scope(entry, "review_scope") == required_scope
        for item in array(entry, "items"):
            strings(item, "source location claim")
            sha(item, "head_sha")
            for key in ("source", "covered_axis", "head_sha", "status"):
                require(item.get(key) == entry[key], f"external advisory {key} mismatch")
            choices(item, "advisory_impact", ("high", "medium", "low", "unknown"))
        if (mode == "Single-Axis" and entry["head_sha"] == head
                and entry["status"] == "complete" and entry["independent"]
                and compatible_scope and entry["covered_axis"] in AXES):
            covered.add(entry["covered_axis"])
    return covered


def validate_round(record, base, head, *, views=None, repo=None, markers=()):
    require(views is not None or not (repo or markers), "source and scan options require --views")
    identity(record, base, head)
    strings(record, "round_id routing_rationale authorization_reference")
    reused_records = array(record, "reused_records")
    if reused_records or "prior_round_id" in record:
        strings(record, "prior_round_id")
        require(record["prior_round_id"] != record["round_id"], "round cannot precede itself")
    choices(record, "selected_mode", ("Combined", "Dual", "Single-Axis", "Focused Re-Review"))
    choices(record, "isolation_requirement", ("independent", "none"))
    choices(record, "execution_status", STATUSES)
    choices(record, "evidence_mode", EVIDENCE_MODES)
    mode = record["selected_mode"]
    required_scope = scope(record, "required_scope")
    scope_kind = required_scope["kind"]
    require(scope_kind != "focused" or mode == "Focused Re-Review",
            "focused scope requires Focused Re-Review")
    if mode == "Dual" or (mode == "Single-Axis" and scope_kind == "full"):
        require(record["isolation_requirement"] == "independent", f"{mode} requires independent isolation")
    required = names(record, "required_axes")
    require(required and len(set(required)) == len(required) and set(required) <= AXES,
            "invalid required axes")
    if mode != "Single-Axis" or required_scope["kind"] == "full":
        require(set(required) == AXES, "selected mode requires both axes")
    else:
        require(len(required) == 1, "standalone scope requires one axis")
    ledger = attempt_ledger(record, mode)
    reports = array(record, "role_records")
    require(mode != "Single-Axis" or len(reports) <= 1, "Single-Axis allows only one local role")
    reuse = {}
    for entry in reused_records:
        strings(entry, "round_id attempt_id role packet_identity eligibility_justification")
        choices(entry, "role", ROLES)
        require(scope(entry, "review_scope")["kind"] == "full", "reuse requires full scope")
        key = (entry["round_id"], entry["attempt_id"], entry["role"])
        require(entry["round_id"] != record["round_id"] and key not in reuse, "invalid reuse identity")
        reuse[key] = entry
    covered = set()
    seen_roles = set()
    seen_packets = {}
    seen_reuse = set()
    by_attempt = {key: [] for key in ledger}
    for report in reports:
        validate_role(report, base, head)
        role = report["role"]
        require(role not in seen_roles, "duplicate role report")
        seen_roles.add(role)
        packet = report["packet_identity"]
        context = report["execution_context"]
        key = packet.casefold()
        if key in seen_packets:
            require(seen_packets[key] == (packet, "combined") and context == "combined",
                    "independent roles must have distinct views")
        seen_packets[key] = (packet, context)
        if report["round_id"] == record["round_id"]:
            attempt_id = report["attempt_id"]
            require(attempt_id in ledger, "role report has no dispatch")
            attempt = ledger[attempt_id]
            require(attempt["execution_status"] != "failed", "failed attempt has a usable report")
            require(role in attempt["assigned_roles"]
                    and report["packet_identity"] == attempt["packet_identity"]
                    and report["review_scope"] == attempt["assigned_scope"]
                    and report["execution_context"] == attempt["execution_context"],
                    "role report disagrees with its dispatch")
            by_attempt[attempt_id].append(report)
        else:
            key = (report["round_id"], report["attempt_id"], role)
            require(key in reuse, "role report has no reuse entry")
            entry = reuse[key]
            require(report["packet_identity"] == entry["packet_identity"]
                    and report["review_scope"] == entry["review_scope"] == required_scope
                    and report["execution_context"] == "independent"
                    and report["execution_status"] == "complete", "ineligible reused role report")
            seen_reuse.add(key)
        independent = record["isolation_requirement"] == "independent"
        expected_kind = {"Focused Re-Review": "focused", "Dual": "full"}.get(mode)
        scoped = expected_kind is None or required_scope["kind"] == expected_kind
        if (report["execution_status"] == "complete" and scoped
                and report["review_scope"] == required_scope
                and (not independent or report["execution_context"] == "independent")):
            covered.add(role.removesuffix("-reviewer"))
    require(seen_reuse == set(reuse), "reuse entry has no original report")
    for key, attempt in ledger.items():
        results = by_attempt[key]
        status = "failed"
        if results:
            finished = (len(results) == len(attempt["assigned_roles"])
                        and all(r["execution_status"] == "complete" for r in results))
            status = "complete" if finished else "incomplete"
        require(attempt["execution_status"] == status, "attempt status disagrees with its role reports")
    external = external_axes(record, head, required_scope, mode)
    if mode == "Single-Axis" and len(covered) == 1 and required_scope["kind"] == "full":
        covered |= external
    missing = names(record, "missing_required_coverage")
    require(set(required) - covered <= set(missing), "unmet required axes missing from coverage ledger")
    status = "failed" if not reports else "incomplete" if missing else "complete"
    require(record["execution_status"] == status, f"overall execution_status must be {status}")
    evidence = "static+local-tests" if any(r["verification_commands"] for r in reports) else "static-only"
    require(record["evidence_mode"] == evidence, "round evidence mode disagrees with role reports")
    ids = review_buckets(record, consolidated=True)
    fields(record, "severity_counts")
    counts = {}
    for finding in record["confirmed_defects"]:
        if "severity" in finding:
            strings(finding, "severity")
            severity = finding["severity"]
            counts[severity] = counts.get(severity, 0) + 1
    declared_counts = record["severity_counts"]
    require(isinstance(declared_counts, dict)
            and all(isinstance(key, str) and key.strip() and type(value) is int and value >= 0
                    for key, value in declared_counts.items())
            and {key: value for key, value in declared_counts.items() if value > 0} == counts,
            "severity counts disagree with findings")
    validate_scenario_audit(record, reports, ids)
    require(not markers or reports, "deny markers require a reported evidence view")
    for report in reports:
        if views is None:
            validate_inspection(report, mode)
        else:
            packet = relative_path(report["packet_identity"])
            require("/" not in packet, "packet directory identity must be one path component")
            validate_view(views / packet, report, mode, repo, markers)
    return reports


COMMON_FILES = {"manifest.json", "task-goal.md", "diff.patch", "ci-summary.json"}
FOCUSED_FILES = {"delta.patch", "prior-required-corrections.md"}
LIMITATION_FIELDS = ("missing_artifacts", "truncated_artifacts", "deliberate_omissions", "scope_limitations")
SOURCE_DIRS = {"constraints", "files_at_head"}
RESERVED_NAMES = (
    r"external[-_]review(?:[-_]output)?|prior[-_]reviews?|review[-_]findings|"
    r"other[-_]role[-_]conclusions|coordinator[-_]only|implementer[-_]claims|"
    r"prior[-_]required[-_]corrections|delta\.patch"
)
PROHIBITED_PATH = re.compile(rf"(?:^|/)(?:{RESERVED_NAMES})(?:[./]|$)", re.IGNORECASE)
PROHIBITED_REFERENCE = re.compile(
    rf"(?<![\w.-])(?:{RESERVED_NAMES})(?=[/\\]|\.\w)|"
    rf"(?<=[/\\])(?:{RESERVED_NAMES})(?![\w.-])|(?<![\w.-])delta\.patch(?![\w-])",
    re.IGNORECASE,
)
PR_METADATA_REFERENCE = re.compile(r"(?<![\w.-])pr-metadata\.md(?![\w-])", re.IGNORECASE)


def partitioned_view(report, mode):
    return mode in ("Dual", "Single-Axis") or report["execution_context"] != "combined"


def prohibited_reference(text, adversarial):
    path = text.replace("\\", "/")
    return (PROHIBITED_PATH.search(path) or PROHIBITED_REFERENCE.search(text)
            or (adversarial and PR_METADATA_REFERENCE.search(text)))


def validate_inspection(report, mode, verified_metadata=()):
    if not partitioned_view(report, mode):
        return
    adversarial = report["role"] == "adversarial-reviewer"
    for entry in names(report, "files_inspected"):
        if prohibited_reference(entry, adversarial):
            # A pinned exception applies only to an exact path, optionally with a line citation.
            path = re.sub(r":\d+(?::\d+)?$", "", entry)
            require(path in verified_metadata, "prohibited evidence reference in files_inspected")


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    require(result.returncode == 0, f"Git could not read pinned {args[-1]}")
    return result.stdout


def pinned_diff(repo, base, head):
    return git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames",
               "--no-relative", "--no-indent-heuristic", "--diff-algorithm=myers",
               "--src-prefix=a/", "--dst-prefix=b/", "--full-index", "--binary", base, head, "--")


def validate_view(root, report, mode, repo=None, markers=()):
    actual = inventory(root)
    require("manifest.json" in actual, "view is missing manifest.json")
    manifest = read_json(root / "manifest.json")
    base, head = report["base_sha"], report["head_sha"]
    identity(manifest, base, head)
    require(manifest["packet_identity"] == report["packet_identity"], "view identity mismatch")
    strings(manifest, "change_id")
    limitations = [text for key in LIMITATION_FIELDS for text in names(manifest, key)]
    sources = array(manifest, "source_identifiers")
    require(sources, "view needs source provenance")
    for source in sources:
        strings(source, "source")
        sha(source, "commit_sha")
        choices(source, "provenance", ("direct", "supplied"))
    require({base, head} <= {source["commit_sha"] for source in sources},
            "view provenance must identify base and head")
    declared = [relative_path(path) for path in names(manifest, "included_files")]
    require(len(declared) == len(set(declared)) and set(declared) == actual - {"manifest.json"},
            "view inventory mismatch")
    partitioned = partitioned_view(report, mode)
    adversarial = partitioned and report["role"] == "adversarial-reviewer"
    allowed = COMMON_FILES | (set() if adversarial else {"pr-metadata.md"})
    required = allowed.copy()
    if mode == "Focused Re-Review" and not partitioned:
        allowed |= FOCUSED_FILES
        required |= FOCUSED_FILES
        sha(manifest, "prior_head_sha")
        strings(manifest, "prior_review_identity")
    if report["review_scope"]["kind"] == "narrowed":
        required &= COMMON_FILES
    verified_metadata = set()
    for path in sorted(actual):
        relative_path(path)
        folder, _, source = path.partition("/")
        require(path in allowed or folder in SOURCE_DIRS and source, f"prohibited artifact in view: {path}")
        if partitioned:
            require(not PROHIBITED_PATH.search(path), f"prohibited evidence path: {path}")
        if adversarial and PR_METADATA_REFERENCE.search(path):
            require(repo is not None and folder in SOURCE_DIRS
                    and source.rsplit("/", 1)[-1].casefold() == "pr-metadata.md",
                    f"prohibited evidence path without pinned source: {path}")
            verified_metadata.add(path)
        if markers:
            data = (root / path).read_bytes().lower()
            require(not any(marker.lower().encode("utf-8") in data for marker in markers),
                    f"prohibited evidence marker in {path}")
    if partitioned:
        for entry in limitations:
            require(not prohibited_reference(entry, adversarial), "view manifest identifies prohibited evidence")
    if report["execution_status"] == "complete":
        require(required <= actual, f"complete view missing artifacts: {sorted(required - actual)}")
        require(any(p.startswith("constraints/") for p in actual), "complete view lacks base constraints")
        incomplete = set(manifest["missing_artifacts"] + manifest["truncated_artifacts"])
        require(not incomplete.intersection(required), "complete view declares missing or truncated inputs")
        require(report["review_scope"]["kind"] != "full"
                or not (incomplete or manifest["scope_limitations"]),
                "full complete view declares evidence gaps")
    changed = {}
    for entry in array(manifest, "changed_files"):
        strings(entry, "path status")
        path = relative_path(entry["path"])
        require(path not in changed, "duplicate changed path")
        choices(entry, "status", ("added", "modified", "deleted", "renamed", "copied", "type-changed"))
        changed[path] = entry["status"]
        for key in ("additions", "deletions"):
            fields(entry, key)
            require(entry[key] is None or (type(entry[key]) is int and entry[key] >= 0),
                    f"invalid changed-file {key}")
        if report["execution_status"] == "complete" and entry["status"] != "deleted":
            require(f"files_at_head/{path}" in actual, f"missing changed head file: {path}")
        if repo is not None and entry["status"] == "deleted":
            git(repo, "cat-file", "blob", f"{base}:{path}")
    if "ci-summary.json" in actual:
        ci = read_json(root / "ci-summary.json")
        sha(ci, "head_sha")
        require(ci["head_sha"] == head, "CI reviewed-head mismatch")
        for check in array(ci, "checks"):
            strings(check, "name status")
            fields(check, "conclusion completed_at")
            require(check["conclusion"] is None or isinstance(check["conclusion"], str),
                    "CI conclusion must be a string or null")
            started = timestamp(check, "started_at")
            if check["completed_at"] is not None:
                completed = timestamp(check, "completed_at")
                require(completed >= started, "CI completed_at precedes started_at")
            if "head_sha" in check:
                sha(check, "head_sha")
                require(check["head_sha"] == head, "CI check reviewed-head mismatch")
    if repo is not None:
        for revision in {base, head}:
            git(repo, "cat-file", "commit", revision)
        for path in sorted(actual):
            folder, _, source = path.partition("/")
            if folder in SOURCE_DIRS:
                revision = base if folder == "constraints" else head
                require((root / path).read_bytes() == git(repo, "cat-file", "blob", f"{revision}:{source}"),
                        f"pinned blob mismatch: {path}")
        for path, old in (("diff.patch", base), ("delta.patch", manifest.get("prior_head_sha"))):
            if path in actual:
                require((root / path).read_bytes() == pinned_diff(repo, old, head),
                        f"pinned diff mismatch: {path}")
        diff_names = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                         "--name-status", "-z", base, head, "--")
        statuses = {"A": "added", "M": "modified", "D": "deleted", "T": "type-changed"}
        entries = diff_names.decode("utf-8").split("\0")[:-1]
        pinned = {}
        for status, path in zip(entries[::2], entries[1::2], strict=True):
            require(status in statuses, f"unsupported pinned change status: {status}")
            pinned[path] = statuses[status]
        require(changed.keys() == pinned.keys(), "pinned changed-file inventory mismatch")
        for path, status in pinned.items():
            require(changed[path] == status, f"pinned changed-file status mismatch: {path}")
    validate_inspection(report, mode, verified_metadata)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=PACKAGE)
    parser.add_argument("--record", type=Path, help="consolidated round JSON")
    parser.add_argument("--base", help="expected full comparison-base SHA")
    parser.add_argument("--head", help="expected full reviewed-head SHA")
    parser.add_argument("--views", type=Path, help="directory with one subdirectory per packet identity")
    parser.add_argument("--source-repo", type=Path, help="local Git repository with pinned objects")
    parser.add_argument("--deny-markers", type=Path, help="coordinator-only file of prohibited literals")
    options = parser.parse_args()
    try:
        validate_package(options.package)
        if options.record:
            require(options.base and options.head, "--record requires --base and --head")
            record = read_json(options.record)
            require(options.views or not (options.source_repo or options.deny_markers),
                    "source and scan options require --views")
            markers = ()
            if options.deny_markers:
                markers = tuple(line for line in options.deny_markers.read_text(encoding="utf-8").splitlines()
                                if line.strip())
                require(markers, "deny markers file must contain at least one nonblank literal")
            validate_round(record, options.base, options.head, views=options.views,
                           repo=options.source_repo, markers=markers)
        else:
            require(not any((options.base, options.head, options.views, options.source_repo, options.deny_markers)),
                    "record options require --record")
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"Validation failed: {exc}\n")
    print("Structural validation passed. Runtime isolation, authorization and semantic coverage are unverified.")


if __name__ == "__main__":
    main()
