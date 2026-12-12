# 0003 — CLI contract: stdout is machine output, exit codes are opt-in gates

Status: Accepted · Date: 2026-06-11

## Context

Query commands print JSON to stdout, but diagnostics (crawl progress, ingest
REJECTED lines, `unsafe-tools` AGENT_NOT_FOUND text) also go to stdout,
polluting piped output. And `check-access` exits 0 on a DENY verdict — an
advisory analyzer's natural adoption path is CI gating ("fail the build when
a new violation appears"), which an always-0 exit blocks.

External review pushed one refinement: don't change human-facing defaults;
gating must be opt-in.

## Decision

1. **stdout/stderr split**: commands that emit JSON reserve stdout for that
   JSON; all progress, warnings, notices, and error text go to stderr.
2. **Opt-in gate flags**, no change to default exit behavior:
   - `check-access --fail-on-deny` → exit 1 when `verdict == "DENY"` and
     `all_authorized` is false; exit 0 on authorized-only DENY.
   - `unsafe-tools --fail-on-violation` → exit 1 when any `violation` row
     remains after filtering.
   - Not-found verdicts keep their existing nonzero exits.
   - `policy check` is itself an explicit gate command (ADR-0015): its exit 1
     on an expectation that no longer holds is the command's purpose, not a
     default-on gate.
3. The exit-code table is documented in the README; it is a contract, not an
   implementation detail.
4. **Stream purity across non-JSON commands** (#272): diagnostics — per-server
   `[error]` lines, `[warn]` lines, manifest `[info]` notices, `REJECTED` /
   `DRY-RUN REJECTED` headlines, and `reset` refusal without `--yes` — go to
   stderr across every command, not only JSON queries. Primary results
   (completion summaries, dry-run diffs, receipts, JSON/Markdown payloads) stay
   on stdout.
5. **Canonical flag spellings and unified file-write receipts** (#273):
   - Every command that writes a user-named output file (`preflight`,
     `control-preflight`, `policy impact`, `policy compile`,
     `policy review-plan`, `policy propose`) accepts `--output` / `-o` as its
     canonical destination flag. Commands that previously exposed `--out`
     (`preflight`, `control-preflight`) retain `--out` as a hidden
     compatibility alias (deprecated in favor of `--output` / `-o`, silent on
     stderr so existing callers asserting stderr purity/line counts do not
     break; combining `--output` and `--out` is a usage error, exit 2).
     Directory-scaffolding commands (`init`
     with `--state-dir` and `example init` with a positional destination) are
     explicitly excluded and keep their plain-text output.
   - Dual-format report commands (`audit-report`, `policy impact`,
     `policy check`) use `--format json|markdown` (keeping their established
     per-command defaults); single-primary-format commands with a JSON toggle
     (`doctor`, `ingest-manifest --dry-run`, `policy propose`) use `--json`.
   - `--profile` is declared through one shared option helper so its default
     and help text stay identical across every command that accepts it.
   - Every user-named output-file command emits an indented JSON receipt on
     stdout via one shared helper. Its `output` field always passes through
     `display_path` so credential-shaped destination paths never leak into the
     receipt. Established consumer digest keys are preserved (`bundle_digest`
     bare hex on `policy compile`; `artifact_digest` with `sha256:` prefix on
     the other five commands).
6. **Unknown-agent rule and explicit exceptions** (#274):
   - **Default rule**: direct agent query and compiler commands treat an
     unknown agent as a context-construction / operator error — write the
     diagnostic (`AGENT_NOT_FOUND` or `ERROR:`) to stderr, leave stdout empty,
     and exit 1 (`unsafe-tools`, `rank-features`, `eligible-tools`,
     `selection-explain`, `policy compile`, `policy review-plan`).
   - **Explicit exceptions** (exit 0 by default with structured output):
     - `check-access`: emits a structured verdict (`verdict: "AGENT_NOT_FOUND"`,
       `agent_found: false`); `--fail-on-deny` exits 2 so a typo cannot pass CI.
     - `preflight`: emits a schema-v1 advisory artifact with
       `agent_found: false` and `decision: "unresolved_identity"` (ADR-0008).
     - `policy impact`: emits a comparison report with unresolved rows (covering
       newly introduced or deliberately removed agents); `policy check` refuses
       unresolved artifacts with exit 1 (ADR-0015).
   - *(For contrast, `blast-radius` is not an agent query — it takes a resource
     URI or policy id and returns `found: false` with exit 0.)*

## Consequences

- `toolgraph unsafe-tools bot | jq` works without sed-stripping noise.
- CI can gate on governance without parsing JSON.
- Scripts that depended on diagnostics appearing on stdout (including `crawl`
  warnings/errors, `ingest-manifest` rejections/notices, and `reset` refusal)
  must read stderr (accepted breakage; pre-1.0).
- Scripts using `--out` on `preflight` or `control-preflight` continue to work
  via the deprecated hidden alias while `--help` teaches `--output` / `-o`.
- Scripts parsing file-write receipts get indented JSON with redacted `output`
  paths across every file-writing command, including `policy impact --output`
  and `policy propose --output`.
