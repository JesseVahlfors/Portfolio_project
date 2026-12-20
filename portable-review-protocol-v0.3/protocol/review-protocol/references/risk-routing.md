# Risk-Based Routing Specification

Stage 1 selects the execution mode based on **architectural consequences and
security boundaries**, not raw line counts.

## High-Risk Surfaces

A change touches a high-risk surface when it creates, modifies, or interacts
with any of the following:

1. **Schema, persistence, and migrations:** Data model changes, database
   migrations, serialization schemas, retention policies, or irreversible state
   transitions.
2. **Authentication, authorization, and trust boundaries:** Permission checks,
   role predicates, privilege boundaries, session/token handling,
   CSRF/CORS/origin rules, or multi-tenant isolation.
3. **Security, input validation, and sanitization:** Parsing untrusted input,
   rendering user-controlled markup, cryptographic checks, secret handling, or
   resource/rate limits.
4. **Concurrency, locking, and state transitions:** Transactions, database
   locks, optimistic concurrency tokens, race conditions, idempotency, or
   multi-step recovery/undo flows.
5. **Storage, network, and external I/O:** Object storage, third-party APIs,
   retries, timeouts, staged writes, rollback compensation, or orphan cleanup.
6. **Operational and production configuration:** Production settings, deployment
   checklists, CI/CD security boundaries, environment guards, or
   logging/diagnostics that could leak credentials or fail silently.
7. **Shared interfaces, public APIs, and CLIs:** Backwards-compatibility
   contracts, shared mixins/services consumed by multiple callers, or
   command-line flags and exit codes.
8. **Milestone, release, or acceptance gates:** Release readiness changes,
   verification harnesses, or cross-cutting milestone closures.

## Diff Size as a Reassessment Signal

**Treat diff size as a reassessment signal, never as an automatic Dual-review trigger.**

- A large diff consisting of mechanical renames, generated assets, formatting,
  or pure documentation may remain in **Combined** mode after confirming no
  hidden behavioral or security changes were bundled into it.
- A small diff (even under 30 lines) that modifies an authorization predicate,
  lock timeout, migration, or rollback handler **must** trigger **Dual** (or
  **Single-Axis** if paired with a verified external reviewer).
- When a diff is unexpectedly large relative to its stated scope, reassess
  whether hidden risk surfaces or unrequested scope drift were introduced before
  finalizing the mode.

## Mode Selection Rules

Apply the authoritative authorization and round policy in the review-protocol
skill. Initial open routing may select Dual within its granted budget; a
pre-capped or already selected mode cannot expand without explicit owner
authorization. Repository rules may demand stricter coverage.

### Combined

Select when no high-risk surface is touched, changes are self-contained and one
pass can cover both axes. Unified view; no independent-axis claim.

### Dual

Select when a high-risk surface is touched unless an independent external
reviewer demonstrably covers the complementary required axis at the exact head
and governance permits substitution. Use partitioned fresh contexts. If true
isolation is unavailable, the independent gate is unmet; see the output
contract. Do not dispatch additional attempts outside the authorized round
policy.

### Single-Axis

For full review coverage, use one independent local axis plus an external review
whose head, coverage, completion and independence are verified. Style/lint
coverage alone does not establish a full complementary axis. An explicitly
requested standalone axis may be completed within that narrow scope without
satisfying a full review gate. If external coverage fails before selection, open
routing may choose Dual; if the assignment or selected mode is restricted to
Single-Axis, report the gap and request authorization before expanding. After
dispatch, reuse only eligible independent results under the round policy.

### Focused Re-Review

For follow-up corrections, default to one targeted combined pass using the
focused packet extension. Check each prior required correction, regressions and
adjacent invariants introduced by the delta, updated CI and verification claims,
within repository re-review limits. Reassess before dispatch when the delta
introduces new high-risk surfaces or materially changes existing high-risk
behavior (e.g., authorization predicates, transaction guarantees, recovery
semantics, external I/O). Obtain explicit authorization for Dual escalation.
Full independent coverage cannot be inferred from a focused pass; if the cap or
scope prevents completing the required review, report incomplete and follow the
authorized new-round recovery policy. Do not reopen unrelated findings outside
governance.
