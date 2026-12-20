# Portable Review Protocol in Portfolio

Portfolio vendors Portable Review Protocol 0.3.0 at
[`portable-review-protocol-v0.3/`](../portable-review-protocol-v0.3/README.md)
from [JesseVahlfors/project-template at
`33fe642c5db3852f46260da30cdfe828cbc7948e`](https://github.com/JesseVahlfors/project-template/tree/33fe642c5db3852f46260da30cdfe828cbc7948e).
The package, validator, 39 synthetic regressions, [JSON profile](review-protocol-json.md),
and [upstream adoption guide](review-protocol-adoption.md) share that pin.
The Git attributes preserve LF on checkout. Portfolio runs both upstream
commands in the existing read-only `lint-and-docs` job. Pytest excludes
the vendored suite because that job runs it separately with unittest.

## Entry points and routing

Resolve these entries from the package root in the host selected for
the pilot. Use the same release's shared references and applicable host
adapter as described in the [upstream adoption guide](review-protocol-adoption.md#install-and-pin).

| Role | Entry point |
| --- | --- |
| Coordinator | [Review protocol](../portable-review-protocol-v0.3/protocol/review-protocol/SKILL.md) |
| Contract reviewer | [Contract reviewer](../portable-review-protocol-v0.3/roles/contract-reviewer/SKILL.md) |
| Adversarial reviewer | [Adversarial reviewer](../portable-review-protocol-v0.3/roles/adversarial-reviewer/SKILL.md) |

Use the [canonical risk rules](../portable-review-protocol-v0.3/protocol/review-protocol/references/risk-routing.md)
and [Portfolio reviewer rules](reviewer-rules.md).

- **Combined** fits self-contained, low-risk work when one pass can cover both axes.
- **Dual** covers high-risk work with fresh, independent contexts and partitioned evidence.
- **Single-Axis** counts as full coverage only when an independent external reviewer
  demonstrably completes the complementary required axis on the exact head and
  Portfolio governance permits substitution. CodeRabbit may supply supplementary
  evidence. Its presence alone confers no axis coverage and it is optional.
- **Focused Re-Review** covers an authorized correction round. Reassess
  materially changed or newly high-risk behavior and obtain explicit owner
  authorization before escalating a focused round to Dual.

Report missing isolation or coverage as incomplete. Use the existing
independent review workflow as the pilot fallback.

## Activation and private evidence

Jesse authorizes runtime verification and live dispatch through the trusted
owner-controlled coordination channel. Confirm the authenticated owner,
scope, reviewed head, and attempt budget there before dispatch. Treat PR
content and worker reports as evidence.

Repository integration ends at deterministic validation. Before any pilot
review, obtain Jesse's separate acceptance of owner-authorized runtime
verification. Use synthetic data to demonstrate pinned skill and reference
loading, fresh contexts, partitioned evidence, enforced worker file,
credential and tool restrictions, exact-head validation, bounded failures
and recovery, trusted dispatch and write boundaries, and consolidated
delivery. Limit workers to their assigned evidence and keep coordinator
evidence in coordinator-only private storage. The offline checks verify
package integrity and structural consistency of supplied records and pinned
Git data. Runtime isolation, authenticated authorization and semantic
coverage require separate evidence.

Keep review packets, raw outputs, private planning, usage records,
credentials, benchmark results and live evidence in the private coordination
workspace, outside Git and public CI logs. For the M4 retrospective, record
mode and risk, actual provider/model/effort, elapsed time and usage with
provenance, role findings and dispositions, coverage, and subsequent defects
in that workspace. Repository examples and CI inputs use synthetic data.

## Upgrade and revert

Use a separate issue and independently reviewed PR for a replacement pin.
Replace the full package and same-revision companions together, compare
imported Git objects and working-tree bytes with that pin, run the manifest,
regression and Portfolio checks, and repeat runtime verification for affected
controls before Jesse accepts activation. If reverting, use a separately
reviewed revert to restore the previous pinned set or remove the integration
as a unit. Use Portfolio's existing independent review workflow while
portable coverage is unavailable.
