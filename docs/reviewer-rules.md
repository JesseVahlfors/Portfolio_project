# Reviewer rules

Read [AGENTS.md](../AGENTS.md) first. Use an independent reviewer for every task
PR. Agents can report findings. Only humans may approve, and only Jesse may
squash-merge. Agents never close issues or use approval language such as
“approved” or “LGTM” to sign off on a PR.

## What to check

1. Confirm the PR covers its issue's acceptance criteria and stays in scope.
   Check its milestone task ID, validated closing issue reference, and `master`
   base. Inspect the PR title and branch commit messages for unintended closing
   keywords and require their removal. Jesse checks the final squash title
   and body before merging so only the validated task issue closes automatically.
2. Compare the changes with applicable approved repository specs and
   architecture. Check for changes to existing behavior, data, and deployment.
   Verify that any Render impact is disclosed and private material stays private.
3. Check that new or changed code paths have tests and that the evidence
   exercises the relevant behavior or workflow.
4. Check the four required hosted CI results on the current PR head and the
   applicable task-specific evidence required by AGENTS.md.

## Writing findings

- **Blocking** findings must be resolved in this PR. Use this category for an
  unmet acceptance criterion, a behavior or security regression, a violation of
  an approved technical contract, or missing required verification.
- **Nonblocking** findings warrant follow-up outside this PR. Search open and
  closed issues labeled `review-finding` for the same problem before filing.
  Link an existing match in the review. When there is no match, the designated
  independent reviewer may create a `review-finding` issue in the relevant
  milestone and link it in the review. Include the source PR, exact reviewed
  head, evidence, and a concrete acceptance expectation. Defer triage to the
  milestone review. Keep style preferences and optional improvements out of
  the Blocking category.
- **Informational** findings add context and require no action.

Give each finding exactly one category. End with
`Blocking: N, Nonblocking: N, Informational: N`.
Reviewers may report findings and create the issues described above. Reviewers
must never edit or close other issues or modify repository files.

## Re-reviews

A correction round is a set of Blocking fixes followed by re-review of the
updated PR. Verify each fix and the applicable checks. Raise genuine new
Blocking findings, including regressions introduced by a fix and previously
missed defects that meet the Blocking criteria. Keep the Nonblocking scope
closed during re-review and defer unrelated follow-up to milestone triage.

After at most two Blocking correction rounds, escalate any remaining Blocking
findings to Jesse for a decision on further work. Keep unresolved blockers in
force. Escalation grants no permission to merge.

Report recurring findings with evidence. A designated implementer updates
[LESSONS.md](../LESSONS.md) through an owner-authorized task or PR. When a lesson
recurs twice with a prose-only safeguard, open an issue for a stronger safeguard
under the rules in that register.
