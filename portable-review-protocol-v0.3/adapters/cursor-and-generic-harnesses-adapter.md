# Cursor, Codex, Antigravity & Generic Harnesses Adapter (v0.3)

Map the portable skills to IDE/CLI or single-session harnesses. Use package-root
paths or an explicitly mapped installed layout.

## Loading and inputs

- Full orchestration: `protocol/review-protocol/SKILL.md`. Standalone:
  `roles/contract-reviewer/SKILL.md` or `roles/adversarial-reviewer/SKILL.md`.
  Always supply the same-version
  `protocol/review-protocol/references/output-contract.md`, assignment,
  execution identifiers and permitted packet view.
- For direct checkout use, the coordinator must construct the equivalent
  evidence view: pin approved base/head and record target tip; use
  `git show <base_sha>:<path>` for constraints, `git show <head_sha>:<path>` for
  head files, and `git diff <base_sha> <head_sha>` for comparison. Do not
  substitute dirty working-tree files or moving refs. Supply approved task
  scope, CI at head and PR metadata for Contract; record missing items and
  provenance in the manifest. Prepare focused inputs if required. Do not expose
  history, PR notes or other reviewers' results to independent workers. Prefer a
  materialized restricted packet over giving workers the full checkout or Git
  history.
- If required evidence cannot be obtained, report incomplete/failed as defined
  by the output contract. A narrow standalone scope does not satisfy a broader
  gate.

## Context and runtime controls

- Independent: clean sessions with enforced access to only the assigned view;
  return outputs to a coordinator outside the worker contexts. No sibling
  results, secrets, unrelated files or write tools. Check actual controls, not
  merely separate chat IDs.
- Combined and Focused: unified view, one attempt, two scoped role records
  marked `combined`. Only Focused receives prior required corrections.
- If genuine Dual isolation is unavailable, use clean separately restricted
  sessions if possible. With explicit owner authorization, same-thread
  sequential passes may provide partial coverage; read Adversarial evidence
  first before PR claims. Both are `simulated-isolation`, count two attempts
  and disclose cross-visibility. This is an explicit exception to
  independent-view rules, not a way to satisfy an independent Dual gate.
- Enforce trust/credential boundaries per evidence-packet.md. If the harness
  cannot safely restrict workers, withhold privileged dispatch; choose an
  authorized safe static route or report unmet scope. Do not use prompt-only
  restrictions as proof of isolation.

## Local verification and delivery

- Run only explicitly authorized commands in an isolated pinned non-production
  runtime with no credentials/unrelated host data. Reviewed code/scripts are
  hostile until verified. Record commands and exit codes under canonical
  `verification_commands`; otherwise static-only. Do not modify the packet or
  execute repository code during static/benchmark reviews.
- Follow the protocol round policy; no automatic retry or expansion. Present
  results locally by default. Only authorized permitted writes via a trusted
  coordinator, after checking target/head. Apply base governance at
  consolidation and delivery; never imply approval or satisfied gates when
  incomplete.
