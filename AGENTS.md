# Portfolio repository instructions

These rules apply to everyone working in this repository, regardless of tool.
Use the GitHub issue for the task's scope, acceptance criteria, and dependencies.

## Default implementation workflow

- Use the agentic workflow for Portfolio implementation tasks by default. The
  Planner confirms the issue scope and relays Jesse's authorization. The
  Implementation Coordinator dispatches an implementation worker in an
  isolated worktree. The Review Coordinator arranges independent review after
  required checks pass.
- Jesse may explicitly choose Guided Mode or Assisted Mode for an individual
  task. Apply the authorized scope, execution settings, and verification
  requirements for that task.

## Tasks and branches

- GitHub Issues are the sole tracker for individual task status. Start each
  task from current `master` on a dedicated branch and open one independently
  reviewed PR per task targeting `master`.
- Start the PR title with the issue's milestone task ID. Fill in the PR
  template and put the primary task's standalone `Closes #N` line first.
  Add one standalone closing line per distinct, open, same-repository
  `review-finding` resolved by the PR, up to ten linked issues total.
  Jesse must explicitly approve each incorporation in the primary issue's
  `## Acceptance criteria` section with a checklist item on its own line,
  `- [ ] Incorporates review finding #N`. Checked items also count. Refer
  to unrelated or deferred findings by number or link so they stay open.
  See the [reviewer rules](docs/reviewer-rules.md) for reviewed-head
  verification and Jesse's pre-merge closing-set inspection.
- Direct commits and pushes to `master` are prohibited. Only Jesse squash-merges
  after independent review, resolution of Blocking findings, and verification.
  Leave the PR open for review. Agents never approve, merge, or close issues.
- Preserve existing branches, including the unfinished `sorting-api` branch.
  Work on the task branch. Leave existing branch tips, history, and names intact.
- Jesse performs tasks labeled `owner-task`, records non-secret completion
  evidence in the appropriate record, and closes the issue personally with a
  brief completion comment. These tasks require no implementation PR.

## PR verification

- Follow the [fresh-checkout workflow](readme.md#installation) for the pinned
  Python and Node.js runtimes, local PostgreSQL 16, and build and test commands.
  Run task-specific checks with synthetic settings and local or disposable
  services. Keep production credentials and services out of verification.
- The active GitHub ruleset for `master` requires a squash-merge PR, an up-to-date
  branch, and passing `pr-format`, `django-postgres`, `static-build`, and
  `lint-and-docs` checks. It enforces linear history and blocks force pushes and
  deletion. The repository's independent review requirement applies even
  though GitHub requires zero approving reviews in the ruleset.
- In **How it was tested**, record local and task-specific verification,
  including commands, environment and isolation, actual results, and omitted
  checks with reasons. The independent reviewer and Jesse verify that evidence
  and check hosted CI directly in the PR's Checks tab for the current head.
- Stage explicit file paths and inspect the staged diff. Leave generated
  Tailwind CSS and `staticfiles/` out of commits.

## Review, documentation, and release

- Follow [reviewer rules](docs/reviewer-rules.md). Record recurring problems
  and their safeguards in [LESSONS.md](LESSONS.md) through an owner-authorized
  task or PR.
- Keep approved technical contracts, setup, and repository workflow in GitHub.
  Keep private product planning, audits, owner evidence, and confidential
  material in the private planning workspace. Never publish secrets or private
  evidence in commits, issues, PRs, or verification logs.
- Record any potential Render or production impact in the PR. Production
  deployments and changes to auto-deploy require an explicit owner decision.
  Follow the [deployment checklist](deployment_checklist.md).
