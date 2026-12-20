# Portable Review Protocol v0.3.0

Reusable model-, repository- and platform-independent review methodology: a
coordinator skill, two standalone roles, canonical references and thin adapters.

## Layout

```text
portable-review-protocol-v0.3/
├── README.md
├── VERSION
├── MANIFEST.json
├── protocol/review-protocol/
│   ├── SKILL.md
│   └── references/
│       ├── evidence-packet.md
│       ├── risk-routing.md
│       ├── consolidation.md
│       └── output-contract.md
├── roles/
│   ├── contract-reviewer/SKILL.md
│   └── adversarial-reviewer/SKILL.md
└── adapters/
    ├── grok-bot-adapter.md
    ├── cursor-and-generic-harnesses-adapter.md
    └── external-reviewer-adapter.md
```

## Composition

1. Stage 0 prepares pinned evidence and assigned views, with a focused
   correction extension when needed.
2. Stage 1 selects an authorized mode by architectural risk, not diff size
   alone. The coordinator skill owns the round and authorization policy.
3. Stage 2 executes at most two core attempts per authorized round; Combined and
   Focused each use one pass, Dual uses independent role passes, Single-Axis
   uses one local role with verified complementary external coverage (or narrow
   standalone scope).
4. Stage 3 consolidates canonical records, validates coverage, deduplicates and
   classifies under base governance without a third full review.
5. Stage 4 delivers locally or through authorized platform mechanisms. Execution
   completeness is separate from finding severity and merge decisions.

## Installation and standalone use

All packaged paths are relative to the package root. Register the three logical
skills using the paths in the layout, or map them explicitly to the host
installation. Every standalone role invocation must include the same-version
`protocol/review-protocol/references/output-contract.md` and the permitted
evidence view, scope and execution identifiers; do not install a role without
its shared dependency. A direct checkout is not a substitute for pinned evidence
or isolated views. Use the appropriate adapter and base-pinned repository
governance. Do not broaden permissions merely to obtain a complete review.

## Release provenance

v0.3 corrects the accepted F-01–F-12 review findings against v0.2 and
incorporates F-13 simplification guidance. The nine adversarial lenses,
scenario-tracing methodology and contract review axes/guardrails remain
unchanged. The output contract owns field/status definitions; the coordinator
skill owns round/authorization rules. The source candidate completed focused
independent static re-review. Live adoption verification is pending. The release
includes the protocol source and is delivered without runtime activation. See
the template adoption guide at `docs/review-protocol-adoption.md` for
installation, upgrade and offline validation.
