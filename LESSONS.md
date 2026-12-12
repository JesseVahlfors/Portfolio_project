# Lessons

Prefer the strongest practical safeguard in this order:
**Design > CI > Template > Prose**. Design removes the opportunity for failure,
CI checks it automatically, a template prompts for it, and prose records the
rule. When a lesson recurs twice at Prose level, open a GitHub issue for a
stronger safeguard.

Keep this register focused on recurring engineering and workflow problems.
GitHub Issues track task status. Record a safeguard as verified only when
there is evidence that it works, and link public verification where available.

## Inherited baseline

The lesson IDs come from `project-template`. Provenance identifies the inherited
lesson. The safeguard column describes the Portfolio adaptation.

| Lesson | Provenance | Portfolio safeguard |
| --- | --- | --- |
| Task status drifts across records. | `project-template` L-01 | Design. Issues hold task status and GitHub closes linked tasks on merge. |
| Agent-written approvals can be mistaken for human review. | `project-template` L-02 | Prose. Only humans approve and only Jesse squash-merges. |
| Nonblocking findings expand review scope. | `project-template` L-03 | Prose. File separate `review-finding` issues and keep re-reviews focused on Blocking findings. |
| PRs can omit the task ID. | `project-template` L-04 | CI. `pr-format` checks milestone task IDs and issue-closing syntax. |
| New code paths can ship without tests. | `project-template` L-05 | Template and Prose. Require test evidence and review its coverage of changed paths. Permanent stack CI runs the existing regression suite and reports coverage. |
| Unspecified behavior surfaces during review. | `project-template` L-06 | Template. Record specification gaps and assumptions in the PR. |
| External dependency problems surface late. | `project-template` L-07 | Prose. Verify external dependencies in isolation before relying on them. |
| Code can pass locally and fail on a supported runtime. | `project-template` L-08 | CI. Run stack checks on the pinned runtimes. See [the T07 run](https://github.com/JesseVahlfors/Portfolio_project/actions/runs/48871179179). |

## Portfolio lessons

| ID | Observed problem | Safeguard and evidence |
| --- | --- | --- |
| P-01 | Development settings hardcoded the Windows npm path. | Design. Resolve npm from `PATH` with an explicit override. [PR #16](https://github.com/JesseVahlfors/Portfolio_project/pull/16) verifies both on Windows and Ubuntu. |
| P-02 | Static collection followed by broad staging could commit generated assets. | Design and CI. Ignore and check collected static files and generated CSS. Stage explicit paths. The [T07 static job](https://github.com/JesseVahlfors/Portfolio_project/actions/runs/48871179179/job/150287786357) verified the build and ignore rules. |
| P-03 | Development documentation implied a SQLite fallback, and inherited settings could redirect tests. | Design and CI. Document PostgreSQL, isolate test settings and run fail-closed regression cases against PostgreSQL 16. Verified in [PR #19](https://github.com/JesseVahlfors/Portfolio_project/pull/19) and the [T07 database job](https://github.com/JesseVahlfors/Portfolio_project/actions/runs/48871179179/job/150287785914). |
| P-04 | Repository files alone cannot establish the running release and runtime versions. | Template. Have the owner verify the baseline before changing runtime or deployment configuration. [Issue #1](https://github.com/JesseVahlfors/Portfolio_project/issues/1) records completion. |
| P-05 | A profile save can remove the previous image before the database update is durable. | Proposed Design and CI. Verify a safer replacement flow with a regression test. |
| P-06 | Separate planning and implementation records can drift when both carry task status. | Design and Prose. GitHub Issues are the sole authority for individual task status. Merged [PR #23](https://github.com/JesseVahlfors/Portfolio_project/pull/23) and [PR #26](https://github.com/JesseVahlfors/Portfolio_project/pull/26) link their task issues directly and record closure there. |
| P-07 | One-off workflows and uncommitted cases provide bootstrap evidence but cannot catch future regressions. [PR #10](https://github.com/JesseVahlfors/Portfolio_project/pull/10) described local cases that [finding #12](https://github.com/JesseVahlfors/Portfolio_project/issues/12) asked to commit. [PR #16](https://github.com/JesseVahlfors/Portfolio_project/pull/16) and [PR #19](https://github.com/JesseVahlfors/Portfolio_project/pull/19) used temporary verification workflows outside the PR branch. | Verified in CI. Commit reusable workflow verification or regression cases and run them in permanent CI. [T07 PR #23](https://github.com/JesseVahlfors/Portfolio_project/pull/23) committed the stack jobs and validator cases. Its [hosted run](https://github.com/JesseVahlfors/Portfolio_project/actions/runs/48871179179) passed all four jobs, including the eight committed workflow regression cases. |

At milestone close, review recurring findings and update the register with
verified safeguards. Candidates for a separate, owner-approved
`project-template` contribution include configurable task IDs and default
branches, scoped placeholder checks, an owner-task convention, bounded
re-review, and promoting bootstrap evidence into permanent CI.
