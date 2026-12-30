# Drafting data_access rows from an effect map

`strict` rejects a granted tool until someone writes down what it reads and
writes. For popular public servers that work has the same answer for everyone,
so `toolgraph effects draft` takes it from an **effect map**: a file that says,
for each tool of one published package version, what it reads, writes, sends and
runs, with the line of code that shows it.

```bash
toolgraph crawl --servers servers.yaml
toolgraph effects draft --servers servers.yaml --governance governance.yaml \
  --output governance.drafted.yaml
# read the report and the file, then:
toolgraph ingest-manifest --governance governance.drafted.yaml --dry-run
toolgraph ingest-manifest --governance governance.drafted.yaml
```

The command writes one private file: your governance file, comments included,
plus the drafted rows. It never changes the graph, and it never starts or
contacts a server. Nothing counts until you ingest the file.
The decision and its alternatives are in
[ADR-0019](adr/0019-effect-map-drafts.md).

The report is a summary for each server: which DENY is reached and by which
tools, with one proof, then what the tools touch most, then what is not fully
known. `--json` lists every tool and effect. The file has one line per row.

## The rule

**A tool known in part must never look like a known tool.** `strict` rejects a
tool that has no READS/WRITES row, so the first row for a tool takes that
protection away.

| What the map knows | What is drafted | Under `strict` |
| --- | --- | --- |
| everything (`complete`), for the exact version you pin | a row for every outside effect | decided by your policies |
| everything, and there is no outside effect | one `READS effect:///none` row | decided by your policies |
| a part, or another version, or you pin none | only rows that lead to one of your DENY policies | still rejected |
| nothing | nothing | still rejected (`UNMAPPED`) |

The report lists every tool, what is known about it, and why something was not
drafted. A row drafted from a partly known tool is only safe while its DENY
exists. If you later remove that DENY and keep the row, `ingest-manifest`
rejects the manifest and names the tool.

`review` and `explore` admit an `UNMAPPED` tool anyway. A drafted row can turn
such a tool into a `DENY_VIOLATION` under `review`; it never admits one that was
rejected before.

## Pin your versions

`npx -y some-server` runs whatever the registry serves that day, so the map
cannot vouch for it. The report names the version to write:

```text
filesystem: npm:@modelcontextprotocol/server-filesystem
  not fully known: servers.yaml does not pin one exact version
  pin it: run @modelcontextprotocol/server-filesystem@2025.8.21 in servers.yaml, …
```

There is no flag to accept the map's version for an unpinned server, not even
when the crawled server reports the same version. That number is the server's
own claim, many servers never update it, and the next start can fetch another
release.

These forms name a package:

- `npx`, `npm exec`, `pnpm dlx`, `yarn dlx`, `bunx`, `bun x`: `pkg@1.2.3`
- `uvx`, `uv tool run`, `pipx run`: `pkg==1.2.3` or `pkg@1.2.3`
- `node …/node_modules/pkg/dist/index.js`: the version in that `package.json`

A tag (`@latest`) and a range (`@^1.2`) are not exact versions. An option such as
`--registry`, `--index-url` or `--with` can bring in other code under the same
name, so an entry with an option this command does not know is not read at all.
`NODE_OPTIONS`, `npm_config_*`, `UV_*` and similar variables in `env:` make the
server partly known. Every server needs a `name:`, because tool keys start with
it.

## Which resources the rows name

| Effect | Target in the map | Resource |
| --- | --- | --- |
| `file_read`, `file_write` | chosen by a parameter | `file:///` |
| | a fixed file | `file:///etc/app.conf`, `file:///~/.config/app.json` |
| `net_read`, `net_write` | a host | `https://api.github.com/` |
| | any host of a service | `net:///*.example.com` |
| | chosen by a parameter | `net:///` |
| `db_read`, `db_write` | chosen by a parameter | `database:///` |
| `exec` | a fixed program | `exec:///git` |
| | a command, or a shell or interpreter with a parameter | `exec:///` |
| `env_read` | variables | `configured:///<server>/environment`, one row for all |
| file, net, db or exec | picked by configuration | `configured:///<server>/file`, `/host`, `/database`, `/program` |
| none | | `effect:///none` |

`file_read`, `net_read`, `db_read` and `env_read` are READS, everything else is
WRITES. Files that a tool uses inside a folder it also uses share the folder's
row, and a variable you govern as `env:///NAME` gets its own. A target that
cannot be read counts as the widest one of its kind. You can govern any of these
resources, or put them in `resource_containment`:

```yaml
governed_by:
  "exec:///": [no-chosen-commands]
  "configured:///postgres/database": [production-data]
```

### Resources you already govern

A DENY is inherited downward only (ADR-0018), so a row to `file:///` alone would
never meet a DENY on `file:///private/secrets.env`. The draft therefore adds a
row for each governed resource the effect could reach:

- A target chosen by a parameter reaches every governed resource of its kind.
  A chosen command reaches every governed resource of any kind.
- A fixed host or path reaches what you govern on that host, or at, above or
  below that path.
- A target picked by configuration, and a fixed program, reach what you govern
  at the paths and hosts named in that server's `servers.yaml` entry. Values
  are compared, never printed. A configured database reaches every governed
  database.

- A tool that works in the folder its server starts in could reach any file,
  because that folder is not known. Set `cwd:` in `servers.yaml` to narrow it.

This is wide on purpose: `read_file` is marked even if the server restricts
itself to one directory. If a tool may reach a governed resource by design,
declare an `expected_exceptions` entry for it.

The report also lists what it cannot decide for you:

- a DENY on a resource of a kind no effect names, such as `urn:payroll`;
- a tool that starts a fixed program, because what that program opens is not
  known here;
- a target picked by configuration;
- what a server does at startup, because a row needs a tool.

