# What a record says

One JSON object per package version; a map is JSON Lines. The schema is
[`contracts/effect-map.schema.json`](../contracts/effect-map.schema.json). These are the rules for
filling it in.

```json
{"ecosystem": "npm", "package": "@x/y", "version": "1.2.3", "integrity": "sha512-…",
 "weekly_downloads": 123, "status": "mapped", "reason": null, "startup": [],
 "tools": [{"name": "read_file", "coverage": "complete", "gaps": [], "effects": [
   {"kind": "file_read", "target": "{path}", "param": "path", "evidence": "dist/index.js:74",
    "how": "read", "note": null}]}]}
```

## Kinds

| Kind | Covers |
| --- | --- |
| `file_read`, `file_write` | Writing includes create, change, move and delete. |
| `net_read` | HTTP GET, HEAD, OPTIONS; gRPC get, list, search; AWS operations named get, list, describe or head, although many travel as POST. |
| `net_write` | Every other send. A search or GraphQL query by POST is a `net_write`: the rule is the method, because the body leaves the machine. |
| `db_read`, `db_write` | A database reached through a driver. A client library that speaks HTTP (Elasticsearch, OpenSearch, ClickHouse, InfluxDB) is a driver too. |
| `exec` | Starts a program. |
| `env_read` | Reads an environment variable. |
| `local_state` | Memory only, not an outside effect. Optional. |

A browser tool that navigates is `net_read`, and also `net_write` when it can click, type, submit or
run script.

## Targets

| Target | When |
| --- | --- |
| `{path}` (files), `*` (everything else) | a parameter picks it; `param` names the parameter |
| `<configured>` | configuration, an argument or a variable picks it |
| `~/.app/x`, `$TMPDIR/x`, `$CWD/x`, `/etc/x` | a fixed file; `*` stands for a name the code makes up |
| `api.example.com` | a fixed host, the default one included |
| `git` | a fixed program, by name |

A target that a parameter does not pick has `param: null`. This matters: with a parameter, a pattern
counts as wide open.

## Left out

Error logging to stderr, reads of the package's own files and `node_modules`, system libraries,
`/proc`, `/etc/ssl` and `resolv.conf`.

## Coverage

- `complete`: every path from the handler was followed to its end and nothing was left open. `gaps` is
  empty.
- `partial`: something was not followed; `gaps` says what, in plain words.
- `unknown`: not looked at.

"Partial" is a good answer. A missing effect in a "complete" tool is the one dangerous mistake,
because toolgraph lets such a tool through `strict`.

A package that is not a tool server, or that relays the tools of another one, has `status: "unknown"`
and a reason.
