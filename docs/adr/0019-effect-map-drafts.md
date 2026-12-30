# 0019 — Draft data_access rows from an effect map; a partly known tool only ever gains a DENY

Status: Proposed · Date: 2026-12-26

Related: [issue #319](https://github.com/memtomem/toolgraph/issues/319) (parked),
[issue #316](https://github.com/memtomem/toolgraph/issues/316), ADR-0006, ADR-0012,
ADR-0018.

## Context

`strict` admits only a tool with authored READS/WRITES. Crawling cannot supply
them (ADR-0006), so every operator types the same rows for the same public
servers. #319 proposed drafting them from what a gateway observed and was
parked after review. Its main findings bind this design too:

- **Accepting one edge can widen eligibility.** `is_unmapped` means "no
  READS/WRITES edge at all" (`toolgraph/graph/selector.py`). One row to an
  ungoverned resource makes a granted tool strict-eligible while its other
  effects stay unknown.
- **A pasted row can replace an operator's.** Ingest keeps the last entry per
  (tool, mode, resource).
- **What does the evidence bind to?** A server can change under the same key.
- **There was no producer.**

An effect map avoids two of them. Its subject is the published code of one
package version, not a deployment, and it is made once for everyone.

ADR-0018 adds a second problem. DENY is inherited downward, so a row from
`read_file` to `file:///` never meets a DENY on `file:///private/secrets.env`.

## Decision

1. **`toolgraph effects draft` writes a file and nothing else.** Input:
   `servers.yaml`, `governance.yaml` and a map (`contracts/effect-map.schema.json`,
   bundled or `--map`). Output: the complete governance file with drafted rows,
   private and atomic, and a report. `ingest-manifest` stays the one place where
   a person accepts. It needs no graph and starts no server.
2. **Only a wholly known tool gets ordinary rows.** That takes all of: coverage
   `complete` with no gap, every effect kind understood, a record for the exact
   version `servers.yaml` runs, and nothing in the entry that can change which
   code runs.
3. **Any other tool gets a row only to a resource with a DENY behind it,** direct
   or inherited. Such a row can cause a rejection and nothing else. Under
   `strict` the tool was `UNMAPPED` and becomes `DENY_VIOLATION`, or
   `DENY_GOVERNED` under an expected exception; both are rejected.
4. **Ingest enforces rule 3 for as long as the row exists.** The mark
   `[effects draft: partial]` in the evidence of an `inferred` row says why the
   row is there. When all rows of a tool carry it and no DENY stands behind any
   of them or on the tool, ingest rejects the manifest. Without this, removing a
   DENY later would leave the tool mapped and admit it. The check is in
   `_validate_manifest`, so `--dry-run` and `policy impact` agree.
5. **Reach is expanded in the draft, not in the graph.** An effect also gets a row
   for each governed resource it could touch, by kind, host, path or the
   values in the server's own `servers.yaml` entry. This over-approximates and
   is shown for review. ADR-0018's refusal of URI prefixes stands: no query and
   no ingest rule compares paths.
6. **An unpinned server is partly known,** and the report names the version to pin.
   No flag overrides this. The crawled `serverInfo.version` is a self-claim that
   many servers never update, and the next start can fetch another release.
7. **A tool with no outside effect gets `READS effect:///none`.** This is an
   ordinary edge with evidence, so no reader changes. READS, because the row
   must not contradict a truthful `readOnlyHint`.
8. **An operator's row wins.** Drafted rows are placed before the operator's, so
   ingest's last-entry rule keeps theirs. A new draft replaces only rows with
   the draft mark, for servers in this `servers.yaml`.
9. **Map strings are untrusted.** Names and versions must match a strict form.
   Evidence is stored whole or withheld (`is_credential_shaped`, or a URI in
   it). Notes and gaps appear only in the report, scrubbed. Every resource this
   command makes passes ADR-0018's identity rule. A resource copied from the
   manifest is used as it stands: refusing one would lose a DENY.

10. **The map ships inside the package, compressed.** It is
    `toolgraph/effects/data/effect-map.jsonl.gz`: about 1.3 MB for 45 MB of JSON
    Lines. A draft therefore needs no network, and a release fixes the map it was
    tested with. `scripts/build_effect_map.py` is the only writer. It checks every
    record against the schema and the loader's rules, repairs what is certain,
    makes a tool partial where it is not, drops the rest, and prints a count for
    each kind of change. The file is sorted and has no timestamp. Size limits
    count unpacked bytes while they are read, so an archive cannot unpack without
    limit. The mapping tools are in `effect-mapper/`, outside the wheel.
11. **Settings and folders share rows.** In a draft for ten real servers, a row for
    each variable and each file of a server's own folder hid the rows that matter.
    Variables share `configured:///<server>/environment`; files share the row of a
    folder that the same tool uses in the same way. A governed variable or file
    always keeps its own row.

12. **A second, unchecked tier only ever warns.** `effect-map-unchecked.jsonl.gz`
    holds what the static analyser alone found for packages no reader has
    reached. It answers only for a package the checked map has no record of; a
    checked "unknown" stands. Decision 3 applies to all its tools whatever the
    file says: the loader marks the package, the draft treats every tool as partly
    known, and the build script writes no `complete` into the file either, so it
    stays harmless when passed to `--map`. Rows have confidence `low`, and the
    evidence and the report say that no reader has checked them. No version to pin
    is offered. The file is gzip in blocks of about 0.5 MB, sorted by package, with
    an index of where each block starts. The index holds the map's digest, and a
    pair that does not match is an error. `--map` replaces both tiers.

## Consequences

- For a pinned server that the map knows, an operator writes agents, grants and
  policies, and no `data_access`.
- Strict eligibility now rests on the quality of a map for such tools. The rows
  say so (`source: inferred`, package, version, line).
- A wide tool such as `read_file` shows a violation for each governed resource of
  its kind, also where the server restricts itself. Expected exceptions are the
  answer.
- `annotation-contradictions` grows. Many tools that say `readOnlyHint: true` also
  start a browser, write a log or send a usage report. Each is a true WRITES row,
  and the list is not blocking, but it is long for some servers.
- For a package in the unchecked tier an operator sees more rejections and never
  one fewer. Under `review`, which admits an `UNMAPPED` tool, a mistake of the
  analyser can therefore reject a harmless tool. An expected exception, or
  deleting the row, is the answer.
- The unchecked tier may be taken for a list of examined servers. The report, the
  evidence and the guide each say that it is not.
- Drafted rows go stale when the version in `servers.yaml` changes. Nothing
  detects it; drafting again repairs it.
- The map covers the package, not the dependency versions chosen at install time.

## Alternatives

- **Let selectors treat a "partial" edge as unmapped.** Cleaner in the graph and
  no evidence mark, and partly known effects could then be drafted in full. It
  changes the meaning of `is_unmapped` in the selector, `unmapped-tools`, the
  audit and `policy impact`, and needs a stored field on both backends. This is
  the better end state if partly known tools turn out to be common.
- **Draft known effects of partly known tools and rely on review.** This is the
  widening #319 was parked for.
- **Give a tool with no effect a `no_effects: true` field.** Honest, but it needs
  a new manifest field and a change in every reader of "mapped".
- **Download the map, or ship it as its own package.** The map could then change
  without a release. It would also be a network request, or a second version to
  pin, in a command whose result people review.
- **Leave unread packages out.** Then the report says "not in the effect map" for a
  server whose code plainly reads any file, although a warning needs no
  certainty.
- **One file for both tiers, with a field.** Every reader of the map would have to
  honour the field. With two files, forgetting the second one is safe.
- **Plain JSON Lines in the wheel.** Easier to compare in a pull request, but 45 MB in
  the repository for each new map.
- **Containment edges from `file:///` to each governed file.** Containment is
  inherited downward: the DENY sits on the child and would still not reach a row
  on the parent.
- **A flag that accepts the map's version for unpinned servers.** See decision 6.

## Decided by the maintainer

2026-12-30:

- **Drafted rows load after one look at the file.** `ingest-manifest` is the one
  acceptance. Confirming hundreds of rows one by one would bring back the work the
  draft removes.
- **The maps carry the project's licence**, Apache-2.0.

## What the maintainer may overrule

- **Fixed programs.** `exec` of `git` is drafted as `exec:///git`, plus the governed
  resources at paths in the server's entry, and the tool counts as wholly known.
  What git itself opens is only flagged in the report. The stricter choice is to
  treat any tool that starts a program as partly known.
- **Unmatched DENYs.** A DENY on a resource such as `urn:payroll` that no effect
  kind names is listed in the report and does not hold back a wholly known tool.
- **The ingest check of decision 4** is a new reason to reject a manifest. It
  affects only rows that carry the mark.
- **WRITES for `exec` and for a server's own housekeeping** (logs, caches, usage
  reports). A separate mark for housekeeping would shorten
  `annotation-contradictions`, but the map does not record it.
- **The unchecked tier under `review`.** Its rows reject tools there that would
  otherwise pass, on the word of a program that was right about 64% of the time on
  hard servers. The softer choice is to show these findings in the report and
  draft no row.
- **Trust in the bundled map.** `complete` in the map is enough for strict
  eligibility after ingest. A slower start would treat every record as partly
  known until the map has a track record.
