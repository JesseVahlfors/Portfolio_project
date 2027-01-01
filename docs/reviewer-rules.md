# Reviewer rules

Read [AGENTS.md](../AGENTS.md) first. Use an independent reviewer for every task
PR. Agents can report findings. Only humans may approve, and only Jesse may
squash-merge. Agents never close issues or use approval language such as
“approved” or “LGTM” to sign off on a PR.

## Portable review pilot

The [Portfolio adoption notes](portable-review-adoption.md) govern conditional
use of the vendored protocol after Jesse separately accepts runtime
verification. Use this repository's existing independent review workflow for
the adoption PR and as the fallback during the pilot. The reviewed base's
AGENTS.md and reviewer rules govern task and closing-set verification, severity,
issue registration and deduplication, verification evidence, correction-round
escalation, the final severity-count summary, and Jesse-only merge authority.
The protocol's limit of two attempts within an authorized review round applies
inside that round. Portfolio separately allows at most two rounds of Blocking
corrections before escalation to Jesse.

## Delivering the review

Every completed independent review, including a re-review or a review with
zero findings, requires a formal GitHub `COMMENT` review bound to the exact
reviewed head SHA. Use the severity-count summary even when all counts are zero.
Never submit `APPROVE` or `REQUEST_CHANGES`, or include approval language,
closing directives, or private content in the review.

The designated Review Coordinator alone handles GitHub review delivery. The
Coordinator consolidates and deduplicates findings, registers authorized
Nonblocking issues under the rules below, submits the formal review, and
verifies that GitHub recorded it as `COMMENTED` against the exact reviewed
head SHA. If the PR head changes, review the updated head before treating
the current PR head as reviewed.

Delegated review workers are read-only on GitHub and send their findings to
the Coordinator. They may not submit reviews, post PR or issue comments,
approve, make edits, or create issues.

## What to check

1. Confirm the PR covers its issue's acceptance criteria and stays in scope.
   Check its milestone task ID, primary closing reference, and `master` base.
   For every additional closing reference, confirm Jesse explicitly approved
   the incorporation recorded in the task's acceptance criteria and verify
   the finding's resolution against the current PR head. Record that evidence
   for each finding in the review and repeat the check if the head changes.
   Inspect the PR title and branch commit messages for unintended closing
   directives and require their removal.
   Before squash-merging, Jesse checks the intended closing set against the
   PR description and GitHub's Development sidebar, then checks the PR
   title, branch commit messages, and the final squash title and body for
   unintended directives. Only the primary task and verified incorporated
   findings should close on merge. Use an ordinary issue mention for other
   issues, such as `Related issue: #123`.
2. Compare the changes with applicable approved repository specs and
   architecture. Check for changes to existing behavior, data, and deployment.
   Verify that any Render impact is disclosed and private material stays private.
3. Check that new or changed code paths have tests and that the evidence
   exercises the relevant behavior or workflow.
4. Verify the four required hosted CI results for the current head directly
   in the PR's Checks tab. Check the local and task-specific evidence in
   **How it was tested** as required by AGENTS.md.

## Writing findings

- **Blocking** findings must be resolved in this PR. Use this category for an
  unmet acceptance criterion, a behavior or security regression, a violation of
  an approved technical contract, or missing required verification.
- **Nonblocking** findings warrant follow-up outside this PR. Search open and
  closed issues labeled `review-finding` for the same problem before filing.
  Link an existing match in the review. When there is no match, only the
  designated Review Coordinator may create a `review-finding` issue in the relevant
  milestone and link it in the review. Include the source PR, exact reviewed
  head, evidence, and a concrete acceptance expectation. Defer triage to the
  milestone review. Keep style preferences and optional improvements out of
  the Blocking category.
- **Informational** findings add context and require no action.

Give each finding exactly one category. End with
`Blocking: N, Nonblocking: N, Informational: N`.
Reviewers must never edit or close other issues or modify repository files.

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
