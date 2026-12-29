"""Validate a pip-audit report against the project's installed pins."""

import argparse
import json
import re
from pathlib import Path

TRACKED = {
    ("docutils", "0.21.2", "CVE-2026-144963"): "#186",
    ("docutils", "0.21.2", "CVE-2026-144966"): "#186",
    ("pillow", "13.0.0", "CVE-2026-137940"): "#187",
}


def canonical_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def installed_pins(freeze):
    pins = {}
    for line in freeze.splitlines():
        name, _, version = line.partition("==")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) or not re.fullmatch(
            r"[A-Za-z0-9.!+_-]+", version
        ):
            raise ValueError(f"Expected a package pinned with == in the installed inventory: {line!r}.")
        name = canonical_name(name)
        if name in pins:
            raise ValueError(f"Duplicate installed pin for {name}.")
        pins[name] = version
    if not pins:
        raise ValueError("The installed inventory is empty.")
    return pins


def audit_findings(pins, report, status):
    if status not in (0, 1):
        raise ValueError(f"Unexpected scanner exit status {status}.")
    if not isinstance(report, dict) or not isinstance(report.get("dependencies"), list):
        raise ValueError("Missing dependency results in the audit report.")

    seen = set()
    findings = []
    for dependency in report["dependencies"]:
        if not isinstance(dependency, dict) or not isinstance(dependency.get("name"), str):
            raise ValueError("Malformed dependency result in the audit report.")
        name = canonical_name(dependency["name"])
        if name not in pins or name in seen:
            raise ValueError(f"Unexpected or duplicate result for {name}.")
        version = pins[name]
        vulnerabilities = dependency.get("vulns")
        if dependency.get("skip_reason") or not isinstance(vulnerabilities, list):
            reason = dependency.get("skip_reason", "no advisory data")
            raise ValueError(f"Missing scan for {name}=={version}: {reason}.")
        if dependency.get("version") != version:
            raise ValueError(f"Expected {name}=={version}, got version {dependency.get('version')!r}.")
        seen.add(name)

        for vulnerability in vulnerabilities:
            advisory = vulnerability.get("id") if isinstance(vulnerability, dict) else None
            if not isinstance(advisory, str) or not advisory:
                raise ValueError(f"Malformed advisory for {name}=={version}.")
            findings.append((name, version, vulnerability))

    if missing := pins.keys() - seen:
        raise ValueError(f"Missing scan results for {', '.join(sorted(missing))}.")
    if status != int(bool(findings)):
        raise ValueError(f"Scanner exit status {status} disagrees with the reported advisories.")
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("status", type=int)
    args = parser.parse_args()
    try:
        pins = installed_pins(args.installed.read_text(encoding="utf-8"))
        report = json.loads(args.report.read_text(encoding="utf-8"))
        findings = audit_findings(pins, report, args.status)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Audit failed or is incomplete (scanner exit {args.status}): {error}") from error

    print(f"Audited {len(pins)} installed project packages. Found {len(findings)} advisories.")
    unexpected = []
    for name, version, vulnerability in findings:
        issue = TRACKED.get((name, version, vulnerability["id"]))
        disposition = f"Tracked by {issue}" if issue else "Unexpected advisory"
        print(f"{disposition} for {name}=={version}: {json.dumps(vulnerability, sort_keys=True)}")
        if issue is None:
            unexpected.append(vulnerability["id"])
    if unexpected:
        raise SystemExit(f"Audit failed. Unexpected advisories: {', '.join(unexpected)}.")


if __name__ == "__main__":
    main()
