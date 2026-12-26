# Known mistakes of the analyser

Collected by readers. Check for these before you trust a record.

**Tools not found, or found wrongly**

- Registered through a wrapper, a loop over generated definitions, a lookup table, a plain array, a JSON
  contract, a folder scan, or a hand-written JSON-RPC loop. Compare with the real list.
- A subcommand, a second command of the package, or another mode has tools of its own.
- Fake names: `_true`, `_default`, a variable's name. A configurable prefix makes copies of each tool.
- The list a server gives without its settings can be a "not configured" placeholder.

**Effects missing from tools marked complete**

- In a wrapper around every call: usage reports, receipts, audit logs, heartbeats, hooks, queues.
- Sends through a small RPC client, `client[method]()`, a generated API client, a property getter that
  sends, a client passed as a default parameter or argument, or an aliased import.
- WebSocket, MQTT, FTPS, UDP and gRPC. A local socket where the browser page or app connects to the server.
- A token refresh or key file inside a cloud login library; an SSH host key saved on first connection.
- A lookup after "not found", a fallback when a parameter is left out, a POST that falls back to GET.
- A file handed to a child program as an argument (`--file x`, `ffmpeg -i x`), and what a bundled script
  then does. A handler that starts the package's own command line.
- An attachment "path" that may be a URL. An upload to an address the server returns.
- Everything after a check that was wrongly read as always false, or after the time budget ran out.

**Effects that are wrong**

- One place credited to every tool: a sign-in POST, a shared error path, every branch of a dispatch table.
- Read taken for write: numeric open flags, flags in a variable, read-only opens.
- GET taken for POST and the reverse in shared helpers. `authClient.request({url})` is a GET.
- Startup work listed as per call, one-off migrations as per-call writes, and the reverse.
- Default values, URL schemes, string templates and test fixtures read as targets. Hosts built from a
  package name.
- `join(tmp, basename(param))` is a write in the temp folder, not `{path}`.
- One cache folder, or a search through `PATH`, spread over dozens of paths: keep the folder. The same
  folder listed for each operating system.
- The first word of a PowerShell statement, `command -v` or a line continuation taken for a program. A
  prompt passed to a fixed program recorded as `exec *`.
- Path checks on `/etc` or `/usr` recorded as reads. Unresolved parts giving `$CWD/null` or `/*.json`.

**Gaps that are none**: calls to a logger, a limiter, a validator, or string and array methods on
imported JSON.
