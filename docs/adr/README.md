# Architecture Decision Records

Decisions that shape toolgraph's contracts. Each ADR is small: context,
decision, consequences. Statuses: Proposed / Accepted / Superseded.

| ADR | Title | Status |
|-----|-------|--------|
| [0001](0001-node-existence-is-a-truth-signal.md) | Node existence is a truth signal — prune every authored node type | Accepted |
| [0002](0002-drift-contract-at-ingest.md) | Drift contract: ingest notices for non-live tool refs + `--strict-drift` | Accepted |
| [0003](0003-cli-output-and-exit-code-contract.md) | CLI contract: stdout is machine output, exit codes are opt-in gates | Accepted |
| [0004](0004-graph-generation-id.md) | `graph_generation`: a monotonic id stamped at crawl/ingest | Accepted |
| [0005](0005-selector-surface-boundary.md) | Selector surface: deterministic filter/features in, learning out | Accepted |
| [0006](0006-crawl-tool-annotations-as-self-claims.md) | Crawl tool annotations as self-claims (`confidence: medium`) | Accepted |
| [0007](0007-fleet-level-crawl-reconciliation.md) | Fleet-level crawl reconciliation: servers.yaml declares the fleet | Accepted |
| [0008](0008-syncmill-enforcement-boundary.md) | SyncMill enforcement consumes advisory Toolgraph evidence | Accepted |
| [0009](0009-human-review-candidate-intake.md) | Trace feedback is immutable evidence with separate human annotations | Accepted |
| [0010](0010-portable-policy-bundle-boundary.md) | Portable policy bundle separates control plane from gateway data plane | Accepted |
| [0011](0011-embedded-ladybug-backend.md) | Ladybug is the embedded local backend; Neo4j remains the shared backend | Accepted |
| [0012](0012-trace-evidence-policy-review-plan.md) | Trace evidence becomes a human-required policy review plan | Accepted |
| [0013](0013-bounded-control-plan-preflight.md) | Body-free control plans are advisory topology and policy evidence | Accepted |
| [0014](0014-explicit-empty-fleet-declaration.md) | Require an explicit empty fleet declaration | Accepted |
| [0015](0015-policy-impact-preview.md) | Read-only semantic policy impact preview | Proposed |
| [0016](0016-catalog-collection-budget.md) | Per-server catalog collection budget | Accepted |
| [0017](0017-ladybug-default-neo4j-optional.md) | Ladybug becomes the default backend; Neo4j becomes an optional extra | Accepted |
| [0018](0018-resource-containment-inherited-deny.md) | Authored resource containment with inherited DENY | Accepted |
| [0019](0019-effect-map-drafts.md) | Draft data_access rows from an effect map; a partly known tool only ever gains a DENY | Proposed |

Background for 0003–0005: `docs/context-engineering-tool-selection-report.md`
and the 2026-06-11 external (Codex) review of the improvement plan.
