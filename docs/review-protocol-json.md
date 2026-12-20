# Review protocol JSON profile

The offline checker accepts a JSON encoding of the package's
[canonical output contract][contract]. These encodings describe the checker
input. Other renderings may follow the canonical contract.

## Round and role records

- Use the contract's named fields and snake-case names for the three findings
  buckets and `evidence_limitations`. Represent optional improvements and
  limitations as lists of strings, and findings and hypotheses as lists of
  the objects defined in the contract.
- Use timezone-aware ISO timestamps in `timing.start` and `timing.end`,
  for example `2026-01-01T10:00:00Z`. The nonnegative numeric
  `elapsed_seconds` may differ from end minus start by at most one second
  to allow for timestamp precision. Commands use
  `command` and integer `exit_code`.
- Use scope objects for `required_scope`, `review_scope` and `assigned_scope`
  with `kind` (full, focused or narrowed), `description` and a list of
  `excluded_checks`. Give the dispatch and resulting role the same scope.
  Encode a scope that satisfies the requirement using the exact same object.
- Use axis names `contract` and `adversarial` in `required_axes`.
  `isolation_requirement` is `independent` or `none`.
  Dual and full-scope Single-Axis require `independent`. The required scope
  kind `focused` is reserved for Focused Re-Review. Non-combined role
  reports use distinct packet identities even when no views are supplied.
  `missing_required_coverage` includes the names of uncovered required axes
  and descriptions of other unmet evidence or repository gates.
- In `attempts`, use `assigned_roles`, `assigned_scope`, `packet_identity`,
  `attempt_id`, `execution_context`, `execution_status`, `timing` and text
  `outcome`. Record failed dispatches even when they produced no usable
  role report. Inline original usable reports in `role_records`.
- For reused reports, record their original `round_id`, `attempt_id`, `role`,
  `packet_identity`, `review_scope` and `eligibility_justification`. A
  nonempty `reused_records` list requires a nonblank `prior_round_id` distinct
  from the current round. Individual reuse entries can identify earlier
  source rounds when the protocol permits reuse.
- Use `source`, `head_sha`, `covered_axis`, `status`, `review_scope`,
  boolean `independent`, text `coverage_evidence` and normalized list
  `items` in `external_coverage`. Only applicable, aligned external
  coverage in Single-Axis mode can complement a usable independent role.
  Verify that repository governance permits the substitution.
- Consolidated findings and hypotheses include a text `source`. Record
  applicable repository `severity` on confirmed defects and summarize those
  in the `severity_counts` object. Counts are nonnegative integers. Omit
  zero-count keys or include explicit zeroes. Positive counts must exactly
  match consolidated findings under the repository's severity labels.
  Keep final `severity` out of role findings. Consolidated scenario rows carry
  `role`, `round_id` and `attempt_id`, preserve the original scenario
  outcome, and use consolidated IDs in `finding_ids`.
- When consolidation downgrades or discards a claim from a `defect_found`
  scenario, include a `finding_dispositions` object keyed by every original
  role-local finding ID on that scenario. A `confirmed` disposition links
  a consolidated defect by `finding_id`. A `downgraded` disposition links
  a consolidated hypothesis by `finding_id` and includes a `reason`.
  A `discarded` disposition includes a `reason` and omits `finding_id`.
  The scenario's `finding_ids` lists the mapped targets, once each, and is
  empty if all linked claims were discarded. For unchanged finding types,
  the usual consolidated links suffice.

## Evidence views

- Use `change_id`, the full commit SHAs, `protocol_version`,
  `packet_identity`, and list fields `changed_files`, `included_files`,
  `source_identifiers`, `missing_artifacts`, `truncated_artifacts`,
  `deliberate_omissions` and `scope_limitations` in each manifest.
  `included_files` covers the view files excluding the manifest itself.
  Each changed-file object has `path`, `status`, `additions` and
  `deletions`. Counts can be null for binary files. For local Git checks,
  inventory paths and statuses must match a no-renames comparison. Map Git's
  `A`, `M`, `D` and `T` to `added`, `modified`, `deleted` and
  `type-changed`. Encode moves as deletes and adds. Source identifiers use
  `source`, `commit_sha` and
  `provenance` (direct or supplied).
- Use `head_sha` and a `checks` list in the CI summary. Each check has
  `name`, `status`, `conclusion`, `started_at` and `completed_at`. Conclusion
  is a string or null. Use timezone-aware ISO timestamps for start and
  completion. Completion may be null and otherwise must be at or after start.
  Describe unavailable CI evidence under the view's limitations.
- In partitioned views, use generic descriptions in all four manifest
  omission and limitation fields. Exclude references to prohibited artifacts
  from those fields and the role's `files_inspected`. The Contract view may
  refer to its allowed PR metadata. Unified views may include PR metadata,
  and Focused Re-Review may also use its sanitized correction list and delta.
- For local source comparison, mirror repository-relative paths under
  `constraints/` and `files_at_head/` with exact blob bytes. Generate
  `diff.patch` and applicable `delta.patch` with the options used by
  `pinned_diff` in the validator. The source check uses local objects and
  does not fetch revisions or run commands from review records.
- A partitioned Adversarial view may include a repository file named
  `pr-metadata.md` under `constraints/` or `files_at_head/` only when
  `--source-repo` proves that its bytes match the corresponding pinned base
  or head blob. In `files_inspected`, use the exact verified view-relative
  path, optionally followed by `:line` or `:line:column`.

[contract]: ../portable-review-protocol-v0.3/protocol/review-protocol/references/output-contract.md
