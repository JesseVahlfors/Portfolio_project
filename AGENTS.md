# Portfolio repository instructions

These rules apply to everyone working in this repository, regardless of tool.
Use the GitHub issue for the task's scope, acceptance criteria, and dependencies.

## Tasks and branches

- GitHub Issues are the sole tracker for individual task status. Start each
  task from `master` on a dedicated branch and open one independently reviewed
  PR per task targeting `master`. Keep unrelated changes out of that PR.
- Start the PR title with the issue's milestone task ID, for example
  `M0-T08a: Bootstrap repository governance`. Fill in the PR template and put
  `Closes #N` on its own line with the task's issue number.
- Direct commits and pushes to `master` are prohibited. Only Jesse squash-merges
  after independent review, resolution of Blocking findings, and verification.
  Leave the PR open for review. Agents never approve, merge, or close issues.
  A human squash merge closes the linked implementation issue through GitHub.
- Preserve existing branches, including the unfinished `sorting-api` branch.
  Work on the task branch. Leave existing branch tips, history, and names intact.
- Jesse performs tasks labeled `owner-task`, records non-secret completion
  evidence in the appropriate record, and closes the issue personally with a
  brief completion comment. These tasks require no implementation PR.

## Bootstrap PR verification

Before M0-T07 establishes full stack CI, run the checks relevant to the task in
an isolated checkout or environment with local or disposable services. Use
synthetic configuration and credentials. Keep production databases, storage,
email, and credentials out of verification.

- For governance and workflow changes, exercise the new checks locally with
  passing and failing examples and confirm the hosted `pr-format` check on the
  PR. For stack changes, run the applicable checks as they become available,
  such as `python manage.py check`, PostgreSQL `pytest`, the Tailwind build,
  and `ruff check`.
- In **How it was tested**, record the commands, environment and isolation,
  actual results, and hosted check links when available. List skipped or
  unavailable checks with the reason and any remaining verification needed.
- The independent reviewer checks the evidence and Jesse verifies it before
  merging. Any applicable hosted check must pass. After M0-T07 lands, passing
  stack CI is required alongside any task-specific verification.

## Review, documentation, and release

- Follow [reviewer rules](docs/reviewer-rules.md). Record recurring problems
  and their safeguards in [LESSONS.md](LESSONS.md).
- Keep approved technical contracts, setup, and repository workflow in GitHub.
  Keep private product planning, audits, owner evidence, and confidential
  material in the private planning workspace. Never publish secrets or private
  evidence in commits, issues, PRs, or verification logs.
- Record any potential Render or production impact in the PR. Production
  deployments and changes to auto-deploy require an explicit owner decision.