## Your rows

- A row you wrote is never changed. If a drafted row names the same tool, mode
  and resource, yours decides.
- A drafted row has `source: inferred` and evidence such as
  `npm:pkg@1.2.3 dist/index.js:74 (file_read) [effects draft: complete]`.
  Drafting again replaces the rows with that mark for the servers in
  `servers.yaml`, and only those. To take a row over, change its `source` or
  remove the mark.
- Draft again after you change a version. A row says which version it is about,
  and nothing compares that with what runs.
- `confidence` is `high` for an effect seen in a sandbox run, `medium` for one
  found in the code or for a governed resource an effect could reach, and `low`
  for a partly known tool. No verdict depends on it.

If a graph with a crawl is configured, tool names are checked against it, and a
tool the server does not expose gets no row. Without one the draft still works,
but `ingest-manifest` refuses a file that names a tool no crawl has seen.

## The map

Two maps are bundled. The **checked map** decides what counts as known: a reader
went through its records. The [unchecked map](#the-unchecked-map) only adds
warnings for packages the first has no record of.

The checked map describes 946 npm packages and about 41,000 tools. In 730 packages
the tools are mapped, 69% of them completely. For the others the map gives the
reason, such as "library, not a server" or "compiled program". It is one release's
snapshot; servers in it move on.

### How good the checked map is

Measured on 2026-12-26 on a random sample of mapped servers. The map's makers did
not know which ones would be tested. An examiner
ran 29 servers in a sandbox with fake data, sealed the list of what their tools
did (532 tools, 841 effects), and only then opened the finished map
(`sha256` of the unpacked file `8a4bbccf…b829`).

| | Result | 95% interval |
| --- | --- | --- |
| Entries that are right | 99.4% (2,428 of 2,443) | 98.5–100% |
| Real effects the map has | 91.4% (769 of 841) | 82.3–99.4% |
| The same, without 51 faulty rows in the answer key | 97.3% (769 of 790) | 95.4–99.4% |
| "Complete" tools that miss an observed effect | 1.9% (8 of 417) | 0.2–4.4% |

How to read it:

- 50 of the 51 faulty rows are reads of a folder the examiner had mounted. The
  key was not changed after sealing, so both figures are given.
- A map entry counts as a hit when it says the same thing or something wider, for
  example `<configured>` for the host that configuration picked. Counting only
  identical targets gives 68.8% as sealed.
- Many of these servers had also been run in the same sandbox, with other inputs,
  while the map was made. Without the entries that came from those runs, 97.3%
  becomes 94.6%.
- 12 more entries could not be judged. A conditional effect, such as telemetry
  that a setting turns off, counts as right.
- It holds for the file named above. The records of 38 packages were corrected
  after the test, and the corrected file was not tested again.
- It holds for servers that start in a sandbox. Servers that need a desktop app,
  a device or a real account could not be tested, and packages no reader has
  checked are marked partly known throughout.

### The unchecked map

For thousands of other npm packages there is only what a static analyser found.
Nobody has read these records, and no server was run to compare them with. This
release has 22,119 packages: 16,240 with about 317,000 tools, and 5,879 where the
analyser found none and says why.

**What it is for:** a warning. If you have a DENY on `~/.ssh` and a tool of such a
server seems to read any file, the draft says so.

**What it is not:** knowledge about a tool. Whatever the file says:

- every tool counts as partly known. It gets a row only where a DENY stands
  behind it, with `confidence: low` and `not checked by a reader yet` in the
  evidence. `strict` still rejects it, with or without a row;
- the report says it comes from the unchecked map, and offers no version to pin,
  because pinning cannot make its tools known;
- no row does not mean no risk. The analyser may have missed a tool or an effect;
- it is used only when the checked map has no record of the package at all.

**How good it is:** much weaker than the checked map. The analyser alone was scored
against the answer keys of both sandbox tests, with none of the readers' work:

| | Result | 95% interval |
|---|---|---|
| Real effects it found, on the 29 servers of the test above | 41% (348 of 841) | 20–69% |
| Real effects it found, on 43 servers of an earlier test | 76% (828 of 1,089) | 59–88% |
| Entries that are right | about 92% | 87–97% |

Most of what it misses is whole servers: it listed no tool for 11 of the 29. Where
it listed the tools, it found most of their effects. The last row rests partly on a
small sample that one examiner judged alone. So read a warning from this map as
probably right, and no warning as no information.

To save space it leaves out environment variables, effects at startup, notes,
archive digests and all but two gaps per tool.

### Your own map

`--map PATH` uses your own map in place of both. The format is JSON Lines, one object
per package version, plain or gzip, described by
[`effect-map.schema.json`](../contracts/effect-map.schema.json). Only the lines
for your packages are parsed, so the 45 MB of the checked map take about 0.1 to
0.3 seconds. The unchecked map is stored in blocks with an index, and adds a few
hundredths of a second. A map may
unpack to at most 512 MB, and a line to 16 MB. The digest in the report is the one
`sha256sum` gives for the file.

[`effect-mapper/`](../effect-mapper/README.md) has the tools and the instructions
the map was made with. `scripts/build_effect_map.py MAP.jsonl` checks a new map and
writes it as the bundled file; with `--unchecked` it writes the second one.

Both bundled maps have toolgraph's own licence, Apache-2.0, so you may use, share and
correct them. They describe published packages and hold none of their code.

**A map decides what counts as known. Use one only from a source you trust.**
Its strings are still treated as untrusted: names and versions must have a
strict form, a package with a malformed or repeated record is not used at all,
and evidence that looks like a credential or holds a URI is withheld.

What a map cannot promise: it describes the package, not the dependencies a
package manager picks on the day of installation, and it does not compare the
archive digest with what you have installed.
