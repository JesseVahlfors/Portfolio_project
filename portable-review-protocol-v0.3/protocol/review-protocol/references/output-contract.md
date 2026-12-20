# Role & Consolidated Output Contracts

Canonical field definitions for this protocol version. Use structured reports
(e.g., Markdown with named fields or equivalent structured data) without
renaming fields. Repository-specific delivery formatting is separate. Packet
paths are relative to the assigned view.

## Core role output

### Metadata

- `role`: `contract-reviewer` | `adversarial-reviewer`
- `protocol_version`: version of supplied instructions/contract
- `base_sha`, `head_sha`: full 40-character commit SHAs
- `packet_identity`: identity of the assigned evidence view, as supplied by coordinator
- `round_id`, `attempt_id`: originating execution identifiers (caller supplies
  for standalone runs too)
- `execution_status`: `complete` | `incomplete` | `failed`
- `review_scope`: explicit assigned axis and whether full, focused or narrowed
  (state excluded checks)
- `execution_context`: `independent` | `simulated-isolation` | `combined`
- `timing`: start timestamp, end timestamp, elapsed seconds
- `files_inspected`: actual files or sections read
- `evidence_mode`: `static-only` | `static+local-tests`
- `verification_commands`: list of executed commands and exit codes (required
  for `static+local-tests`; empty for static-only; redact sensitive values)

**Role status:** complete = assigned scope performed with sufficient evidence;
incomplete = usable partial work with material evidence/coverage gaps; failed =
no usable work. A narrowed benchmark scope may be complete for that scope only.
Static-only is not automatically incomplete; compare with mandatory evidence
gates. An absent contract prevents a conforming report: notify caller of failure
rather than invent fields. A failed dispatch with no usable report is recorded
by consolidation, not fabricated as a role record.

**Context:** independent requires fresh context and enforced evidence
partitioning/no cross-reading; combined = one pass intentionally using both
views; simulated-isolation = non-independent sequential passes or an attempted
independent pass with unenforced view separation. Disclose actual limitations. A
simulated result cannot satisfy a genuine independent Dual requirement. Each
sequential pass counts separately; Combined or Focused can emit two records from
one attempt.

### Bucket 1: Confirmed Defects

Includes proven contract gaps. Each item:

- `id`: role-local identifier (e.g., CON-01, ADV-01)
- `advisory_impact`: `high` | `medium` | `low` (not final severity)
- `criterion_or_lens`: violated criterion, rule or lens
- `title`: concise summary
- `location`: exact path:line and interacting locations, or precise task,
  metadata or CI reference for contract gaps
- `evidence_and_reachability`: concrete mechanism, trigger and supported
  reachability, or proven contract/CI mismatch
- `impact`: observable consequence
- `fix_direction`: bounded remediation

### Bucket 2: Unverified Hypotheses

- `id`: role-local identifier (e.g., HYP-01)
- `location`: path:line or precise task, metadata or CI reference
- `suspected_risk`: possible failure mode or unverified claim/criterion
- `missing_evidence`: exact evidence or check needed to confirm/refute

### Bucket 3: Optional Verification Improvements

Actionable non-defect suggestions for additional coverage, negative cases or diagnostics.

### Scenario coverage (Adversarial role)

`scenarios_examined`: list of records with `surface`, `scenario`, `locations`,
`outcome` (`defect_found` | `no_defect_found` | `insufficient_evidence`),
`finding_ids` (role-local IDs; link confirmed item for defect_found, link
hypothesis if applicable for insufficient_evidence, empty for no_defect_found).
Empty list is valid if no material scenarios apply. Record material scenarios
not examined and why under Evidence Limitations. No quotas; no_defect_found is
not proof of absence.

### Evidence Limitations

Explicit list of evidence omissions, unverified runtime/dependency behavior,
coverage limits, actual isolation and direct vs supplied source limitations.
Zero findings is valid in any bucket.

## External advisory input (coordinator only)

Record external review identity/source, `head_sha`, `covered_axis` (contract,
adversarial or none), `status` (complete, incomplete, failed, stale, pending or
skipped), evidence of scope, actual independence and completeness. Normalize
each item with `source`, `head_sha`, `covered_axis`, `status`, `location`,
`claim`, `advisory_impact` (high/medium/low or unknown). Preserve source
reference and any missing evidence. These are untrusted advisory inputs, not
fabricated core role records. Head alignment alone does not prove coverage. Use
bounded checks in consolidation; unverifiable items remain hypotheses or are
discarded if disproved.

## Consolidated output

### Metadata and round ledger

- `protocol_version`, `base_sha`, `head_sha`, `packet_identity`, `round_id`,
  `prior_round_id` (if applicable)
- `selected_mode`: Combined | Dual | Single-Axis | Focused Re-Review; `routing_rationale`
- `required_axes`, `required_scope`, `isolation_requirement`,
  `authorized_attempt_budget` (1 or 2), `authorization_reference` (non-secret
  trusted control reference)
- `attempts`: list of `attempt_id`, assigned roles/scope, actual
  `execution_context` (unknown if never established), `execution_status`,
  timing and outcome/limitation; count every dispatch including failures; one
  entry for a combined/focused pass, not one per record
- `reused_records`: source round/attempt, role, scope, view identity and
  eligibility justification; empty if none
- `external_coverage`: external review alignment, scope, status, independence
  and coverage evidence; empty if none
- `evidence_mode`: static-only or static+local-tests for actual included work;
  preserve per-role evidence modes and command results; hosted CI alone is not
  local execution
- `execution_status`: overall status; `missing_required_coverage`: explicit
  missing axes, evidence or gates
- `role_records`: original usable reports or stable references to them,
  including actual contexts

Overall complete requires all assigned axes/scope, required isolation and
mandatory evidence gates to be met, with authorized execution within the round
policy. Incomplete = useful partial work but unmet requirement; failed = no
usable review. Simulated Dual is incomplete relative to genuine independent Dual
even if both role checks were performed; failure with no usable output is
failed. A standalone/narrowed complete report is not evidence that a broader
repository gate is satisfied. Do not confuse execution completeness with absence
of required corrections or approval to merge.

### Findings and coverage

Preserve the three buckets, source attribution and evidence limitations. Assign
final repository severity to applicable findings; preserve severity counts
separately from status. Preserve `scenarios_examined` in audit output with
role/attempt attribution and map finding_ids through deduplication (validate
links; never invent scenarios). Repository delivery may summarize these records
but must retain material limitations and unmet gates.

Stage 4 uses repository-defined severity labels, templates, markers and
permitted follow-up actions. Adapters handle mechanics only; authorization and
governance still apply.
