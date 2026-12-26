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
| | chosen by a parameter | `net:///` |
| `db_read`, `db_write` | chosen by a parameter | `database:///` |
| `exec` | a fixed program | `exec:///git` |
| | a command, or a shell or interpreter | `exec:///` |
| `env_read` | a variable | `env:///GITHUB_TOKEN` |
| file, net, db or exec | picked by configuration | `configured:///<server>/file`, `/host`, `/database`, `/program` |
| none | | `effect:///none` |

`file_read`, `net_read`, `db_read` and `env_read` are READS, everything else is
WRITES. A target that cannot be read counts as the widest one of its kind. You
can govern any of these resources, or put them in `resource_containment`:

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

`--map PATH` uses your own map in place of the bundled one. The format is JSON
Lines, one object per package version, described by
[`effect-map.schema.json`](../contracts/effect-map.schema.json). Only the lines
for your packages are read, so a large map loads fast.

**A map decides what counts as known. Use one only from a source you trust.**
Its strings are still treated as untrusted: names and versions must have a
strict form, a package with a malformed or repeated record is not used at all,
and evidence that looks like a credential or holds a URI is withheld.

What a map cannot promise: it describes the package, not the dependencies a
package manager picks on the day of installation, and it does not compare the
archive digest with what you have installed.
