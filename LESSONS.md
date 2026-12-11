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
| New code paths can ship without tests. | `project-template` L-05 | Template and Prose. Require test evidence and review its coverage of changed paths. Stack CI coverage is a stronger safeguard. |
| Unspecified behavior surfaces during review. | `project-template` L-06 | Template. Record specification gaps and assumptions in the PR. |
| External dependency problems surface late. | `project-template` L-07 | Prose. Verify external dependencies in isolation before relying on them. |
| Code can pass locally and fail on a supported runtime. | `project-template` L-08 | Proposed CI safeguard. Verify changes on the supported runtime versions. |

## Portfolio candidates

| ID | Observed problem | Proposed safeguard | Verified safeguard |
| --- | --- | --- | --- |
| P-01 | Development settings hardcode a Windows npm path. | Resolve npm across platforms, allow an override, and verify a Linux build (Design and CI). | Pending build evidence. |
| P-02 | The deployment checklist pairs static collection with broad staging, and the ignore file omits the generated directory. | Ignore generated static files and update staging instructions (Design and Prose). | Pending ignore and clean-build evidence. |
| P-03 | The development settings comment describes a SQLite fallback, while the settings require PostgreSQL. | Align the instructions with the settings and verify isolated PostgreSQL tests in CI (Design and CI). | Pending isolation and CI evidence. |
| P-04 | Repository files alone cannot establish the running release and runtime versions. | Require an owner baseline check before runtime or deployment configuration changes (Template). | [Issue #1](https://github.com/JesseVahlfors/Portfolio_project/issues/1) records owner completion of the baseline check. |
| P-05 | A profile save can remove the previous image before the database update is durable. | Back up the current image before changes and verify a safer replacement flow with regression tests (Prose, Design, and CI). | Pending replacement regression evidence. |
| P-06 | Separate planning and implementation records can drift when both carry task status. | Give each record a single purpose and trace which sources informed substantial work (Design and Prose). | Pending evidence across tasks. |
| P-07 | One-off workflow runs outside a task branch do not keep verification repeatable. | Run the stack checks and workflow regressions from the versioned [GitHub Actions workflow](.github/workflows/checks.yml). | Hosted evidence is recorded in the PR for [M0-T07](https://github.com/JesseVahlfors/Portfolio_project/issues/8). |

At milestone close, review recurring findings and update the register with
verified safeguards. Propose reusable improvements to `project-template`
separately with owner approval.
