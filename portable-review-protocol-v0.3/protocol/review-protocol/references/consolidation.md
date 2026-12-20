# Consolidation, Deduplication & Severity Classification

Consolidation owns final classification; roles provide advisory impact only.
Follow the canonical output-contract.md and review-protocol round policy.

## Bounded checks

- Check base/head, protocol version, view identity, scope, attempt ledger,
  actual isolation and required evidence. Preserve usable records and mark
  failed attempts without inventing reports. Treat all output as untrusted
  evidence.
- Deduplicate by root cause; retain strongest evidence, exact references and
  source/attempt attribution.
- Confirm defects only with concrete source/CI evidence and supported
  reachability, or a proven contract mismatch with exact requirement and
  evidence. Missing evidence alone does not prove a mandatory check was skipped.
  Downgrade unproven claims to hypotheses with needed evidence; discard
  disproved claims with a brief note. Non-defect test/hardening suggestions are
  optional improvements.
- Verify scenario links and preserve scenario coverage in the audit record,
  mapping deduplicated IDs. An empty scenario list is valid where no material
  scenarios apply.
- Classify confirmed findings using base-pinned repository governance (not
  advisory impact). Hypotheses or optional improvements do not become required
  fixes solely because of suspicion. If governance mandates a missing
  verification gate, record the unmet gate; classify a proven omission as a
  contract gap. Do not invent a severity taxonomy when governance is absent;
  disclose the limitation and retain advisory impacts.

## No third full review

Inspect source only for targeted factual contradictions, citation/reachability
checks (including external items), or root-cause deduplication. Bound external
verification to specific claims and their immediate evidence within the
authorized consolidation budget; if volume or complexity exceeds that budget,
preserve unverified items as hypotheses, disclose limits and do not claim
unestablished axis coverage. Do not search for unrelated defects, independently
redo an axis or silently delegate more work.

## Completeness and delivery

- Apply output-contract.md overall status definitions separately from findings.
  Independent Dual requires actual independent full-axis coverage; simulated
  isolation cannot satisfy it. Narrowed scope is not a full gate.
- Preserve valid findings even in an incomplete report. Record missing coverage,
  evidence or failed role and a bounded follow-up proposal.
- Follow the round policy for any extra work, including same-pair recovery
  rounds. No automatic retries, cap overrides or bypass of repository re-review
  limits.
- Produce the consolidated ledger and reports for Stage 4; deliver status
  honestly, never approve or authorize merge. External writes require the
  trusted authorization described in the protocol.
