# Sandbox recorder

Starts an MCP server in a sealed box, calls its tools with fake data, and writes down what the calls really did, as effects (see ../RECORD.md).
It observes only the calls in the plan: an effect that is absent was *not seen*, not proven absent.

    run.py --package <npm name[@version] | pypi:name[@version] | folder with package.json> --list --out out.json
    run.py --package … --plan plan.json --out out.json
    show.py out.json                 short view; "*" = main effect, "-" = minor
    check_containment.py [-v]        17 checks that the box is closed; run it first on a new machine
    check_known.py                   a made-up server with known effects, crashes, hangs, junk output

Needs Linux, real root, strace, openssl, uv, Python 3.12 with `cryptography`, and Node 22 and 24. `EFFECT_MAPPER_NODE22` and `EFFECT_MAPPER_NODE24` name
their folders (default /opt/node22, /opt/node24; `bin/node` inside). Options: `--bin`, `--isolate` (new box per call), `--no-auto`, `--settle 0.3`,
`--call-timeout 15`, `--start-timeout 25`, `--install-timeout 90`, `--max-seconds 80`, `--install-only`, `--clean` (delete the install after).
Under ../work/sandbox/: installs (about 70 MB each) in installs/, a certificate authority made at first use in ca/, raw traces in runs/<package>-<time>-<pid>/: trace*.gz, net*.log, stderr*.txt.

## Plan
    {"args": ["${CWD}/data"], "env": {"ACME_API_KEY": "dummy"}, "bin": "optional", "node": 24,
     "fixtures": {"data/a.txt": "hello", "data/empty/": "", "~/.acmerc": "{}", "x.png": {"base64": "…"}},
     "setup": ["git init -q repo"],                      shell lines run in the box before the server, not recorded
     "responses": {"api.acme.com": {"items": []},        body for every request to the host; a string is sent as HTML
                   "api.other.com": [{"path": "^/v1/users", "method": "GET", "status": 200, "headers": {}, "body": []}], "*": {}},
     "listen": [11434],                                  more ports for the fake internet
     "shims": {"kubectl": "echo ok"},                    fake programs on PATH
     "capabilities": {"roots": {}}, "protocol": "2025-06-18",
     "calls": [{"tool": "read_file", "arguments": {"path": "${CWD}/data/a.txt"}, "timeout": 5, "settle": 1}]}
`${CWD}`=/work, `${HOME}`=/home/mcp, `${TMPDIR}`=/tmp. A full example: example-plan.json.

Writing good plans
- Take names and required arguments from `--list`; a call refused by input validation shows nothing. Read `outcome` and `response`.
- Give every argument its own distinctive value and never the working folder itself: attribution works by matching values.
  Names under a configured folder match too (`title: "Shopping"` -> notes/Shopping.md). Use *.example.org hosts for URL arguments.
- Give the fake API the shape the tool expects; with `{}` a tool may stop after its first request.
- Order calls so that state exists (create, then read, then delete). Cover each branch with its own call (local path and URL, dry run and real).
- Dummy settings get values nobody would confuse: settings that hold a host or path turn into `<configured>`.

## Output
`status`: `error` (never started, see `error`, `stderr_tail`, `stdout_junk`) / `started` (no tool list) / `listed` / `called`.
`tools` is the tools/list answer. `startup` and each of `calls` hold `effects`, `connects`, `listens`, `gaps`. Call `outcome`:
ok, tool_error, rpc_error, timeout, crashed, not_run. After a crash the remaining calls run in a new box (state is lost).
Effects have the fields of a map record plus `detail` (real paths, URLs, command lines), `count`, `via` (program) and `minor`:
null for a main effect, else the reason it is secondary (metadata only and not named by a parameter, file only tried, lock/temp file, done by a started program such as git).
**Compare maps with main effects** (`minor == null`); a `git` tool then shows `exec git`, and git's own file work is minor.
`connects` = connections whose content is not visible (databases, sockets, refused ports): these are not turned into effects, but are listed as gaps.
`<package>/x` is the package's own folder, `<install>/x` elsewhere in its install, `*` inside a path is a random or numeric part.
`fs_diff` compares scratch before and after each call; changes with no traced write become `unexplained_changes`.
Guesses, always reported: dummy settings named in the error (`env_guessed`), the MCP subcommand (`subcommand_guessed`),
and refused ports, which are opened in a second run of the whole plan (`ports_opened`; off with `--no-auto`).

## Containment
Own mount, pid, network, ipc, uts and user namespace; uid 61000 on the host, 1000 inside, no capabilities, no_new_privs. The root is a new
read-only tree: /usr, node, a hand-made /etc, the package (overlay, so writes work and vanish), tmpfs for /work, home and /tmp. /root, /home/user,
/opt, the host's /tmp, /sys and inherited variables do not exist. Limits: 3 GB memory and 400 processes (cgroup), 60 s CPU per process, 256 MB per
scratch folder. Only loopback exists; every IPv4 address is local, so all traffic ends on the fake internet, and there is no IPv6.
The one host file the box can write is its own trace (capped at 512 MB). The kernel is shared: this is for benign calls to ordinary packages, not for malware.
Installing happens outside the box. No package code runs there: folders are packed by us (npm would run `prepare` for a folder even with
--ignore-scripts), and script-shell and git are /bin/false. PyPI: wheels only.

## Blind spots
- Environment reads (`env_read`) make no system call and are never recorded. Memory-only state likewise.
- Packages that need an install script (native modules, downloaded browsers) fail or lack that part.
- Only stdio servers. HTTP-only servers give "no answer to initialize"; stdout and `startup.listens` show the port.
- Database queries, gRPC/HTTP2-only, WebSocket traffic, clients with pinned certificates: the connection is seen, not the content.
- Reads of files that belong to the package, node_modules, /usr or /etc are dropped as noise, unless an argument names them. Data files shipped in the package are thus not reported.
- A server that kills strace, or tests for a sandbox, could hide things. io_uring is refused (ENOSYS) so that programs fall back to visible calls.
- Attribution to a call is by time. Work that starts later than the settle time lands in the next call, or is lost after the last one: raise `settle`.
- Attribution to a parameter is by value: short or common values can match by accident; values that are hashed or encoded do not match.
- A tool that lists the parent folder of the file it was given shows file_read `<configured>` (or a fixed path), not `{path}`.
- opening O_RDWR counts as a read, and as a write once data is written. Bodies are not recorded, so what is sent is unknown.
