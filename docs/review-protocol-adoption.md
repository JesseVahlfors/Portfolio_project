# Adopt Portable Review Protocol v0.3.0

The package has completed independent static review. Live adoption verification
is pending. The template ships source and an offline validator. Runtime setup
is a separate project task.

## Install and pin

1. Pick a full immutable commit from the merged template history containing the
   desired release. Record the repository URL, full commit SHA, package path
   `portable-review-protocol-v0.3/`, and version `0.3.0` in the adopting repo.
2. Vendor the entire directory at that revision, including `VERSION` and
   `MANIFEST.json`. Preserve its internal paths and LF bytes. Run
   `python scripts/validate_review_protocol.py --package PATH` from the pinned
   template revision using Python 3.12 or newer. The validator uses only the
   standard library. Optional source verification also requires local Git.
3. Use the package root as the path anchor. If a harness requires installed
   skills, map the three logical names to the paths below from the same
   release. Select adapter instructions for the actual host where applicable.
   The adapters handle platform mechanics. The core owns routing, roles, the
   round budget and consolidation.

| Name | Entry point |
| --- | --- |
| review-protocol | `protocol/review-protocol/SKILL.md` |
| contract-reviewer | `roles/contract-reviewer/SKILL.md` |
| adversarial-reviewer | `roles/adversarial-reviewer/SKILL.md` |

The coordinator uses these four same-version shared dependencies:

- `protocol/review-protocol/references/evidence-packet.md`
- `protocol/review-protocol/references/risk-routing.md`
- `protocol/review-protocol/references/consolidation.md`
- `protocol/review-protocol/references/output-contract.md`

Invoke a standalone role explicitly by entry point. Supply the same-version
output contract, a pinned base/head evidence view (with its manifest),
applicable base-pinned governance, the assigned axis and explicit scope, and
the packet, round and attempt identities. For example, assign
`roles/contract-reviewer/SKILL.md` the Contract axis and its Contract view
with the output contract and caller-chosen execution identifiers. A complete
standalone report describes completeness within the assignment.

## Existing project adoption and upgrades

In the adopting project, open a separate task and PR. Capture the existing
branch, required checks and review rules. Check applicability of the protocol
against that project's `AGENTS.md` and repository-specific reviewer rules,
which remain authoritative for scope, severity, delivery and merge. Document
host mappings, required gates and the authorization channel in that project.

Before any live dispatch, configure worker-visible storage and enforce fresh
contexts, file and credential isolation, tool restrictions and coordinator-only
storage at the runtime. Exercise the configured workflow with synthetic data,
including worker access denial, failed dispatches and exact-head coverage.
Confirm the operator authorization and stop behavior before normal use.

For upgrades, review release changes in a new task, replace the whole pinned
package as a unit, verify its manifest, rerun the deterministic checks and
repeat runtime verification for affected controls. Keep the previous pin in
Git history so the adopting project can revert the adoption PR if needed.

## Deterministic checks

From the template root, run:

```sh
python scripts/validate_review_protocol.py
python -m unittest discover -s scripts/tests -v
```

For a supplied JSON round and available views, run:

```sh
python scripts/validate_review_protocol.py --record round.json \
  --base FULL_BASE_SHA --head FULL_HEAD_SHA --views views/ \
  --source-repo /path/to/local/checkout
```

Use the approved comparison base and independently obtained reviewed head.
Without `--views`, the checker validates reports and their declared coverage.
With views, put each usable report's packet under its `packet_identity`.
`--source-repo` adds comparison against locally available Git objects,
including base governance, head files, changed paths and pinned diffs.
Use `scripts/tests/test_review_protocol.py` for synthetic examples.
The [JSON profile](review-protocol-json.md) documents how to encode fields
whose nested representation the canonical contract leaves open.

Passing checks establish consistency of supplied data and any compared pinned
objects. Runtime isolation, authenticated authorization, semantic coverage,
and absence of leaked information need independent verification. Keep an
optional `--deny-markers` file with the coordinator. Provide at least one
nonblank literal, one per line. The validator scans every supplied report
view, including Combined and Focused Re-Review, using case-insensitive
matching for ASCII bytes.

Use generic omission and limitation descriptions in partitioned manifests.
If a partitioned Adversarial view needs a repository file named
`pr-metadata.md`, include it under the relevant source directory and use
`--source-repo` to verify its exact bytes at the pinned base or head. See the
[JSON profile](review-protocol-json.md) for the corresponding inspection path
format.
