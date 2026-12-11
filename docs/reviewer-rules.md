# Reviewer rules

Read [AGENTS.md](../AGENTS.md) first. Use an independent reviewer for every task
PR. Agents can report findings. Only humans may approve, and only Jesse may
squash-merge. Agents never close issues or use approval language such as
“approved” or “LGTM” to sign off on a PR.

## What to check

1. Confirm the PR covers its issue's acceptance criteria and stays in scope.
   Check its milestone task ID, closing issue reference, and `master` base.
2. Compare the changes with applicable approved repository specs and
   architecture. Check for changes to existing behavior, data, and deployment.
   Verify that any Render impact is disclosed and private material stays private.
3. Check that new or changed code paths have tests and that the evidence
   exercises the relevant behavior or workflow.
4. Check the applicable hosted CI results and, during bootstrap, the isolated
   verification evidence required by AGENTS.md.

## Writing findings

- **Blocking** findings must be resolved in this PR. Use this category for an
  unmet acceptance criterion, a behavior or security regression, a violation of
  an approved technical contract, or missing required verification.
- **Nonblocking** findings warrant follow-up outside this PR. File a
  `review-finding` issue and link it in the review. Defer triage to the milestone
  review. Keep style preferences and optional improvements out of the
  Blocking category.
- **Informational** findings add context and require no action.

Give each finding exactly one category. End with
`Blocking: N, Nonblocking: N, Informational: N`.

## Re-reviews

Verify fixes for Blocking findings and recheck applicable verification on the
updated PR. Raise newly discovered Blocking regressions, including a regression
introduced by a fix or a previously missed defect that meets the Blocking
criteria. Keep the Nonblocking scope closed during re-review. Any unrelated
follow-up belongs in milestone triage.

When a finding recurs across PRs, record the problem and a proposed stronger
safeguard in [LESSONS.md](../LESSONS.md).
